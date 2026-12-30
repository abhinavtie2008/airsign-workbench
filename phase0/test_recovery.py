"""Crash the isolated controller process, then run recovery in another process."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import recovery, signed
from .fixture import NEW, OLD, SOURCE, fixture
from .restricted import project
from .reviewers import Roster


def worker(mode, key):
    original = Path.cwd()
    work = original.parent / "projection"
    roster = Roster(
        original, Path(os.environ["XDG_STATE_HOME"]) / "airsign-review-fixture"
    )
    pending = signed.Pending(original, work, roster, "alice")
    promote = signed.promote

    def interrupt(*args, **kwargs):
        if mode == "after":
            if not promote(*args, **kwargs):
                raise RuntimeError("Expected verified promotion")
        elif mode == "partial":
            (original / SOURCE).write_bytes(b"incomplete")
        elif mode != "before":
            raise ValueError("Unexpected mode")
        # No finally handlers, SQLite commit or Python cleanup.
        os._exit(77)

    with patch.object(signed, "promote", interrupt):
        pending.apply(signed.sign(key, pending.message))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = signed.disposable_key(state, "reviewer")
        self.original = self.enterContext(fixture())
        self.target = self.original / SOURCE
        self.work = self.original.parent / "projection"
        project(self.original, self.work)
        (self.work / SOURCE).write_text(NEW)
        self.roster = Roster(self.original, state / "airsign-review-fixture")
        self.roster.enroll("alice", self.key.with_suffix(".pub").read_text())
        self.env = {
            **os.environ,
            "XDG_STATE_HOME": str(state),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        }

    def invoke(self, module, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", module, *args],
            cwd=self.original,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, code, proc.stderr)
        return proc.stdout

    def crash(self, mode):
        self.invoke("phase0.test_recovery", mode, str(self.key), code=77)
        self.assertEqual(self.roster.history()[-1]["event"], "approved")

    def check_recovery(self, event):
        request_id = next(
            row["request_id"]
            for row in self.roster.history()
            if row["event"] == "approved"
        )
        raw = self.invoke("phase0.signed", "recover")
        self.assertEqual(json.loads(raw), {"event": event, "request_id": request_id})
        self.assertEqual(self.invoke("phase0.signed", "recover"), "")
        self.assertEqual(self.roster.history()[-1]["event"], event)
        with self.roster._transaction() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM review_recovery").fetchone()[0], 0
            )

    def test_before_write(self):
        self.crash("before")
        self.check_recovery("observed_before")
        self.assertEqual(self.target.read_text(), OLD)

    def test_after_write_and_revocation(self):
        self.crash("after")
        self.roster.revoke("alice")
        before = self.target.stat().st_ctime_ns
        self.check_recovery("observed_after")
        self.assertEqual(self.target.stat().st_ctime_ns, before)
        self.assertEqual(self.target.read_text(), NEW)

    def test_partial_write_preserved(self):
        self.crash("partial")
        self.check_recovery("observed_conflict")
        self.assertEqual(self.target.read_bytes(), b"incomplete")

    def test_substitution(self):
        self.crash("before")
        self.target.rename(self.target.with_suffix(".old"))
        self.target.write_text(NEW)
        self.check_recovery("observed_unavailable")

    def test_symlink(self):
        self.crash("before")
        self.target.unlink()
        self.target.symlink_to(self.work / SOURCE)
        self.check_recovery("observed_unavailable")

    def test_missing_target(self):
        self.crash("before")
        self.target.unlink()
        self.check_recovery("observed_unavailable")
        self.assertFalse(self.target.exists())

    def test_busy_and_other_workspace(self):
        self.crash("before")
        self.assertEqual(Roster(self.work, self.roster.directory).recover(), [])
        with recovery.controller_lock(self.roster.directory):
            self.invoke("phase0.signed", "recover", code=2)
        self.check_recovery("observed_before")

    def test_recovery_rollback(self):
        self.crash("after")
        with self.roster._transaction() as db:
            db.execute("""CREATE TRIGGER refuse_observation BEFORE INSERT ON review_history
                       WHEN NEW.event='observed_after' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.roster.recover()
        with self.roster._transaction() as db:
            db.execute("DROP TRIGGER refuse_observation")
        self.check_recovery("observed_after")


if __name__ == "__main__":
    worker(sys.argv[1], Path(sys.argv[2]))
