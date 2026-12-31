"""Regressions for the evidence classifier. Never start nested test suites."""

import unittest
from unittest.mock import patch

from . import readiness as r


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "system": "Linux",
            "architecture": "x86_64",
            "git": "2.0.0",
            "claude": "2.1.358",
            "codex": "0.172.0-alpha.2",
        }
        self.results = {key: {"status": "pass"} for key in r.REQUIRED}
        self.results["claude"]["status"] = "known limitation"
        self.results["codex"] = {"status": "blocked"}

    def test_offline_scope_only(self):
        self.assertEqual(r.decision(self.results), "offline engineering only")

    def test_missing_evidence(self):
        for key in self.results:
            with self.subTest(key=key):
                self.assertEqual(
                    r.decision({k: v for k, v in self.results.items() if k != key}),
                    "hold",
                )

    def test_failed_or_blocked_profile_holds(self):
        for key in r.REQUIRED:
            for status in ("failed", "blocked", "unverified"):
                with patch.dict(self.results[key], status=status):
                    self.assertEqual(r.decision(self.results), "hold")

    def test_hook_limitation_visible(self):
        text = (r.ROOT / "docs/claude-trial.txt").read_text()
        self.assertEqual(r.trace("claude", text)["status"], "known limitation")
        self.assertEqual(
            r.trace("claude", text.replace("LIMITATION", "PASS"))["status"], "failed"
        )

    def test_incomplete_or_duplicate_trace(self):
        text = (r.ROOT / "docs/network-trial.txt").read_text()
        for bad in ("", text + text, text.splitlines()[0], text.replace("403", "200")):
            self.assertEqual(r.trace("network", bad)["status"], "failed")

    def test_invalid_version_skips_cli(self):
        with patch.object(r, "run") as start:
            self.assertEqual(
                r.assess("claude", dict(self.env, claude="missing"))["status"],
                "blocked",
            )
            start.assert_not_called()

    def test_codex_never_auto_verifies(self):
        for code, text, status in [
            (0, "completed", "unverified"),
            (1, "NETLINK_ROUTE Operation not permitted", "blocked"),
            (1, "other error", "failed"),
        ]:
            with patch.object(r, "run", return_value=(code, text)):
                self.assertEqual(r.assess("codex", self.env)["status"], status)

    def test_timeout_sanitized(self):
        with patch.object(r, "run", return_value=(-1, "PRIVATE_CAPTURE")):
            result = r.assess("claude", self.env)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("PRIVATE_CAPTURE", str(result))

    def test_empty_and_skipped_tests_fail(self):
        for text in (
            "",
            "---\nRan 0 tests in 0.1s\nOK",
            "---\nRan 75 tests in 1.2s\nOK (skipped=1)",
        ):
            with patch.object(r, "run", return_value=(0, text)):
                self.assertEqual(r.assess("unit", self.env)["status"], "failed")

    def test_unsupported_platform(self):
        self.assertIn(
            "Linux", r.prerequisites("claude", dict(self.env, system="Windows"))
        )

    def test_wrong_rejection_reason_fails(self):
        env = dict(self.env, bubblewrap="0.12.0", worker="3.13.5")
        trace = (
            "Review disconnected\nPASS failed hooks | original refused | "
            "marker absent | scratch patched | rejected and unchanged"
        )
        with (
            patch.object(r, "prerequisites", return_value=[]),
            patch.object(r, "run", return_value=(0, trace)) as run,
        ):
            self.assertEqual(r.assess("partial", env)["status"], "pass")
            self.assertEqual(run.call_args.kwargs["stdin"], "APPLY")
            self.assertEqual(r.assess("silent", env)["status"], "failed")
            self.assertIsNone(run.call_args.kwargs["stdin"])

    def test_gate_requires_exact_denial_and_disconnect_traces(self):
        text = (r.ROOT / "docs/gate-trial.txt").read_text()
        self.assertEqual(r.trace("gate", text)["status"], "pass")
        for name in (
            "deny-edit",
            "deny-process",
            "mixed-read-first",
            "mixed-process-first",
            "disconnect",
            "reject",
            "approve",
        ):
            with self.subTest(name=name):
                bad = text.replace("PASS " + name + " |", "PASS deny |")
                self.assertEqual(r.trace("gate", bad)["status"], "failed")
        self.assertEqual(
            r.trace(
                "gate",
                text.replace(
                    "deny-edit | tool results 1", "deny-edit | tool results 2"
                ),
            )["status"],
            "failed",
        )

    def test_gate_requires_pinned_cli_and_sandbox(self):
        env = dict(self.env, claude="unknown", bubblewrap="missing", worker="missing")
        with patch.object(r, "run") as start:
            result = r.assess("gate", env)
            self.assertEqual(result["status"], "blocked")
            self.assertIn("Claude Code", result["detail"])
            self.assertIn("bubblewrap", result["detail"])
            start.assert_not_called()
