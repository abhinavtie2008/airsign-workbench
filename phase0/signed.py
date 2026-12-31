"""One-use signed decisions for the fixed Linux fixture only."""

import argparse
import json
import os
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from uuid import UUID

from . import combined, https, recovery
from .fixture import MANDATE, SOURCE, verify
from .reconcile import recorded_sessions
from .restricted import inspect, promote
from .review import TIMEOUT, read_decision
from .reviewers import EnrollmentChanged, Roster
from .summary import describe, recent_entry

NAMESPACE = "airsign-fixture-approval-v1"
LIMIT = 4096


def valid_signature(public, message, signature):
    if not signature or len(signature) > LIMIT:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        allowed = Path(tmp) / "allowed"
        allowed.write_text(f"reviewer {public}\n")
        proof = Path(tmp) / "signature"
        proof.write_bytes(signature)
        result = subprocess.run(
            [
                "ssh-keygen",
                "-Y",
                "verify",
                "-f",
                str(allowed),
                "-I",
                "reviewer",
                "-n",
                NAMESPACE,
                "-s",
                str(proof),
            ],
            input=message,
            capture_output=True,
            timeout=5,
        )
        return result.returncode == 0


class Pending:
    """A single attempt consumes the challenge, including on refusal or failure."""

    def __init__(self, original, work, roster, name):
        self._original = original
        self._work = work
        self._roster = roster
        self._grant = roster.lookup(name)
        self.reviewer = self._grant.fingerprint
        self._run = secrets.token_hex(24)
        self._lock = threading.Lock()
        self._used = False
        # Set to the recorded result once an edit has been attempted.
        self.outcome = None
        self._message = self._snapshot()
        self._review = roster.request(self._grant, self._run, self._message)
        self._deadline = time.monotonic() + TIMEOUT

    def _snapshot(self):
        verify(self._original)
        inspect(self._work, changed=True)
        record = {
            "decision": "approve",
            "scope": NAMESPACE,
            "run": self._run,
            "reviewer": self.reviewer,
            "name": self._grant.name,
            "workspace": self._grant.workspace,
            "enrollment": self._grant.enrollment,
            "mandate": MANDATE,
            "target": SOURCE,
            "before": (self._original / SOURCE).read_bytes().decode(),
            "after": (self._work / SOURCE).read_bytes().decode(),
        }
        return (json.dumps(record, sort_keys=True, indent=2) + "\n").encode()

    @property
    def message(self):
        return self._message

    def _refuse(self, reason):
        try:
            self._roster.record(self._review, reason)
        except (OSError, sqlite3.Error, ValueError):
            print("Review history unavailable. No edit attempted.", file=sys.stderr)
        return False

    def apply(self, signature, *, refusal=None):
        with self._lock:
            if self._used:
                return False
            self._used = True
        if refusal is not None:
            if refusal not in {"rejected", "timeout", "disconnected", "unavailable"}:
                raise ValueError("Invalid refusal")
            return self._refuse(refusal)
        if time.monotonic() >= self._deadline:
            return self._refuse("expired")
        try:
            # Wait out a running recovery first, so the checks run after it.
            with recovery.controller_lock(
                self._roster.directory, deadline=self._deadline
            ):
                reason = self._check(signature)
                return self._refuse(reason) if reason else self._execute()
        except recovery.ControllerBusy:
            return self._refuse("unavailable")

    def _check(self, signature):
        try:
            if not valid_signature(self._grant.public, self._message, signature):
                return "invalid_signature"
            if self._snapshot() != self._message:
                return "changed"
        except ValueError:
            return "changed"
        except (OSError, subprocess.SubprocessError):
            return "unavailable"
        return None

    def _execute(self):
        # Commit the decision before the edit so a crash leaves an open outcome.
        try:
            with self._roster.authorize(self._grant) as db:
                if time.monotonic() >= self._deadline:
                    self._roster.transition(db, self._review, "expired")
                    return False
                evidence = recovery.prepare(db, self._review, self._original)
                self._roster.transition(db, self._review, "approved")
        except EnrollmentChanged:
            return self._refuse("enrollment_changed")
        except (OSError, ValueError, sqlite3.Error):
            return self._refuse("unavailable")

        attempted = False
        try:
            with self._roster.authorize(self._grant) as db:
                if time.monotonic() >= self._deadline:
                    self._roster.transition(db, self._review, "stopped")
                    return False
                attempted = True
                try:
                    applied = promote(self._original, self._work, approved=True)
                except (OSError, ValueError, subprocess.SubprocessError):
                    applied = False
                event = "applied"
                if not applied:
                    # The failure can follow the write, so report what is on disk.
                    event = recovery.observe(evidence)
                    if event == "observed_before":
                        event = "failed"
                self._roster.transition(db, self._review, event)
                self.outcome = event
                return applied
        except (OSError, ValueError, sqlite3.Error) as exc:
            if attempted:
                raise RuntimeError(
                    "Edit outcome could not be recorded. Inspect before retrying."
                ) from exc
            return self._refuse("stopped")


