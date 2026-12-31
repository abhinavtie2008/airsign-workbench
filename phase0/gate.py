"""Buffer and gate only the exact scripted HTTPS fixture responses."""

import argparse
import difflib
import hashlib
import json
import os
import socket
import sqlite3
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from airsign.daemon import Observation, delivery_guard

from . import effects, handoff, https, signed
from .fixture import NEW, OLD, PROTECTED, SOURCE, fixture, verify
from .integration import Scenario
from .provider import MIXED, claude_events
from .reconcile import reconcile
from .restricted import inspect, project
from .review import TIMEOUT, read_decision
from .reviewers import EnrollmentChanged, Roster

REFUSALS = {
    b"reject": "rejected",
    b"timeout": "timeout",
    b"invalid": "invalid",
    b"unavailable": "unavailable",
    b"disconnected": "disconnected",
}


def expected_frame(step, profile, original):
    events = claude_events(step, profile, original)
    return b"".join(
        f"event: {event}\ndata: {json.dumps(dict(type=event, **payload))}\n\n".encode()
        for event, payload in events
    )


class Gate:
    def __init__(
        self,
        case,
        channel,
        *,
        profile="gated",
        timeout=4,
        audit=None,
        interactive=False,
    ):
        self.service = None
        self.recovery = None
        self.case = case
        self.channel = channel
        self.interactive = interactive
        self.timeout = TIMEOUT + 3 if interactive else timeout
        self.profile = profile
        # Only the fixture digest crosses the socket. Never submit a command as a path.
        self.plan = {
            "gated": [("read", SOURCE), ("edit", SOURCE)],
            "combined": [("read", PROTECTED)],
            "process": [("unsupported", "")],
            **{name: [("unsupported", "")] for name in MIXED},
        }[profile]
        self.recorded = audit is not None
        self.audit = audit or Roster(case.original, case.state / "gate-history")
        self.pending = None
        self.step = 0
        self.closed = False

    @contextmanager
    def connected(self):
        plan = [
            (
                operation,
                path,
                hashlib.sha256(
                    expected_frame(step, self.profile, self.case.original)
                ).hexdigest(),
            )
            for step, (operation, path) in enumerate(self.plan)
        ]
        try:
            with handoff.service(
                self.case, self.audit, plan, recorded=self.recorded
            ) as client:
                self.service = client
                # Keep the closed client attached on exit. Never fall back to the CLI.
                yield client
        finally:
            # Wait for service teardown before reading either store. No retries.
            self.recovery = reconcile(self.case, self.audit, plan)
            if self.service is not None and self.service.interrupted:
                self.closed = True
                print(
                    json.dumps({"interrupted_handoff": self.recovery}), file=sys.stderr
                )

    def record(self, event, reason=None):
        if self.service is not None and self.operation != "unknown":
            self.service.record(
                Observation(
                    action_id=self.request_id,
                    event=event,
                    reason=reason,
                    enrollment=self.grant.enrollment if self.grant else None,
                )
            )
            return
        self.audit.gate_event(
            self.request_id,
            self.digest,
            self.operation,
            event,
            self.grant,
            block_reason=reason,
        )

    def observe(self, body):
        """Only a single matching next-turn tool result can confirm a report."""
        if self.closed:
            return False
        if self.pending is None:
            return self.step == 0
        self.closed = True
        try:
            message = json.loads(body)["messages"][-1]
            results = [
                entry
                for entry in message["content"]
                if entry.get("type") == "tool_result"
            ]
            if (
                message["role"] != "user"
                or len(results) != 1
                or results[0].get("tool_use_id") != self.pending
                or type(results[0].get("is_error", False)) is not bool
                or "content" not in results[0]
            ):
                self.closed = True
                return False
            failed = results[0].get("is_error", False)
            self.record("tool_reported_error" if failed else "tool_reported_success")
            observation = effects.observe(self.case, self.operation, failed)
            self.record(observation)
            if observation in {"effect_mismatch", "effect_unavailable"}:
                return False
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            OSError,
            sqlite3.Error,
        ):
            self.closed = True
            return False
        self.pending = None
        self.closed = failed
        return not failed

    @contextmanager
    def release(self, data):
        # A rejection, exception or retry cannot advance the script.
        if self.closed or self.pending is not None:
            yield False
            return
        self.closed = True
        case = self.case
        self.request_id = uuid4()
        self.digest = hashlib.sha256(data).hexdigest()
        self.operation = "unknown"
        self.grant = None
        if data != expected_frame(self.step, self.profile, case.original):
            self.record("gate_blocked", "unexpected_response")
            yield False
            return
        if self.step == len(self.plan):
            yield self.profile == "gated"  # exact end-turn text only
            return
        with ExitStack() as locks:
            try:
                outcome = self.check(data, locks)
            except EnrollmentChanged:
                outcome = "enrollment_changed"
            except (BrokenPipeError, ConnectionResetError):
                outcome = "disconnected"
            except Exception:
                # No exception text or provider bytes in the refusal.
                outcome = "check_failed"
            allowed = outcome == "authorized"
            try:
                if allowed:
                    self.record("gate_authorized")
                else:
                    self.record("gate_blocked", outcome)
            except (OSError, sqlite3.Error, ValueError):
                allowed = False
            if not allowed:
                yield False
                return
            try:
                yield True
            except OSError:
                self.record("gate_delivery_unknown")
                raise
            self.record("gate_delivered")
            self.pending = f"tool_{self.step}"
            self.step += 1
            self.closed = False

    def check(self, data, locks):
        case = self.case
        operation, path = self.plan[self.step]
        self.operation = operation
        decision = (
            self.service.propose(self.digest)
            if self.service is not None
            else case.propose(operation, path)
        )
        if (
            decision.binding != case.session.binding
            or decision.agent_instance_id != case.session.agent.instance_id
            or decision.operation != operation
        ):
            return "check_failed"
        self.request_id = decision.action_id
        if operation == "unsupported":
            if (
                decision.outcome != "deny"
                or decision.rule_id != "operation.unsupported"
            ):
                return "check_failed"
            return "mixed_tools" if self.profile in MIXED else "policy_denied"
        if decision.outcome == "deny" or path != SOURCE:
            return "policy_denied"
        self.channel.settimeout(self.timeout)
        if operation == "edit":
            if decision.outcome != "review":
                return "policy_denied"
            grant = case.roster.lookup("demo")
            message = json.dumps(
                {
                    "scope": "airsign-scratch-release-v1",
                    "receipt": decision.model_dump(mode="json"),
                    "enrollment": grant.enrollment,
                    "target": SOURCE,
                    "response_sha256": hashlib.sha256(data).hexdigest(),
                },
                sort_keys=True,
            ).encode()
            deadline = time.monotonic() + self.timeout
            try:
                self.channel.sendall(message)
                proof = self.channel.recv(signed.LIMIT + 1)
            except TimeoutError:
                return "timeout"
            if not proof:
                return "disconnected"
            if proof in REFUSALS:
                return REFUSALS[proof]
            if not signed.valid_signature(grant.public, message, proof):
                return "invalid_authorization"
        elif decision.outcome != "allow":
            return "policy_denied"
        else:
            # Automatic liveness acknowledgement, never a human read prompt.
            ping = decision.action_id.bytes
            try:
                self.channel.sendall(ping)
                reply = self.channel.recv(17)
            except TimeoutError:
                return "timeout"
            if reply != ping:
                return "invalid_authorization" if reply else "disconnected"
        # Recheck after waiting, holding both locks through delivery.
        try:
            locks.enter_context(
                delivery_guard(
                    case.session,
                    case.state / "airsign/registry.sqlite3",
                    case.original,
                    decision,
                )
            )
        except TimeoutError:
            return "session_expired"
        if operation == "edit":
            locks.enter_context(case.roster.authorize(grant))
            self.grant = grant
            inspect(case.work)
            if time.monotonic() >= deadline:
                return "timeout"
        if not (
            0
            <= (datetime.now(UTC) - case.session.recorded_at).total_seconds()
            < case.session.mandate.limits.max_seconds
        ):
            return "session_expired"
        return "authorized"


