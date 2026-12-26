from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
import main  # noqa: E402
from agent.data import DATASET  # noqa: E402
from agent.llm import InvalidResponse  # noqa: E402
from agent.offline import REPLIES, OfflineClient, OfflineMissing  # noqa: E402

MODEL = ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")
MESSAGES = [{"role": "user", "content": "hello"}]


def no_network(*_, **__):
    raise AssertionError("offline replay opened a socket")


class OfflineClientTests(unittest.TestCase):
    def client(self, replies_for=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = folder / "replies.json"
        path.write_text(json.dumps({"replies": {}}), encoding="utf-8")
        client = OfflineClient("t", replies=path, runs_dir=folder)
        if replies_for:
            key = client.cache_key(*MODEL, MESSAGES, "v", client._params(2048, 0.0, False, None, None))[:16]
            client.replies[key] = replies_for
        return client

    def call(self, client):
        return client.call(*MODEL, MESSAGES, purpose="reading", prompt_version="v", case_id="case_x")

    def test_recorded_reply_comes_back_without_keys(self):
        client = self.client({"order": 1, "text": "yes", "tokens_in": 3, "tokens_out": 1})
        self.assertEqual(client.env, {})
        self.assertEqual(self.call(client)["value"], "yes")

    def test_missing_reply_is_loud_and_cannot_be_swallowed(self):
        self.assertFalse(issubclass(OfflineMissing, Exception))
        with self.assertRaisesRegex(OfflineMissing, "no model was called"):
            self.call(self.client())

    def test_recorded_empty_reply_stays_empty(self):
        client = self.client({"order": 1, "error": "empty response", "tokens_in": 3, "tokens_out": 0})
        with self.assertRaises(InvalidResponse):
            self.call(client)


@unittest.skipUnless(REPLIES.exists() and (DATASET / "marketing_requests.csv").exists(),
                     "needs replay_replies.json and the dataset beside code/")
class ReproductionTests(unittest.TestCase):
    def test_offline_run_writes_the_submitted_output_byte_for_byte(self):
        expected = json.loads(REPLIES.read_text(encoding="utf-8"))["output_sha256"]
        folder = Path(tempfile.mkdtemp())
        run = "offline_test"
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(shutil.rmtree, CODE / "runs" / run, ignore_errors=True)
        out = folder / "output.csv"
        argv = ["main.py", "--offline", "--out", str(out), "--run-id", run]
        shutil.rmtree(CODE / "runs" / run, ignore_errors=True)
        with mock.patch.object(sys, "argv", argv), mock.patch.object(socket, "socket", no_network), \
                contextlib.redirect_stdout(io.StringIO()):
            main.main()
        self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(), expected)


if __name__ == "__main__":
    unittest.main()