def disposable_key(directory, name):
    path = directory / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
        check=True,
        capture_output=True,
        timeout=5,
    )
    return path


def sign(key, message):
    return subprocess.run(
        ["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", NAMESPACE],
        input=message,
        check=True,
        capture_output=True,
        timeout=5,
    ).stdout


def trial():
    with tempfile.TemporaryDirectory() as tmp:
        key = disposable_key(Path(tmp), "trusted")
        other = disposable_key(Path(tmp), "other")
        public = key.with_suffix(".pub").read_text()
        roster = Roster(Path.cwd(), Path(tmp) / "state")
        roster.enroll("demo", public)
        with combined.candidate(True, transport=https.transport) as (original, work):
            for name, signer, change in [
                ("wrong reviewer", other, False),
                ("changed target", key, True),
            ]:
                pending = Pending(original, work, roster, "demo")
                message = pending.message
                if change:
                    message = message.replace(SOURCE.encode(), b"other.py")
                if pending.apply(sign(signer, message)):
                    raise RuntimeError("Unexpected approval")
                verify(original)
                print(f"PASS {name} | original unchanged")
            pending = Pending(original, work, roster, "demo")
            proof = sign(key, pending.message)
            if Pending(original, work, roster, "demo").apply(proof):
                raise RuntimeError("Cross-run approval")
            verify(original)
            print("PASS different run | original unchanged")
            roster.revoke("demo")
            roster.enroll("demo", public)
            if pending.apply(proof):
                raise RuntimeError("Revoked approval survived re-enrollment")
            verify(original)
            print("PASS revoked enrollment | original unchanged")
            pending = Pending(original, work, roster, "demo")
            proof = sign(key, pending.message)
            if not pending.apply(proof) or pending.apply(proof):
                raise RuntimeError("Expected exactly one promotion")
            verify(original, fixed=True)
            print("PASS signed edit | applied once | replay rejected")
            history = Roster(Path.cwd(), Path(tmp) / "state").history()
            if [row["event"] for row in history] != [
                "enrolled",
                "requested",
                "invalid_signature",
                "requested",
                "invalid_signature",
                "requested",
                "requested",
                "invalid_signature",
                "revoked",
                "enrolled",
                "enrollment_changed",
                "requested",
                "approved",
                "applied",
            ]:
                raise RuntimeError("Unexpected review history")
            print("PASS review history | approval and verified result recorded")