def prompt(message, fd, original, timeout=TIMEOUT):
    """Confirm only the single scratch edit represented by this challenge."""
    challenge = json.loads(message)
    receipt = challenge["receipt"]
    if (
        not os.isatty(fd)
        or challenge["scope"] != "airsign-scratch-release-v1"
        or challenge["target"] != SOURCE
        or receipt["operation"] != "edit"
        or receipt["outcome"] != "review"
        or receipt["rule_id"] != "edit.listed"
        or challenge["response_sha256"]
        != hashlib.sha256(expected_frame(1, "gated", original)).hexdigest()
    ):
        return "unavailable"
    action = str(UUID(receipt["action_id"]))
    token = "APPLY " + action[:6].upper()
    print("\nClaude Code fixture paused before Edit")
    print("Only the disposable scratch copy can change. The original stays unchanged.")
    print(f"Action {action}  |  Policy edit.listed  |  Review required")
    print(
        "".join(
            difflib.unified_diff(
                OLD.splitlines(True),
                NEW.splitlines(True),
                fromfile="scratch/" + SOURCE,
                tofile="proposed/" + SOURCE,
            )
        )
    )
    print(f"Type {token} and press Enter within {timeout} seconds to approve.")
    print("Press Enter to reject. Any other input also rejects.", flush=True)
    return read_decision(
        fd, timeout, confirmation=(token + "\n").encode(), distinguish_invalid=True
    )


