"""LLM layer behaviour with a fake transport: no network, no keys."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.llm import (BudgetExceeded, InvalidResponse, LLMClient, LLMError, QuotaExhausted,  # noqa: E402
                       RateLimiter)

OK = {"choices": [{"message": {"content": "{\"a\": 1}"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
MODEL = ("groq", "openai/gpt-oss-120b")
MESSAGES = [{"role": "user", "content": "hi"}]


class LLMTests(unittest.TestCase):
    def client(self, responses, **kwargs):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sent = []

        def transport(url, body, headers, timeout):
            self.sent.append(body)
            return responses[min(len(self.sent), len(responses)) - 1]

        client = LLMClient("t", cache_dir=Path(temp.name) / "c", runs_dir=Path(temp.name) / "r",
                           env={"GROQ_API_KEY": "secret-key-123"}, transport=transport, sleep=lambda s: None, **kwargs)
        client.limiter = RateLimiter(sleep=lambda s: None)
        return client

    def log(self, client):
        return [json.loads(x) for x in (client.run_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()]

    def call(self, client, **kwargs):
        return client.call(*MODEL, MESSAGES, purpose="p", prompt_version="v1", **kwargs)

    def test_second_call_is_cached_and_both_are_logged(self):
        client = self.client([(200, OK, None)])
        first, second = self.call(client), self.call(client)
        self.assertEqual((len(self.sent), first["cache_hit"], second["cache_hit"]), (1, False, True))
        self.assertEqual([r["cache_hit"] for r in self.log(client)], [False, True])

    def test_invalid_output_is_not_cached(self):
        client = self.client([(200, OK, None)])

        def reject(text):
            raise ValueError("bad shape")

        for _ in range(2):
            with self.assertRaises(InvalidResponse):
                self.call(client, validate=reject)
        self.assertEqual(len(self.sent), 2)

    def test_retry_then_success(self):
        client = self.client([(503, "busy", None), (200, OK, None)])
        self.assertEqual(self.call(client)["tokens_in"], 7)
        self.assertEqual(len(self.log(client)), 2)

    def test_daily_quota_and_unknown_model(self):
        with self.assertRaises(QuotaExhausted):
            self.call(self.client([(429, "Quota exceeded: GenerateRequestsPerDay", None)]))
        with self.assertRaises(LLMError):
            self.client([(200, OK, None)]).call("groq", "some-paid-model", MESSAGES, purpose="p", prompt_version="v")

    def test_per_case_budget(self):
        client = self.client([(200, OK, None)], max_calls_per_case=1)
        self.call(client, case_id="case_1")
        with self.assertRaises(BudgetExceeded):
            self.call(client, case_id="case_1")

    def test_key_never_reaches_the_log(self):
        client = self.client([(400, "bad key secret-key-123", None)])
        with self.assertRaises(LLMError):
            self.call(client)
        self.assertNotIn("secret-key-123", (client.run_dir / "calls.jsonl").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
