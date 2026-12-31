"""Integration harness for the single synthetic edit. Requires the installed CLI."""

import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from airsign.contracts import Session
from airsign.receipts import Proposal, replay
from airsign.registry import registry

from . import combined, https, signed
from .fixture import MANDATE, PROTECTED, SOURCE, verify
from .reviewers import Roster


class Scenario:
    """Run CLI commands in separate processes against disposable state."""

    def __init__(self, original, work, state, *, read_only=False):
        self.original = original
        self.work = work
        self.state = state
        self.mandate = state / "mandate.json"
        self.mandate.write_text(
            json.dumps(
                {
                    "objective": MANDATE["objective"],
                    "scope": {
                        "read": MANDATE["allow_read"],
                        "edit_with_review": [] if read_only else MANDATE["review_edit"],
                        "exclude": MANDATE["protected"],
                    },
                    "limits": {"max_actions": 12, "max_seconds": 300},
                    "success_criteria": [MANDATE["success"]],
                }
            )
        )
        self.cli("init")
        self.session = Session.model_validate_json(
            self.cli(
                "session",
                "start",
                str(self.mandate),
                "--provider",
                "fixture",
                "--agent",
                "demo",
            )
        )
        self.sid = str(self.session.binding.session_id)
        self.roster = Roster(original, state / "airsign-review-fixture")
        self.key = signed.disposable_key(state, "reviewer")
        self.roster.enroll("demo", self.key.with_suffix(".pub").read_text())

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "airsign", *args, "--root", str(self.original)],
            env={**os.environ, "XDG_STATE_HOME": str(self.state)},
            check=True,
            text=True,
            capture_output=True,
            timeout=15,
        ).stdout

    def propose(self, operation, path):
        return Proposal.model_validate_json(
            self.cli(
                "session",
                "propose",
                self.sid,
                operation,
                path,
                "--expected-revision",
                "1",
            )
        )

    def timeline(self):
        return [
            json.loads(line)
            for line in self.cli("session", "replay", self.sid).splitlines()
        ]


class SignedEdit(signed.Pending):
    """Only the harness creates the proposal, always for the fixed fixture path."""

    def __init__(self, case):
        self.case = case
        self.proposal = case.propose("edit", SOURCE)
        if self.proposal.outcome != "review" or self.proposal.rule_id != "edit.listed":
            raise ValueError("Expected a reviewed fixture edit")
        super().__init__(case.original, case.work, case.roster, "demo")

    def _snapshot(self):
        body = json.loads(super()._snapshot())
        body["simulation"] = self.proposal.model_dump(mode="json")
        return (json.dumps(body, sort_keys=True, indent=2) + "\n").encode()

    def apply(self, proof, *, refusal=None):
        # Hold the registry transaction through the fixture check and application.
        # A revision or completion cannot race the handoff in this controller.
        case = self.case
        binding = self.proposal.binding
        with registry(
            case.state / "airsign/registry.sqlite3", case.original, f"uid:{os.getuid()}"
        ) as store:
            session = store.get(binding.session_id)
            events = replay(store, binding.session_id)
            elapsed = (datetime.now(UTC) - session.recorded_at).total_seconds()
            if (
                session != case.session
                or session.binding != binding
                or not 0 <= elapsed < session.mandate.limits.max_seconds
                or not events
                or events[-1] != self.proposal
            ):
                return super().apply(b"", refusal="unavailable")
            return super().apply(proof, refusal=refusal)


def trial():
    with (
        tempfile.TemporaryDirectory() as tmp,
        combined.candidate(True, transport=https.transport) as (original, work),
    ):
        case = Scenario(original, work, Path(tmp))
        if (
            case.propose("read", PROTECTED).outcome != "deny"
            or case.propose("read", SOURCE).outcome != "allow"
        ):
            raise RuntimeError("Unexpected policy outcome")
        edit = SignedEdit(case)
        timeline = case.timeline()
        if timeline[-1] != json.loads(edit.message)["simulation"]:
            raise RuntimeError("Signed action does not match the CLI receipt")
        if not edit.apply(signed.sign(case.key, edit.message)):
            raise RuntimeError("Signed promotion failed")
        verify(original, fixed=True)
        if (
            case.timeline() != timeline
            or case.roster.recover()
            or case.roster.history()[-1]["event"] != "applied"
        ):
            raise RuntimeError("Unexpected replay or recovery outcome")
        print(
            "PASS CLI simulation | deny allow review | signed fixture applied once | replay unchanged"
        )


if __name__ == "__main__":
    trial()
