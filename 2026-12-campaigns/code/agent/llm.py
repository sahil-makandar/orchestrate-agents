"""Provider clients with disk cache, calls.jsonl logging, rate limiting and a per-case budget guard.

Messages use one neutral shape for every provider:
    [{"role": "system"|"user"|"assistant", "content": str | [part, ...]}]
    part = {"type": "text", "text": str} | {"type": "media", "path": str, "mime": str, "fps": float?}
Only free-tier models in MODELS can be called. Keys are read from the environment or .env and never logged.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]

# Requests per minute and simultaneous requests for one limiter. Groq and Gemini have one per provider. NVIDIA has
# one per model, because measured 429s are per model: Ultra rejected 8 of 12 while GLM took 12 of 12.
RPM = {"nvidia": 18, "groq": 25, "gemini": 8}
MODEL_RPM = {"nvidia/nemotron-3-ultra-550b-a55b": 10}  # measured 6-11 accepted a minute on 2026-12-13
IN_FLIGHT = {"nvidia": 6, "groq": 2, "gemini": 2}  # 429s on long calls began between 4 and 6 in flight
GROQ_TPM = 8000  # free tier: prompt plus max_tokens of one request must fit
RETRIABLE = (None, 408, 409, 429, 500, 502, 503, 504, 529)
# (provider, model) allowlist
MODELS = {
    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"): 30,
    ("nvidia", "mistralai/mistral-large-4-1t-a52b"): 30,
    ("nvidia", "minimaxai/minimax-m3.1-flash"): 30,
    ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b"): 30,
    ("nvidia", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"): 20,
    ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"): 20,
    ("groq", "openai/gpt-oss-120b"): 25,
    ("groq", "qwen/qwen3.8-27b"): 25,
    ("gemini", "gemini-3.5-flash"): 8,
    ("gemini", "gemini-3.5-flash-lite"): 12,
    ("gemini", "gemini-3.8-flash"): 8,
    ("gemini", "gemini-3-flash-preview"): 8,
    ("gemini", "gemini-3.1-flash-lite"): 12,
}
KEY_NAMES = {"nvidia": "NVIDIA_API_KEY", "groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY"}
BASE_URLS = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}


class LLMError(Exception):
    pass


class ProviderError(LLMError):
    """The provider was down, rate limited or could not take the request. Says nothing about the model's answer."""


class QuotaExhausted(ProviderError):
    """Daily quota used up, or the model is not available to this account."""


class BudgetExceeded(LLMError):
    pass


class InvalidResponse(LLMError):
    """The model answered, but the answer is unusable. `text` holds what it said."""

    def __init__(self, message, text="", truncated=False, model=None):
        super().__init__(message)
        self.text, self.truncated, self.model = text, truncated, model


def load_env(path: Path | None = None) -> dict:
    env = {}
    path = path or CODE_DIR.parent / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    for key in KEY_NAMES.values():
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def _http_post(url: str, body: dict, headers: dict, timeout: float):
    """Returns (status, response_dict_or_text, retry_after_seconds_or_None)."""
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "campaign-agent/0.1", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8")), None
    except urllib.error.HTTPError as error:
        retry_after = error.headers.get("Retry-After") if error.headers else None
        try:
            retry_after = float(retry_after) if retry_after else None
        except ValueError:
            retry_after = None
        return error.code, error.read().decode("utf-8", "replace"), retry_after
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as error:
        return None, repr(error), None


class RateLimiter:
    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self._next, self._lock, self._clock, self._sleep = {}, threading.Lock(), clock, sleep

    def wait(self, key, rpm):
        with self._lock:
            now = self._clock()
            start = max(now, self._next.get(key, now))
            self._next[key] = start + 60.0 / rpm
        if start > now:
            self._sleep(start - now)

    def delay(self, key) -> float:
        """Seconds until this key may be called again."""
        with self._lock:
            return max(0.0, self._next.get(key, 0) - self._clock())

    def penalize(self, key, seconds):
        with self._lock:
            self._next[key] = max(self._next.get(key, 0), self._clock() + seconds)


