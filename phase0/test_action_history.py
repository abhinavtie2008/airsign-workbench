"""Read a single recorded timeline without changing the reviewer database."""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from . import signed
from .reviewers import Roster
from .summary import describe


class ActionHistoryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.state = root / "state #1"
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=str(self.state)))
        self.enterContext(patch.object(Path, "cwd", return_value=self.workspace))
        self.roster = Roster(
            self.workspace, self.state / "airsign-review-fixture", create=False
        )
        self.action = str(uuid4())

    def run_history(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", ["signed", "history", *args]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            try:
                status = signed.main()
            except SystemExit as exc:
                status = exc.code
        return status, out.getvalue(), err.getvalue()

    def test_missing_state_and_bad_ids_do_not_initialize_history(self):
        status, out, err = self.run_history("--action", self.action)
        self.assertEqual((status, out), (1, ""))
        self.assertTrue(err)
        for value in ("", self.action[:6], "PRIVATE_SAMPLE", "a" * 49):
            status, out, err = self.run_history("--action", value)
            self.assertEqual((status, out), (2, ""))
            self.assertNotIn("PRIVATE_SAMPLE", err)
        self.assertFalse(self.state.exists())

    def seed(self):
        roster = Roster(self.workspace, self.roster.directory)
        roster.gate_event(self.action, "a" * 64, "edit", "gate_authorized")
        roster.gate_event(
            uuid4(), "b" * 64, "read", "gate_blocked", block_reason="timeout"
        )
        roster.gate_event(self.action, "a" * 64, "edit", "gate_delivered")

    def test_interleaved_history_preserves_order_and_partial_evidence(self):
        self.seed()
        before = self.roster.path.read_bytes()
        status, out, err = self.run_history("--action", self.action.upper())
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(self.roster.path.read_bytes(), before)
        rows = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(
            [r["event"] for r in rows], ["gate_authorized", "gate_delivered"]
        )
        full = [json.loads(line) for line in self.run_history()[1].splitlines()]
        self.assertEqual(rows, [full[0], full[2]])
        self.assertEqual(self.roster.history(full[1]["request_id"]), [full[1]])
        self.assertEqual(full[1]["block_reason"], "timeout")

    def test_foreign_id_is_indistinguishable_from_unknown(self):
        self.seed()
        other = self.workspace.parent / "other"
        other.mkdir()
        foreign = Roster(other, self.roster.directory)
        foreign_id = str(uuid4())
        foreign.gate_event(
            foreign_id, "c" * 64, "edit", "gate_blocked", block_reason="invalid"
        )
        unknown = self.run_history("--action", str(uuid4()))
        self.assertEqual(unknown[:2], (1, ""))
        self.assertEqual(self.run_history("--action", foreign_id), unknown)

    def test_legacy_history_without_migration(self):
        self.seed()
        with sqlite3.connect(self.roster.path) as db:
            db.execute("ALTER TABLE review_history DROP COLUMN block_reason")
        db.close()
        before = self.roster.path.read_bytes()
        rows = self.roster.history(self.action)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["block_reason"] is None for row in rows))
        self.assertEqual(self.roster.path.read_bytes(), before)

    def test_unsafe_state_is_refused(self):
        self.seed()
        self.roster.path.chmod(0o644)
        self.assertEqual(self.run_history("--action", self.action)[:2], (2, ""))

    def test_summary_requires_one_known_action(self):
        self.assertEqual(self.run_history("--summary")[:2], (2, ""))
        self.assertEqual(
            self.run_history("--action", self.action, "--summary")[:2], (1, "")
        )
        self.assertFalse(self.state.exists())

    def test_summary_separates_delivery_report_and_file_check(self):
        self.seed()
        args = ("--action", self.action, "--summary")
        before = self.roster.path.read_bytes()
        status, out, err = self.run_history(*args)
        self.assertEqual((status, err), (0, ""))
        self.assertIn("No tool result", out)
        self.assertNotIn("time limit", out)
        self.assertEqual(self.roster.path.read_bytes(), before)
        self.roster.gate_event(self.action, "a" * 64, "edit", "tool_reported_success")
        self.assertIn("No independent file check", self.run_history(*args)[1])
        self.roster.gate_event(self.action, "a" * 64, "edit", "effect_mismatch")
        out = self.run_history(*args)[1]
        self.assertIn("tool reported success", out)
        self.assertIn("mismatch", out)
        self.assertNotIn("Incomplete", out)
        self.assertEqual(
            json.loads(self.run_history(*args[:2])[1].splitlines()[-1])["event"],
            "effect_mismatch",
        )

    def test_block_reasons_are_bounded(self):
        row = dict(
            action="fixture.gate.edit", event="gate_blocked", block_reason="rejected"
        )
        self.assertIn("rejection", describe([row]))
        for reason in (None, "PRIVATE_SAMPLE"):
            out = describe([dict(row, block_reason=reason)])
            self.assertIn("reason is unknown", out)
            self.assertNotIn("PRIVATE_SAMPLE", out)

    def test_signed_approval_and_observation(self):
        rows = [
            dict(action="fixture.normalize_whitespace.v1", event=e)
            for e in ("requested", "approved")
        ]
        self.assertIn("No edit outcome", describe(rows))
        out = describe([*rows, dict(event="observed_after")])
        self.assertIn(
            "At the time of observation, the file matched the proposed content", out
        )
        self.assertNotIn("Recovery", out)
        self.assertNotIn("applied and verified", out)
        self.assertIn("cannot establish", out)

    def test_error_and_uncertain_delivery(self):
        row = dict(action="fixture.gate.edit", event="gate_authorized")
        self.assertIn("Delivery is unconfirmed", describe([row]))
        self.assertIn(
            "Execution is unconfirmed",
            describe([row, dict(event="gate_delivery_unknown")]),
        )
        out = describe(
            [
                row,
                dict(event="gate_delivered"),
                dict(event="tool_reported_error"),
                dict(event="effect_unavailable"),
            ]
        )
        self.assertIn("reported an error", out)
        self.assertIn("could not verify", out)

    def test_recent_is_ordered_by_latest_event_and_read_only(self):
        self.seed()
        before = self.roster.path.read_bytes()
        status, out, err = self.run_history("--recent", "1")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(out.count(self.action), 1)
        self.assertIn("No tool result", out)
        self.assertNotIn("time limit", out)
        out = self.run_history("--recent")[1]
        self.assertEqual(out.count(self.action), 1)
        self.assertLess(out.index(self.action), out.index("time limit"))
        self.assertEqual(self.roster.path.read_bytes(), before)

    def test_recent_limits_and_empty_workspace(self):
        for args in (
            ("0",),
            ("51",),
            ("-1",),
            ("bad",),
            ("--action", self.action),
            ("--summary",),
        ):
            self.assertEqual(self.run_history("--recent", *args)[:2], (2, ""))
        self.assertIn("No recorded actions", self.run_history("--recent")[1])
        self.assertFalse(self.state.exists())
        self.seed()
        for _ in range(10):
            self.roster.gate_event(
                uuid4(), "a" * 64, "read", "gate_blocked", block_reason="timeout"
            )
        self.assertEqual(self.run_history("--recent")[1].count("time limit"), 10)
        self.assertEqual(self.run_history("--recent", "50")[1].count("time limit"), 11)

    def test_recent_excludes_other_workspaces_and_enrollments(self):
        self.seed()
        other = self.workspace.parent / "other"
        other.mkdir()
        foreign = Roster(other, self.roster.directory)
        foreign.gate_event(
            uuid4(), "a" * 64, "edit", "gate_blocked", block_reason="rejected"
        )
        with sqlite3.connect(self.roster.path) as db:
            db.execute(
                "INSERT INTO review_history(workspace,recorded_at,event,reviewer,fingerprint,enrollment) VALUES(?,?,?,?,?,?)",
                (str(self.workspace), "unused", "enrolled", "private", "", ""),
            )
        db.close()
        out = self.run_history("--recent", "1")[1]
        self.assertIn(self.action, out)
        self.assertNotIn("rejection", out)

    def test_recent_preserves_tool_failure_and_signed_request(self):
        self.seed()
        self.roster.gate_event(self.action, "a" * 64, "edit", "tool_reported_error")
        self.roster.gate_event(self.action, "a" * 64, "edit", "effect_unchanged")
        out = self.run_history("--recent", "1")[1]
        self.assertIn("reported an error", out)
        self.assertIn("files unchanged", out)
        key = signed.disposable_key(self.state, "demo")
        self.roster.enroll("demo", key.with_suffix(".pub").read_text())
        self.roster.request(self.roster.lookup("demo"), "a" * 48, b"PRIVATE_SAMPLE")
        out = self.run_history("--recent", "1")[1]
        self.assertIn("a" * 48, out)
        self.assertIn("No review decision", out)
        self.assertNotIn("PRIVATE_SAMPLE", out)

    def test_recent_legacy_and_malformed_records(self):
        self.seed()
        with sqlite3.connect(self.roster.path) as db:
            db.execute("ALTER TABLE review_history DROP COLUMN block_reason")
        db.close()
        before = self.roster.path.read_bytes()
        self.assertIn("reason is unknown", self.run_history("--recent")[1])
        self.assertEqual(self.roster.path.read_bytes(), before)
        with sqlite3.connect(self.roster.path) as db:
            db.execute(
                "UPDATE review_history SET request_id=? WHERE request_id=?",
                ("PRIVATE_SAMPLE", self.action),
            )
        db.close()
        status, out, err = self.run_history("--recent")
        self.assertEqual((status, out), (2, ""))
        self.assertNotIn("PRIVATE_SAMPLE", err)

    def test_attention_filters_before_limit(self):
        self.seed()
        blocked = self.roster.recent(2)[1]["request_id"]
        self.roster.gate_event(self.action, "a" * 64, "edit", "tool_reported_success")
        self.roster.gate_event(self.action, "a" * 64, "edit", "effect_edit_matched")
        before = self.roster.path.read_bytes()
        status, out, err = self.run_history("--recent", "1", "--attention")
        self.assertEqual((status, err), (0, ""))
        self.assertIn(blocked, out)
        self.assertNotIn(self.action, out)
        self.assertIn(self.action, self.run_history("--recent", "1")[1])
        self.assertEqual(self.roster.path.read_bytes(), before)

    def test_attention_distinguishes_errors_from_verified_reads(self):
        roster = Roster(self.workspace, self.roster.directory)
        for report, effect, expected in (
            ("tool_reported_error", "effect_unchanged", True),
            ("tool_reported_success", "effect_unchanged", False),
            ("tool_reported_success", "effect_mismatch", True),
            ("tool_reported_success", "effect_unavailable", True),
            ("tool_reported_success", None, True),
            ("gate_delivery_unknown", None, True),
            (None, None, True),
        ):
            rid = str(uuid4())
            events = ["gate_authorized"]
            if report != "gate_delivery_unknown":
                events.append("gate_delivered")
            for event in [*events, report, effect]:
                if event:
                    roster.gate_event(rid, "b" * 64, "read", event)
            out = self.run_history("--recent", "--attention")[1]
            self.assertEqual(rid in out, expected, (report, effect))
        self.assertIn("tool reported an error", out)

    def test_attention_signed_outcomes_and_workspace(self):
        roster = Roster(self.workspace, self.roster.directory)
        key = signed.disposable_key(self.state, "demo")
        roster.enroll("demo", key.with_suffix(".pub").read_text())
        for i, outcome in enumerate(
            ("applied", "failed", "observed_after", "stopped", None)
        ):
            rid = f"{i:048x}"
            review = roster.request(roster.lookup("demo"), rid, b"fixture")
            roster.record(review, "approved")
            if outcome:
                roster.record(review, outcome)
            out = self.run_history("--recent", "--attention")[1]
            self.assertEqual(rid in out, outcome != "applied")
        other = self.workspace.parent / "other"
        other.mkdir()
        with patch.object(Path, "cwd", return_value=other):
            status, out, err = self.run_history("--recent", "--attention")
            self.assertEqual((status, err), (0, ""))
            self.assertIn("No recorded actions", out)
            self.assertNotIn(rid, out)

    def test_attention_requires_recent(self):
        for args in (
            (),
            ("--action", self.action),
            ("--recent", "0"),
            ("--recent", "51"),
        ):
            self.assertEqual(self.run_history("--attention", *args)[:2], (2, ""))
        self.assertFalse(self.state.exists())
