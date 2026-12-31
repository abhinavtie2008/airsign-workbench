"""Exercise the opt-in fixture prompt with Linux pseudoterminals."""

import hashlib
import io
import json
import os
import pty
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from . import gate
from .fixture import NEW, OLD, SOURCE


class TerminalReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("/fixture")
        self.message = {
            "scope": "airsign-scratch-release-v1",
            "target": SOURCE,
            "receipt": {
                "operation": "edit",
                "outcome": "review",
                "rule_id": "edit.listed",
                "action_id": "aa99bc00-0000-4000-8000-000000000000",
            },
            "response_sha256": hashlib.sha256(
                gate.expected_frame(1, "gated", self.root)
            ).hexdigest(),
        }

    def decide(self, answer):
        terminal, fd = pty.openpty()
        self.addCleanup(os.close, terminal)
        self.addCleanup(os.close, fd)
        os.write(terminal, answer)
        self.output = io.StringIO()
        with redirect_stdout(self.output):
            return gate.prompt(json.dumps(self.message), fd, self.root, timeout=0.1)

    def test_exact_approval_with_diff(self):
        self.assertEqual(self.decide(b"APPLY AA99BC\n"), "approved")
        for value in (SOURCE, OLD.splitlines()[1], NEW.splitlines()[1], "APPLY AA99BC"):
            self.assertIn(value, self.output.getvalue())

    def test_reject_wrong_or_stale_code(self):
        self.assertEqual(self.decide(b"\n"), "rejected")
        for answer in (b"APPLY\n", b"APPLY AA99BD\n", b"APPLY AA99BC!\n"):
            with self.subTest(answer=answer):
                self.assertEqual(self.decide(answer), "invalid")

    def test_incomplete_input_expires(self):
        self.assertEqual(self.decide(b"APPLY AA99BC"), "timeout")

    def test_modified_request_never_prompts(self):
        self.message["response_sha256"] = "invalid"
        self.assertEqual(self.decide(b"APPLY AA99BC\n"), "unavailable")
        self.assertEqual(self.output.getvalue(), "")

    def test_pipe_cannot_approve(self):
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb"), os.fdopen(writer, "wb", buffering=0) as peer:
            peer.write(b"APPLY AA99BC\n")
            self.assertEqual(
                gate.prompt(json.dumps(self.message), reader, self.root), "unavailable"
            )
