"""Exercise signing and promotion without a provider or a user key."""

import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from . import recovery, restricted, signed
from .fixture import MANDATE, NEW, SOURCE, fixture, verify
from .restricted import project
from .reviewers import Roster, identity
from .summary import describe


class SignedTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = signed.disposable_key(directory, "reviewer")
        self.public = self.key.with_suffix(".pub").read_text()
        self.original = self.enterContext(fixture())
        self.work = self.original.parent / "projection"
        project(self.original, self.work)
        (self.work / SOURCE).write_text(NEW)
        self.roster = Roster(self.original, directory / "state")
        self.roster.enroll("alice", self.public)
        self.pending = signed.Pending(self.original, self.work, self.roster, "alice")
        self.signature = signed.sign(self.key, self.pending.message)

    def test_signed_request_timeline(self):
        request_id = json.loads(self.pending.message)["run"]
        self.assertTrue(self.pending.apply(self.signature))
        rows = self.roster.history(request_id)
        self.assertEqual(
            [row["event"] for row in rows], ["requested", "approved", "applied"]
        )

    def test_concurrent_single_use(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(self.pending.apply, [self.signature] * 3))
        self.assertEqual(results.count(True), 1)
        verify(self.original, fixed=True)

    def test_refusal_consumes_request(self):
        self.assertFalse(self.pending.apply(b"APPLY\n"))
        self.assertFalse(self.pending.apply(self.signature))
        verify(self.original)

    def test_wrong_key_and_replay(self):
        other = signed.disposable_key(self.key.parent, "other")
        self.assertFalse(self.pending.apply(signed.sign(other, self.pending.message)))
        new = signed.Pending(self.original, self.work, self.roster, "alice")
        self.assertFalse(new.apply(self.signature))
        verify(self.original)

    def test_expired_after_verification(self):
        with (
            patch.object(signed.time, "monotonic", side_effect=[0, float("inf")]),
            patch.object(signed, "valid_signature", return_value=True),
            patch.object(self.pending, "_snapshot", return_value=self.pending.message),
        ):
            self.assertFalse(self.pending.apply(self.signature))
        verify(self.original)

    def test_changed_proposal(self):
        (self.work / SOURCE).write_text("different")
        self.assertFalse(self.pending.apply(self.signature))
        verify(self.original)

    def test_changed_original(self):
        (self.original / SOURCE).write_text("local change")
        self.assertFalse(self.pending.apply(self.signature))
        self.assertEqual((self.original / SOURCE).read_text(), "local change")

    def test_changed_mandate(self):
        with patch.dict(MANDATE, version=2):
            self.assertFalse(self.pending.apply(self.signature))
        verify(self.original)

    def test_malformed_key_and_unsafe_proof_files(self):
        for key in ("", self.public + self.public, "ssh-ed25519 AAAA"):
            with self.assertRaises(ValueError):
                identity(key)
        fifo = self.key.parent / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(signed.read_proof(fifo), b"")
        link = self.key.parent / "link"
        link.symlink_to(self.key)
        with self.assertRaises(OSError):
            signed.read_proof(link)

    def test_verifier_failure(self):
        with patch.object(signed, "valid_signature", side_effect=OSError):
            self.assertFalse(self.pending.apply(self.signature))
        verify(self.original)

    def test_revoked_before_use(self):
        other = Roster(self.original, self.roster.directory)
        other.revoke("alice")
        self.assertFalse(self.pending.apply(self.signature))
        with self.assertRaises(ValueError):
            signed.Pending(self.original, self.work, self.roster, "alice")
        verify(self.original)

    def test_same_key_reenrollment_requires_new_signature(self):
        self.roster.revoke("alice")
        self.roster.enroll("alice", self.public)
        self.assertFalse(self.pending.apply(self.signature))
        new = signed.Pending(self.original, self.work, self.roster, "alice")
        self.assertTrue(new.apply(signed.sign(self.key, new.message)))

    def test_revoke_during_signature_verification(self):
        check = signed.valid_signature

        def revoke(*args):
            valid = check(*args)
            self.roster.revoke("alice")
            return valid

        with patch.object(signed, "valid_signature", side_effect=revoke):
            self.assertFalse(self.pending.apply(self.signature))
        verify(self.original)

    def test_workspace_isolation(self):
        other = Roster(self.work, self.roster.directory)
        self.assertEqual(other.active(), [])
        with self.assertRaises(ValueError):
            other.revoke("alice")
        other.enroll("alice", self.public)
        with (
            self.assertRaises(ValueError),
            other.authorize(self.roster.lookup("alice")),
        ):
            self.fail("Cross-workspace grant")
        other.revoke("alice")
        self.assertTrue(self.pending.apply(self.signature))

    def test_no_implicit_replacement(self):
        key = signed.disposable_key(self.key.parent, "alternate")
        for name, public in [
            ("alice", key.with_suffix(".pub").read_text()),
            ("bob", self.public),
            ("Bad name", self.public),
        ]:
            with self.assertRaises(ValueError):
                self.roster.enroll(name, public)
        self.assertEqual(len(self.roster.active()), 1)
        self.assertTrue(self.pending.apply(self.signature))

    def test_private_storage(self):
        with self.assertRaises(ValueError):
            Roster(self.original, self.original / "state")
        self.roster.directory.chmod(0o755)
        with self.assertRaises(ValueError):
            self.roster.active()
        self.roster.directory.chmod(0o700)
        self.roster.path.chmod(0o644)
        with patch("sys.stderr") as errors:
            self.assertFalse(self.pending.apply(self.signature))
            errors.write.assert_called()

    def test_missing_database_invalidates_approval(self):
        self.roster.path.unlink()
        with patch("sys.stderr") as errors:
            self.assertFalse(self.pending.apply(self.signature))
            errors.write.assert_called()
        verify(self.original)

    def events(self):
        return [item["event"] for item in self.roster.history()]

    def test_history_survives_revocation_and_reopen(self):
        self.assertTrue(self.pending.apply(self.signature))
        self.assertFalse(self.pending.apply(self.signature))
        self.roster.revoke("alice")
        reopened = Roster(self.original, self.roster.directory)
        rows = reopened.history()
        self.assertEqual(
            self.events(), ["enrolled", "requested", "approved", "applied", "revoked"]
        )
        self.assertEqual(
            [r["sequence"] for r in rows], sorted({r["sequence"] for r in rows})
        )
        for row in rows:
            self.assertEqual(row["reviewer"], "alice")
            self.assertEqual(row["fingerprint"], self.pending.reviewer)
            self.assertTrue(row["recorded_at"].endswith("+00:00"))
        for row in rows[1:4]:
            self.assertEqual(row["request_id"], rows[1]["request_id"])
            self.assertEqual(
                row["proposal_sha256"], hashlib.sha256(self.pending.message).hexdigest()
            )
        self.assertEqual(Roster(self.work, self.roster.directory).history(), [])
        for text in (
            str(self.original),
            SOURCE,
            NEW.strip(),
            "ssh-ed25519",
            "SSH SIGNATURE",
            MANDATE["objective"],
        ):
            self.assertNotIn(text, json.dumps(rows))

    def test_failed_promotion(self):
        with patch.object(signed, "promote", side_effect=OSError("SECRET_FAILURE")):
            self.assertFalse(self.pending.apply(self.signature))
        self.assertEqual(self.events()[-2:], ["approved", "failed"])
        self.assertNotIn("SECRET_FAILURE", str(self.roster.history()))
        verify(self.original)

    def test_interrupted_after_approval(self):
        with (
            patch.object(signed, "promote", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.pending.apply(self.signature)
        self.assertEqual(self.events(), ["enrolled", "requested", "approved"])
        verify(self.original)

    def test_audit_failure_before_edit(self):
        with self.roster._transaction() as db:
            db.execute("""CREATE TRIGGER refuse_approval BEFORE INSERT ON review_history
                       WHEN NEW.event='approved' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with patch.object(signed, "promote") as promote:
            self.assertFalse(self.pending.apply(self.signature))
            promote.assert_not_called()
        self.assertEqual(self.events()[-1], "unavailable")

    def test_audit_failure_after_edit(self):
        with self.roster._transaction() as db:
            db.execute("""CREATE TRIGGER refuse_result BEFORE INSERT ON review_history
                       WHEN NEW.event='applied' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaisesRegex(RuntimeError, "outcome could not be recorded"):
            self.pending.apply(self.signature)
        self.assertEqual(self.events()[-1], "approved")
        verify(self.original, fixed=True)

    def test_revoke_and_audit_share_transaction(self):
        with self.roster._transaction() as db:
            db.execute("""CREATE TRIGGER refuse_revocation BEFORE INSERT ON review_history
                       WHEN NEW.event='revoked' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.roster.revoke("alice")
        self.assertEqual(self.roster.lookup("alice").fingerprint, self.pending.reviewer)
        self.assertEqual(self.events(), ["enrolled", "requested"])

    def test_disconnect_recorded_without_approval(self):
        self.assertFalse(self.pending.apply(b"", refusal="disconnected"))
        self.assertEqual(self.events(), ["enrolled", "requested", "disconnected"])

    def test_timeout_after_write_is_not_recorded_as_failed(self):
        def slow(repo, fixed=False):
            if fixed:
                raise subprocess.TimeoutExpired("test", 10)
            return verify(repo, fixed)

        with patch.object(restricted, "verify", slow):
            self.assertFalse(self.pending.apply(self.signature))
        self.assertEqual((self.original / SOURCE).read_text(), NEW)
        self.assertEqual(self.events()[-2:], ["approved", "observed_after"])
        self.assertEqual(self.pending.outcome, "observed_after")
        self.assertEqual(self.roster.recover(), [])

    def test_controller_observation_summary_is_neutral(self):
        def slow(repo, fixed=False):
            if fixed:
                raise subprocess.TimeoutExpired("test", 10)
            return verify(repo, fixed)

        with patch.object(restricted, "verify", slow):
            self.assertFalse(self.pending.apply(self.signature))
        request_id = json.loads(self.pending.message)["run"]
        out = describe(self.roster.history(request_id))
        self.assertIn(
            "At the time of observation, the file matched the proposed content", out
        )
        self.assertNotIn("Recovery", out)
        self.assertNotIn("applied and verified", out)
        self.assertIn("cannot establish who changed the file", out)

    def test_partial_write_is_recorded_as_conflict(self):
        def partial(original, work, **kwargs):
            (original / SOURCE).write_bytes(b"incomplete")
            raise OSError

        with patch.object(signed, "promote", partial):
            self.assertFalse(self.pending.apply(self.signature))
        self.assertEqual(self.events()[-1], "observed_conflict")

    def test_missing_target_is_recorded_as_unavailable(self):
        def remove(original, work, **kwargs):
            (original / SOURCE).unlink()
            raise OSError

        with patch.object(signed, "promote", remove):
            self.assertFalse(self.pending.apply(self.signature))
        self.assertEqual(self.events()[-1], "observed_unavailable")

    def test_busy_recovery_does_not_waste_approval(self):
        held = threading.Event()

        def recover_briefly():
            with recovery.controller_lock(self.roster.directory, recovery=True):
                held.set()
                time.sleep(0.3)

        thread = threading.Thread(target=recover_briefly)
        thread.start()
        self.assertTrue(held.wait(5))
        try:
            self.assertTrue(self.pending.apply(self.signature))
        finally:
            thread.join()
        self.assertEqual(self.events()[-2:], ["approved", "applied"])

    def test_controller_busy_until_deadline_closes_request(self):
        with recovery.controller_lock(self.roster.directory, recovery=True):
            self.pending._deadline = time.monotonic() + 0.2
            self.assertFalse(self.pending.apply(self.signature))
        self.assertEqual(self.events(), ["enrolled", "requested", "unavailable"])
        verify(self.original)

    def test_manual_review_reports_an_unverified_edit(self):
        def slow(repo, fixed=False):
            if fixed:
                raise subprocess.TimeoutExpired("test", 10)
            return verify(repo, fixed)

        def proof(path):
            return signed.sign(self.key, path.with_suffix("").read_bytes())

        candidate = contextlib.nullcontext((self.original, self.work))
        output = io.StringIO()
        with (
            patch.object(signed.combined, "candidate", return_value=candidate),
            patch.object(signed, "read_decision", return_value="approved"),
            patch.object(signed, "read_proof", proof),
            patch.object(restricted, "verify", slow),
            patch.object(signed.sys, "stdin"),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(signed.manual(self.roster, "alice"), 1)
        self.assertIn("Not verified observed_after", output.getvalue())