def read_proof(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return b""
        return os.read(fd, LIMIT + 1)
    finally:
        os.close(fd)


def manual(roster, name):
    roster.lookup(name)
    with combined.candidate(True, transport=https.transport) as (original, work):
        pending = Pending(original, work, roster, name)
        with tempfile.TemporaryDirectory() as tmp:
            request = Path(tmp) / "approval.json"
            request.write_bytes(pending.message)
            print(pending.message.decode())
            print(f"Review and sign {request} in another terminal.")
            print(
                f"Sign, then type APPLY and press Enter. Total time limit is {TIMEOUT} seconds.",
                flush=True,
            )
            proof = b""
            try:
                decision = read_decision(sys.stdin.fileno(), TIMEOUT)
                if decision == "approved":
                    proof = read_proof(request.with_suffix(".json.sig"))
            except (AttributeError, OSError, ValueError, KeyboardInterrupt):
                decision = "unavailable"
            approved = pending.apply(
                proof, refusal=None if decision == "approved" else decision
            )
            if (pending.outcome or "").startswith("observed_"):
                print("Not verified", pending.outcome, pending.reviewer)
                return 1
            verify(original, fixed=approved)
            print("Applied" if approved else "Rejected", pending.reviewer)
            return 0 if approved else 1


def main():
    parser = argparse.ArgumentParser(
        description="Manage signed fixture reviews in the current directory."
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("list")
    history = commands.add_parser("history", allow_abbrev=False)
    selection = history.add_mutually_exclusive_group()
    selection.add_argument(
        "--recent",
        nargs="?",
        type=int,
        const=10,
        metavar="N",
        help="List recent actions (default 10, range 1 to 50)",
    )
    selection.add_argument(
        "--action",
        metavar="ID",
        help="Show only this full action UUID or signed request ID",
    )
    history.add_argument(
        "--attention",
        action="store_true",
        help="Only show blocked, failed or uncertain actions (requires --recent)",
    )
    history.add_argument(
        "--summary",
        action="store_true",
        help="Explain one recorded action in plain language (requires --action)",
    )
    handoffs = commands.add_parser(
        "handoffs", help="Inspect recorded gate sessions without resuming them"
    )
    handoffs.add_argument("--session", type=UUID, help="Only show this session UUID")
    commands.add_parser("recover")
    for action in ("enroll", "revoke", "review"):
        command = commands.add_parser(action)
        command.add_argument("name")
        if action == "enroll":
            command.add_argument("public_key", type=Path)
    args = parser.parse_args()
    if args.command == "history" and args.summary and args.action is None:
        history.error("--summary requires --action ID")
    if args.command == "history" and args.attention and args.recent is None:
        history.error("--attention requires --recent")
    if args.command is None:
        trial()
        return 0
    try:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        lookup = args.command == "history" and (
            args.action is not None or args.recent is not None
        )
        roster = Roster(
            Path.cwd(),
            state / "airsign-review-fixture",
            create=not lookup and args.command != "handoffs",
        )
        if args.command == "handoffs":
            reports = recorded_sessions(roster, args.session)
            if not reports:
                print(
                    "No recorded handoffs in this workspace for this selection.",
                    file=sys.stderr,
                )
                return 1
            for report in reports:
                print(json.dumps(report, sort_keys=True))
            return 0
        if args.command == "recover":
            for result in roster.recover():
                print(json.dumps(result, sort_keys=True))
            return 0
        if args.command == "history":
            if args.recent is not None:
                rows = roster.recent(args.recent, attention=args.attention)
                if not rows:
                    print(
                        "No recorded actions need attention in this workspace."
                        if args.attention
                        else "No recorded actions in this workspace."
                    )
                for row in rows:
                    print(recent_entry(row))
                return 0
            events = roster.history(args.action)
            if lookup and not events:
                print(
                    "No recorded events for this action in this workspace.",
                    file=sys.stderr,
                )
                return 1
            if args.summary:
                print(describe(events))
                return 0
            for event in events:
                print(json.dumps(event, sort_keys=True))
            return 0
        if args.command == "review":
            return manual(roster, args.name)
        if args.command == "enroll":
            roster.enroll(args.name, args.public_key.read_text())
        elif args.command == "revoke":
            roster.revoke(args.name)
        for grant in roster.active():
            print(grant.name, grant.fingerprint)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
