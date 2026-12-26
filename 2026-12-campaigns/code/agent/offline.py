"""Answers model calls from `replay_replies.json` instead of a provider: no keys, no network.

The file holds, per call key (a hash of provider, model, messages and settings), what the recorded run got back:
the reply, or the fact that the reply was empty (and whether it was cut off). `order` is the position in that run's call log, so that when two
models were asked the same thing they are asked again in the same order. Rate limits and timeouts are not
recorded: the run moved on to another model, and replay goes to that model directly.
"""
from __future__ import annotations

import json
from pathlib import Path

from .llm import CODE_DIR, MODELS, BudgetExceeded, InvalidResponse, LLMClient, QuotaExhausted

REPLIES = CODE_DIR / "replay_replies.json"


class OfflineMissing(BaseException):
    """A call with no recorded reply. Not an Exception, so no fallback or crash handler can hide it."""


def _no_network(*_):
    raise OfflineMissing("offline replay tried to use the network")


class OfflineClient(LLMClient):
    def __init__(self, run_id: str, replies: Path | None = None, **kwargs):
        runs = Path(kwargs.get("runs_dir") or CODE_DIR / "runs")
        super().__init__(run_id, cache_dir=runs / run_id, env={}, transport=_no_network, **kwargs)
        path = Path(replies or REPLIES)
        if not path.exists():
            raise OfflineMissing(f"no replay file at {path}")
        self.replies = json.loads(path.read_text(encoding="utf-8"))["replies"]

    def _lookup(self, provider, model, messages, prompt_version, max_tokens, temperature, json_mode, schema, extra):
        params = self._params(max_tokens, temperature, json_mode, schema, extra)
        key = self.cache_key(provider, model, messages, prompt_version, params)[:16]
        return key, self.replies.get(key)

    def cache_rank(self, provider, model, messages, *, prompt_version, max_tokens=2048, temperature=0.0,
                   json_mode=False, schema=None, extra=None, **_):
        """Below 2 and in recorded order for a recorded call, 2 for any other."""
        _, entry = self._lookup(provider, model, messages, prompt_version, max_tokens, temperature, json_mode,
                                schema, extra)
        return entry["order"] / 10_000_000 if entry else 2

    def call(self, provider, model, messages, *, purpose, prompt_version, case_id=None, max_tokens=2048,
             temperature=0.0, json_mode=False, validate=None, timeout=240, max_attempts=5, schema=None,
             extra=None):
        if (provider, model) not in MODELS:
            raise OfflineMissing(f"{provider}/{model} is not in the allowlist")
        if case_id is not None:
            used = self.usage_for(case_id)
            estimate = sum(len(m["content"]) for m in messages if isinstance(m["content"], str)) // 4
            if used["calls"] >= self.max_calls or used["tokens_in"] + estimate > self.max_tokens_in:
                raise BudgetExceeded(f"{case_id}: calls={used['calls']} tokens_in={used['tokens_in']}+{estimate}")
        key, entry = self._lookup(provider, model, messages, prompt_version, max_tokens, temperature, json_mode,
                                  schema, extra)
        if entry is None:
            raise OfflineMissing(f"no recorded reply for {case_id} {purpose} {model} (key {key}); "
                                 f"no model was called and no output was written")
        base = {"case_id": case_id, "purpose": purpose, "provider": provider, "model": model, "key": key}
        if entry.get("unavailable"):
            raise QuotaExhausted(f"{model} was unreachable in the recorded run")
        self._charge(case_id, entry["tokens_in"])
        counts = {"tokens_in": entry["tokens_in"], "tokens_out": entry["tokens_out"]}
        if entry.get("error"):
            self._log(**base, **counts, latency_s=0, cache_hit=True, attempt=0, error=entry["error"])
            raise InvalidResponse(entry["error"], "", entry.get("truncated", False), model)
        value = validate(entry["text"]) if validate else entry["text"]
        self._log(**base, **counts, latency_s=0, cache_hit=True, attempt=0, error=None)
        return {**counts, "text": entry["text"], "provider": provider, "model": model, "value": value,
                "cache_hit": True}
