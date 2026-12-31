"""Offline vertical checks across the CLI registry and the fixture controller."""

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from . import signed
from .fixture import NEW, PROTECTED, SOURCE, fixture, verify
from .integration import Scenario, SignedEdit
from .restricted import project
from .reviewers import Roster


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original = self.enterContext(fixture())
        work = original.parent / "projection"
        project(original, work)
        (work / SOURCE).write_text(NEW)
        self.case = Scenario(original, work, state)

    def test_reviewed_edit_and_replay(self):
        case = self.case
        self.assertEqual(case.propose("read", PROTECTED).outcome, "deny")
        self.assertEqual(case.propose("read", SOURCE).outcome, "allow")
        edit = SignedEdit(case)
        before = case.timeline()
        self.assertEqual([e["outcome"] for e in before], ["deny", "allow", "review"])
        self.assertEqual(json.loads(edit.message)["simulation"], before[-1])
        with self.assertRaises(subprocess.CalledProcessError) as error:
            case.cli(
                "session", "finish", case.sid, str(edit.proposal.action_id), "succeeded"
            )
        self.assertEqual(error.exception.returncode, 2)
        verify(case.original)
        proof = signed.sign(case.key, edit.message)
        self.assertTrue(edit.apply(proof))
        self.assertFalse(edit.apply(proof))
        verify(case.original, fixed=True)
        self.assertEqual(case.timeline(), before)
        self.assertEqual(case.roster.recover(), [])
        history = case.roster.history()
        self.assertEqual(
            [r["event"] for r in history],
            ["enrolled", "requested", "approved", "applied"],
        )
        self.assertEqual(
            history[-1]["proposal_sha256"], hashlib.sha256(edit.message).hexdigest()
        )
        for value in (SOURCE, PROTECTED, str(case.original), "SSH SIGNATURE"):
            self.assertNotIn(value, json.dumps([before, history]))

    def test_revised_session_stops_signed_change(self):
        case = self.case
        edit = SignedEdit(case)
        proof = signed.sign(case.key, edit.message)
        case.cli(
            "session",
            "revise",
            case.sid,
            str(case.mandate),
            "--project-id",
            str(case.session.binding.project_id),
            "--expected-revision",
            "1",
        )
        self.assertFalse(edit.apply(proof))
        self.assertEqual(case.roster.history()[-1]["event"], "unavailable")
        verify(case.original)

    def test_skipped_simulation_stops_signed_change(self):
        case = self.case
        edit = SignedEdit(case)
        proof = signed.sign(case.key, edit.message)
        case.cli("session", "finish", case.sid, str(edit.proposal.action_id), "skipped")
        self.assertFalse(edit.apply(proof))
        self.assertEqual(case.timeline()[-1]["result"], "skipped")
        verify(case.original)

    def test_another_action_cannot_use_the_signature(self):
        case = self.case
        first = SignedEdit(case)
        second = SignedEdit(case)
        altered = json.loads(second.message)
        altered["simulation"] = json.loads(first.message)["simulation"]
        proof = signed.sign(
            case.key, (json.dumps(altered, sort_keys=True, indent=2) + "\n").encode()
        )
        self.assertFalse(second.apply(proof))
        self.assertEqual(case.roster.history()[-1]["event"], "invalid_signature")
        verify(case.original)

    def test_recovery_preserves_simulation(self):
        case = self.case
        edit = SignedEdit(case)
        before = case.timeline()
        with case.roster._transaction() as db:
            db.execute("""CREATE TRIGGER interrupt_result BEFORE INSERT ON review_history
                WHEN NEW.event='applied' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaisesRegex(RuntimeError, "outcome could not be recorded"):
            edit.apply(signed.sign(case.key, edit.message))
        reopened = Roster(case.original, case.roster.directory)
        self.assertEqual(reopened.history()[-1]["event"], "approved")
        self.assertEqual(
            reopened.recover(),
            [
                {
                    "request_id": json.loads(edit.message)["run"],
                    "event": "observed_after",
                }
            ],
        )
        self.assertEqual(reopened.recover(), [])
        self.assertEqual(before, case.timeline())
        verify(case.original, fixed=True)
