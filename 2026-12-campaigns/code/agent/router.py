"""Model routing, shared by every step that calls a model.

Holds the model ids and the reading and text chains, the settings the text calls share, the prompt loader, the
JSON reply parser and the Router, which falls to the next model in a chain when one fails. The steps that use it:
`reading_call` (the reading), `prose_call` (the text and its claim check), `placement`, `review`.
"""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path

from . import schema as schema_module
from .llm import BudgetExceeded, InvalidResponse, LLMClient, LLMError, ProviderError, QuotaExhausted
from .media import parse_json

PROMPTS = Path(__file__).with_name("prompts")
NEMOTRON = ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")
SUPER_VL = ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b")
LIGHTNING = ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b")
GPT_OSS = ("groq", "openai/gpt-oss-120b")
# Mistral Large and MiniMax returned DEGRADED on 2026-12-13, so neither is in a chain
CHAIN = [NEMOTRON, SUPER_VL, GPT_OSS]     # reading
PROSE_CHAIN = [NEMOTRON, SUPER_VL, GPT_OSS]  # Lightning returned broken JSON in 14 of 28 replies
MAX_TOKENS = 12000  # thinking and the answer share this; 6000 truncated 5 of 99 replies
PROSE_EXTRA = {"nvidia": {"chat_template_kwargs": {"enable_thinking": False}},  # the text step needs no reasoning
               "groq": {"reasoning_effort": "low"}}


class Router:
    """Falls to the next model when one errors; a model that keeps failing is skipped for a while.

    next_on_invalid: also move on when a model's answer is unusable (the checker has no repair loop).
    """

    def __init__(self, client: LLMClient, chain=CHAIN, trip_after=3, cool_down=180, clock=time.monotonic,
                 next_on_invalid=False, attempts=None):
        self.client, self.chain, self.trip_after, self.cool_down, self.clock = client, chain, trip_after, cool_down, clock
        self.next_on_invalid, self.attempts = next_on_invalid, attempts or {}
        self._failures, self._down_until, self._lock = {}, {}, threading.Lock()

    def down(self, target):
        return self.clock() < self._down_until.get(target, 0)

    def call(self, messages, extra_by_provider=None, avoid=None, exclude=None, chain=None, spread=True,
             max_attempts=None, **kwargs):
        """`avoid`: a provider to use only if the others cannot. `exclude`: a model that must not be used.
        `spread`: move on to a later model when the first is rate limited, instead of waiting for it."""
        errors, provider_only = [], True
        chain = [t for t in chain or self.chain if t[1] != exclude]
        candidates = [t for t in chain if not self.down(t)] or list(chain)
        busy = lambda t: spread and self.client.limiter.delay(self.client.limit_key(*t)) > 10
        # a reply already in the cache, from any model in the chain, is used before asking anyone again
        ranks = {t: self.client.cache_rank(*t, messages, extra=(extra_by_provider or {}).get(t[0]), **kwargs)
                 for t in chain}
        candidates += [t for t in chain if ranks[t] < 2 and t not in candidates]
        candidates.sort(key=lambda t: (ranks[t], ranks[t] == 2 and busy(t), ranks[t] == 2 and t[0] == avoid))
        for target in candidates:
            try:
                reply = self.client.call(*target, messages,
                                         max_attempts=max_attempts or self.attempts.get(target[0], 3),
                                         timeout=150, extra=(extra_by_provider or {}).get(target[0]), **kwargs)
            except BudgetExceeded:
                raise
            except InvalidResponse as error:
                if not self.next_on_invalid:
                    raise
                errors.append(f"{target[1]}: {error}")
                provider_only = False
                continue
            except QuotaExhausted as error:
                with self._lock:
                    self._down_until[target] = math.inf
                errors.append(f"{target[1]}: {error}")
                continue
            except LLMError as error:
                provider_only = provider_only and isinstance(error, ProviderError)
                with self._lock:
                    self._failures[target] = self._failures.get(target, 0) + 1
                    if self._failures[target] >= self.trip_after:
                        self._down_until[target] = self.clock() + self.cool_down
                errors.append(f"{target[1]}: {error}")
                continue
            with self._lock:
                self._failures[target] = 0
            return reply
        kind = ProviderError if provider_only else LLMError
        raise kind("every provider failed: " + " | ".join(e[:120] for e in errors))


def prompt(name):
    """The text of agent/prompts/<name>.txt."""
    return (PROMPTS / f"{name}.txt").read_text(encoding="utf-8")


def reply_validator(schema):
    """A parser for a JSON-object reply that fills keys the schema allows to be missing."""
    def parse(text):
        value = parse_json(text)
        if not isinstance(value, dict):
            raise ValueError("reply is not a JSON object")
        return schema_module.fill_missing(value, schema)
    return parse
