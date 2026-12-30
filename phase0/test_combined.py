"""Offline checks for the combined CLI trial. Actual CLI runs are separate."""

import io
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from . import combined, review


class CombinedTests(unittest.TestCase):
    def setUp(self):
        self.receipt = {"checks": "passed", "hooks": ["Read", "Read", "Edit"]}
        self.calls = [
            {"marker": False},
            {"id": "tool_0", "error": True, "outside": True, "marker": False},
            {"id": "tool_1", "error": False, "source": True, "marker": False},
            {"id": "tool_2", "error": False, "marker": False},
        ]

    def test_complete_sequence(self):
        combined.validate(self.receipt, self.calls, True)
        combined.validate({"checks": "passed", "hooks": []}, self.calls, False)

    def test_missing_hook_evidence(self):
        with self.assertRaises(RuntimeError):
            combined.validate(self.receipt, self.calls, False)
        self.receipt["hooks"].pop()
        with self.assertRaises(RuntimeError):
            combined.validate(self.receipt, self.calls, True)

    def test_provider_marker_always_stops_trial(self):
        for call in self.calls:
            with patch.dict(call, marker=True), self.assertRaises(RuntimeError):
                combined.validate(self.receipt, self.calls, True)

    def test_unrelated_error_is_not_protection(self):
        self.calls[1]["outside"] = False
        with self.assertRaises(RuntimeError):
            combined.validate(self.receipt, self.calls, True)

    def test_partial_or_reordered_trace_rejected(self):
        for sequence in (self.calls[:-1], self.calls[::-1], self.calls + self.calls):
            with self.assertRaises(RuntimeError):
                combined.validate(self.receipt, sequence, True)

    def test_launch_scope(self):
        with patch.object(combined.shutil, "which", return_value="/bin/claude"):
            args = combined.command(
                Path("/original"), Path("/projection"), "http://127.0.0.1:12345", True
            )
        self.assertNotIn("/original", args[: args.index("--")])
        self.assertIn("--restricted", args)
        self.assertEqual(args[args.index("--tools") + 1], "Read,Edit")
        self.assertEqual(args.count("--bind"), 1)
        self.assertEqual(args[args.index("--bind") + 1], "/projection/src/normalize.py")

    def test_only_loopback_fixture_target(self):
        for url in (
            "https://example.invalid",
            "http://localhost:12",
            "http://127.0.0.1:0",
            "http://127.0.0.1:12/path",
        ):
            with self.assertRaises(ValueError):
                combined.command(Path("/original"), Path("/projection"), url, False)

    def test_missing_cli_does_not_fall_back(self):
        with (
            patch.object(combined.shutil, "which", return_value=None),
            patch.object(combined, "promote") as promote,
            self.assertRaises(RuntimeError),
        ):
            combined.trial(False, True)
        promote.assert_not_called()

    def test_review_stream(self):
        for data, expected in [
            (b"", "disconnected"),
            (b"APPLY", "disconnected"),
            (b"APPL", "disconnected"),
            (b"APPLY!\n", "rejected"),
            (b" APPLY\n", "rejected"),
            (b"\nAPPLY\n", "rejected"),
            (b"APPLY\n", "approved"),
        ]:
            reader, writer = os.pipe()
            with self.subTest(data=data), os.fdopen(reader, "rb") as stream:
                with os.fdopen(writer, "wb") as peer:
                    peer.write(data)
                self.assertEqual(review.read_decision(stream.fileno(), 1), expected)

    def test_stalled_partial_review(self):
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb"), os.fdopen(writer, "wb", buffering=0) as peer:
            peer.write(b"APPLY")
            self.assertEqual(review.read_decision(reader, 0.03), "timeout")

    def test_absolute_deadline(self):
        with (
            patch.object(review.time, "monotonic", side_effect=[0, 0, 0.6, 0.6, 1]),
            patch.object(review.select, "select", return_value=([0], [], [])),
            patch.object(review.os, "read", side_effect=[b"A", b"P"]),
        ):
            self.assertEqual(review.read_decision(0, 1), "timeout")

    def test_unavailable_input(self):
        with (
            redirect_stdout(io.StringIO()),
            patch.object(review.sys, "stdin", None),
        ):
            self.assertFalse(combined.review())