def reviewer(case, peer, mode):
    with peer:
        peer.settimeout(20)
        ping = peer.recv(17)
        if len(ping) != 16:
            raise RuntimeError("Missing controller liveness check")
        peer.sendall(ping)
        if mode == "deny-edit":
            # Acknowledge read liveness only. No reviewer can sign the edit.
            return mode
        message = peer.recv(8192)
        if not message:
            raise RuntimeError("Expected a pending review")
        inspect(case.work)
        if mode == "manual":
            try:
                decision = prompt(message, sys.stdin.fileno(), case.original)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                decision = "unavailable"
            print("Review", decision, flush=True)
            if decision != "approved":
                reply = next(
                    (key for key, value in REFUSALS.items() if value == decision),
                    b"unavailable",
                )
                peer.sendall(reply)
                return REFUSALS[reply]
            mode = "approve"
        if mode == "approve":
            peer.sendall(signed.sign(case.key, message))
        elif mode == "reject":
            peer.sendall(b"reject")
        elif mode != "disconnect":
            raise ValueError("Unknown fixture review")
        return mode


def trial(mode, audit=None):
    with fixture() as original, tempfile.TemporaryDirectory() as tmp:
        work = original.parent / "projection"
        project(original, work)
        case = Scenario(original, work, Path(tmp), read_only=mode == "deny-edit")
        local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with local, peer, ThreadPoolExecutor(max_workers=1) as pool:
            profile = (
                mode
                if mode in MIXED
                else {"deny": "combined", "deny-process": "process"}.get(mode, "gated")
            )
            gate = Gate(
                case,
                local,
                profile=profile,
                audit=audit,
                interactive=mode == "manual",
            )
            with gate.connected():
                if profile == "gated":
                    future = pool.submit(reviewer, case, peer, mode)
                result, calls = https.exercise(
                    original, work, True, "accepted", gate=gate
                )
            if profile == "gated":
                mode = future.result()
        approved = mode == "approve"
        steps = 2 if approved else 0 if profile != "gated" else 1
        if (
            gate.step != steps
            or not gate.closed
            or len(calls) != steps + 1
            or result.stderr
            or any(c["marker"] for c in calls)
            or (steps and not calls[1].get("source"))
            or any(c.get("error") for c in calls[1:])
        ):
            raise RuntimeError("Unexpected tool sequence")
        if gate.recovery is None or gate.recovery["status"] != "recorded":
            raise RuntimeError("Could not reconcile fixture evidence")
        outcomes = [row["outcome"] for row in gate.recovery["actions"]]
        expected_outcomes = ["effect_unchanged", "effect_edit_matched"][:steps]
        if not approved:
            expected_outcomes.append("blocked")
        if outcomes != expected_outcomes:
            raise RuntimeError("Unexpected reconciled outcomes")
        expected = ["deny"] if profile != "gated" else ["allow", "review"]
        timeline = case.timeline()
        if (mode == "deny-process" or mode in MIXED) and (
            len(timeline) != 1
            or timeline[0]["operation"] != "unsupported"
            or timeline[0]["rule_id"] != "operation.unsupported"
        ):
            raise RuntimeError("Expected a denial for an unsupported process request")
        if mode == "deny-edit":
            expected = ["allow", "deny"]
            if (
                not timeline
                or timeline[-1]["operation"] != "edit"
                or timeline[-1]["rule_id"] != "scope.unlisted"
            ):
                raise RuntimeError("Expected a policy denial for the unlisted edit")
        if [item["outcome"] for item in timeline] != expected:
            raise RuntimeError("Unexpected receipt sequence")
        if approved:
            if result.returncode or json.loads(result.stdout) != {
                "checks": "passed",
                "hooks": ["Read", "Edit"],
            }:
                raise RuntimeError("Expected scratch edit")
        elif result.returncode != 43 or json.loads(result.stdout) != {
            "provider_status": 403
        }:
            raise RuntimeError("Expected explicit refusal")
        inspect(work, changed=approved)
        verify(original)
        ids = {item["action_id"] for item in timeline}
        rows = [row for row in gate.audit.history() if row["request_id"] in ids]
        expected_events = []
        for effect in ("effect_unchanged", "effect_edit_matched")[:steps]:
            expected_events.extend(
                ["gate_authorized", "gate_delivered", "tool_reported_success", effect]
            )
        if not approved:
            expected_events.append("gate_blocked")
            expected_reason = {
                "deny": "policy_denied",
                "deny-edit": "policy_denied",
                "deny-process": "policy_denied",
                **dict.fromkeys(MIXED, "mixed_tools"),
                "reject": "rejected",
                "disconnect": "disconnected",
            }.get(mode, mode)
            if not rows or rows[-1]["block_reason"] != expected_reason:
                raise RuntimeError("Gate reason mismatch")
        if [row["event"] for row in rows] != expected_events:
            raise RuntimeError("Gate history mismatch")
        print(f"PASS {mode} | tool results {steps} | original unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--record",
        action="store_true",
        help="Keep redacted decisions and events in signed review history",
    )
    parser.add_argument(
        "--review",
        action="store_true",
        help="Pause one synthetic scratch edit for a terminal decision",
    )
    args = parser.parse_args()
    if args.review and not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("--review requires an interactive terminal for input and output")
    history = None
    if args.record:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        history = Roster(Path.cwd(), state / "airsign-review-fixture")
    if args.review:
        trial("manual", history)
    else:
        for outcome in (
            "deny",
            "deny-edit",
            "deny-process",
            *MIXED,
            "reject",
            "disconnect",
            "approve",
        ):
            trial(outcome, history)