class LLMClient:
    def __init__(self, run_id: str, cache_dir: Path | None = None, runs_dir: Path | None = None, env=None,
                 transport=_http_post, sleep=time.sleep, max_calls_per_case=14, max_input_tokens_per_case=60_000):
        self.cache_dir = Path(cache_dir or CODE_DIR / ".cache" / "llm")
        self.run_dir = Path(runs_dir or CODE_DIR / "runs") / run_id
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.env = load_env() if env is None else env
        self.transport, self.sleep = transport, sleep
        self.limiter = RateLimiter(sleep=sleep)
        self.in_flight = {}
        self.max_calls, self.max_tokens_in = max_calls_per_case, max_input_tokens_per_case
        self._usage, self._lock = {}, threading.Lock()
        self.replay = set()  # cache keys an earlier run used; preferred when a run is repeated

    @staticmethod
    def limit_key(provider, model):
        return (provider, model) if provider == "nvidia" else provider

    def slot(self, provider, model):
        with self._lock:
            key = self.limit_key(provider, model)
            if key not in self.in_flight:
                self.in_flight[key] = threading.BoundedSemaphore(IN_FLIGHT[provider])
            return self.in_flight[key]

    # ---------- request building ----------
    @staticmethod
    def _media_bytes(part):
        return Path(part["path"]).read_bytes()

    def cache_key(self, provider, model, messages, prompt_version, params) -> str:
        normal = []
        for message in messages:
            content = message["content"]
            if isinstance(content, list):
                content = [dict(p, path=None, sha256=hashlib.sha256(self._media_bytes(p)).hexdigest())
                           if p["type"] == "media" else p for p in content]
            normal.append({"role": message["role"], "content": content})
        blob = json.dumps([provider, model, prompt_version, normal, params], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    @staticmethod
    def _params(max_tokens, temperature, json_mode, schema, extra) -> dict:
        params = {"max_tokens": max_tokens, "temperature": temperature, "json_mode": json_mode}
        if schema:
            params["schema"] = schema
        if extra:
            params["extra"] = extra
        return params

    def cache_rank(self, provider, model, messages, *, prompt_version, max_tokens=2048, temperature=0.0,
                   json_mode=False, schema=None, extra=None, **_) -> int:
        """0: an earlier run used this cached reply. 1: cached. 2: would need a new call."""
        params = self._params(max_tokens, temperature, json_mode, schema, extra)
        key = self.cache_key(provider, model, messages, prompt_version, params)
        if not (self.cache_dir / f"{key}.json").exists():
            return 2
        return 0 if key[:16] in self.replay else 1

    def _build(self, provider, model, messages, max_tokens, temperature, json_mode, schema=None, extra=None):
        key = self.env.get(KEY_NAMES[provider])
        if not key:
            raise ProviderError(f"{KEY_NAMES[provider]} is not set")
        if provider == "gemini":
            contents, system = [], []
            for message in messages:
                content = message["content"]
                parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
                out = []
                for p in parts:
                    if p["type"] == "text":
                        out.append({"text": p["text"]})
                    else:
                        item = {"inline_data": {"mime_type": p["mime"],
                                                "data": base64.b64encode(self._media_bytes(p)).decode()}}
                        if p.get("fps"):
                            item["video_metadata"] = {"fps": p["fps"]}
                        out.append(item)
                if message["role"] == "system":
                    system += out
                else:
                    contents.append({"role": "model" if message["role"] == "assistant" else "user", "parts": out})
            config = {"maxOutputTokens": max_tokens, "temperature": temperature}
            if json_mode:
                config["responseMimeType"] = "application/json"
            body = {"contents": contents, "generationConfig": config}
            if system:
                body["systemInstruction"] = {"parts": system}
            return f"{BASE_URLS[provider]}/models/{model}:generateContent", body, {"x-goog-api-key": key}
        out_messages = []
        for message in messages:
            content = message["content"]
            if isinstance(content, list):
                converted = []
                for p in content:
                    if p["type"] == "text":
                        converted.append({"type": "text", "text": p["text"]})
                    else:
                        kind = "video_url" if p["mime"].startswith("video/") else "image_url"
                        url = f"data:{p['mime']};base64,{base64.b64encode(self._media_bytes(p)).decode()}"
                        converted.append({"type": kind, kind: {"url": url}})
                content = converted
            out_messages.append({"role": message["role"], "content": content})
        body = {"model": model, "messages": out_messages, "max_tokens": max_tokens, "temperature": temperature}
        if schema and provider == "groq":
            # Groq's strict mode rejects our anyOf [$ref, null], so ask for JSON and validate locally
            body["response_format"] = {"type": "json_object"}
            out_messages.append({"role": "system", "content": "Reply with one JSON object that matches this JSON "
                                 "Schema, with every required key: " + json.dumps(schema, separators=(",", ":"))})
        elif schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "reply", "strict": True, "schema": schema}}
        body.update(extra or {})
        if provider == "groq":
            prompt = len(json.dumps(out_messages, ensure_ascii=False)) // 4
            body["max_tokens"] = max(800, min(max_tokens, GROQ_TPM - 300 - prompt))
        return f"{BASE_URLS[provider]}/chat/completions", body, {"Authorization": f"Bearer {key}"}

    @staticmethod
    def _parse(provider, data):
        if provider == "gemini":
            candidate = (data.get("candidates") or [{}])[0]
            text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []))
            usage = data.get("usageMetadata", {})
            return (text, usage.get("promptTokenCount", 0),
                    usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0))
        choice = data["choices"][0]["message"]
        usage = data.get("usage", {})
        return choice.get("content") or "", usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)

    @staticmethod
    def _truncated(provider, data):
        if provider == "gemini":
            return (data.get("candidates") or [{}])[0].get("finishReason") == "MAX_TOKENS"
        return data["choices"][0].get("finish_reason") == "length"

    # ---------- bookkeeping ----------
    def _log(self, **record):
        record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}
        with self._lock, open(self.run_dir / "calls.jsonl", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _redact(self, text):
        for name in KEY_NAMES.values():
            if self.env.get(name):
                text = text.replace(self.env[name], "[key]")
        return re.sub(r"\s+", " ", text)[:400]

    def reset_usage(self, case_id):
        """A case re-run from the retry queue gets its budget back."""
        with self._lock:
            self._usage.pop(case_id, None)

    def usage_for(self, case_id):
        return self._usage.get(case_id, {"calls": 0, "tokens_in": 0})

    def _charge(self, case_id, tokens_in):
        if case_id is None:
            return
        with self._lock:
            used = self._usage.setdefault(case_id, {"calls": 0, "tokens_in": 0})
            used["calls"] += 1
            used["tokens_in"] += tokens_in

    def note_unavailable(self, provider, model, messages, *, purpose, prompt_version, case_id=None, max_tokens=2048,
                         temperature=0.0, json_mode=False, schema=None, extra=None):
        """Logs that a model stayed unreachable for this request, so a replay can pass over it too."""
        params = self._params(max_tokens, temperature, json_mode, schema, extra)
        key = self.cache_key(provider, model, messages, prompt_version, params)[:16]
        self._log(case_id=case_id, purpose=purpose, provider=provider, model=model, key=key, tokens_in=0,
                  tokens_out=0, latency_s=0, cache_hit=False, attempt=0, error="unavailable")

    # ---------- public ----------
    def call(self, provider, model, messages, *, purpose, prompt_version, case_id=None, max_tokens=2048,
             temperature=0.0, json_mode=False, validate=None, timeout=240, max_attempts=5, schema=None,
             extra=None):
        """Returns {text, value, tokens_in, tokens_out, cache_hit, provider, model}.

        `validate(text)` may return a parsed value or raise; only valid responses are cached.
        """
        if (provider, model) not in MODELS:
            raise LLMError(f"{provider}/{model} is not in the free-tier allowlist")
        if case_id is not None:
            used = self.usage_for(case_id)
            estimate = sum(len(p.get("text", "")) if isinstance(p, dict) else 0
                           for m in messages for p in (m["content"] if isinstance(m["content"], list) else [])) // 4
            estimate += sum(len(m["content"]) for m in messages if isinstance(m["content"], str)) // 4
            if used["calls"] >= self.max_calls or used["tokens_in"] + estimate > self.max_tokens_in:
                raise BudgetExceeded(f"{case_id}: calls={used['calls']} tokens_in={used['tokens_in']}+{estimate}")
        params = self._params(max_tokens, temperature, json_mode, schema, extra)
        key = self.cache_key(provider, model, messages, prompt_version, params)
        path = self.cache_dir / f"{key}.json"
        base = {"case_id": case_id, "purpose": purpose, "provider": provider, "model": model, "key": key[:16]}
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            value = validate(saved["text"]) if validate else saved["text"]
            self._charge(case_id, saved["tokens_in"])
            self._log(**base, tokens_in=saved["tokens_in"], tokens_out=saved["tokens_out"], latency_s=0,
                      cache_hit=True, attempt=0, error=None)
            return {**saved, "value": value, "cache_hit": True}
        url, body, headers = self._build(provider, model, messages, max_tokens, temperature, json_mode, schema,
                                         extra)
        rpm, limit_key = MODEL_RPM.get(model, RPM[provider]), self.limit_key(provider, model)
        last = "no attempt"
        for attempt in range(1, max_attempts + 1):
            with self.slot(provider, model):
                self.limiter.wait(limit_key, rpm)
                started = time.monotonic()
                status, data, retry_after = self.transport(url, body, headers, timeout)
            latency = round(time.monotonic() - started, 2)
            if status == 200:
                try:
                    text, tokens_in, tokens_out = self._parse(provider, data)
                    truncated = self._truncated(provider, data)
                except (KeyError, IndexError, TypeError, AttributeError) as error:
                    text, tokens_in, tokens_out, truncated = "", 0, 0, False
                    self._log(**base, tokens_in=0, tokens_out=0, latency_s=latency, cache_hit=False,
                              attempt=attempt, error=self._redact(f"unreadable response: {error}"))
                self._charge(case_id, tokens_in)
                try:
                    if not text.strip():
                        raise InvalidResponse("empty response")
                    value = validate(text) if validate else text
                except Exception as error:  # invalid output: log, do not cache, let the caller decide
                    self._log(**base, tokens_in=tokens_in, tokens_out=tokens_out, latency_s=latency,
                              cache_hit=False, attempt=attempt, error=self._redact(f"invalid: {error}"))
                    raise InvalidResponse(str(error), text, truncated, model) from error
                saved = {"text": text, "tokens_in": tokens_in, "tokens_out": tokens_out,
                         "provider": provider, "model": model}
                temp = path.with_suffix(f".{threading.get_ident()}.tmp")
                temp.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
                os.replace(temp, path)
                self._log(**base, tokens_in=tokens_in, tokens_out=tokens_out, latency_s=latency,
                          cache_hit=False, attempt=attempt, error=None)
                return {**saved, "value": value, "cache_hit": False}
            last = self._redact(f"HTTP {status}: {data}")
            self._log(**base, tokens_in=0, tokens_out=0, latency_s=latency, cache_hit=False, attempt=attempt,
                      error=last)
            if status == 404 or (status == 429 and re.search(r"per ?day|PerDay|daily", str(data), re.I)):
                raise QuotaExhausted(last)
            if status in (401, 403, 413) or (status == 400 and "DEGRADED" in str(data)):
                raise ProviderError(last)
            if status not in RETRIABLE:
                raise LLMError(last)
            delay = self.backoff(attempt, retry_after, data)
            if status == 429:  # everyone using this provider waits, not only this request
                self.limiter.penalize(limit_key, delay)
            if status is None and attempt >= 2:  # a timeout is slow to repeat; a 429 is cheap to wait out
                break
            if attempt < max_attempts:
                self.sleep(delay)
        raise ProviderError(f"gave up after {attempt} attempts: {last}")

    @staticmethod
    def backoff(attempt, retry_after, data) -> float:
        """Exponential with jitter, never shorter than what the provider asked for."""
        hinted = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)|try again in (\d+(?:\.\d+)?)s', str(data))
        asked = retry_after or (float(hinted.group(1) or hinted.group(2)) if hinted else 0)
        return max(asked, random.uniform(0.5, 1.0) * min(60, 2 * 2 ** attempt))
