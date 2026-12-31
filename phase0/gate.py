"""Buffer and gate only the exact scripted HTTPS fixture responses."""

import hashlib
import json
import os
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from airsign.receipts import replay
from airsign.registry import registry

from . import https, signed
from .fixture import PROTECTED, SOURCE, fixture, verify
from .integration import Scenario
from .provider import claude_events
from .restricted import inspect, project


def expected_frame(step, profile, original):
    events = claude_events(step, profile, original)
    return b"".join(
        f"event: {event}\ndata: {json.dumps(dict(type=event, **payload))}\n\n".encode()
        for event, payload in events
    )


class Gate:
    def __init__(self, case, channel, *, protected=False, timeout=4):
        self.case = case
        self.channel = channel
        self.timeout = timeout
        self.profile = "combined" if protected else "gated"
        self.plan = (
            [("read", PROTECTED)] if protected else [("read", SOURCE), ("edit", SOURCE)]
        )
        self.step = 0
        self.closed = False

    @contextmanager
    def release(self, data):
        # A rejection, exception or retry cannot advance the script.
        if self.closed:
            yield False
            return
        self.closed = True
        case = self.case
        if data != expected_frame(self.step, self.profile, case.original):
            yield False
            return
        if self.step == len(self.plan):
            yield self.profile == "gated"  # exact end-turn text only
            return
        with ExitStack() as locks:
            try:
                allowed = self.check(data, locks)
            except Exception:
                # No exception text or provider bytes in the refusal.
                allowed = False
            yield allowed
            if allowed:
                self.step += 1
                self.closed = False

    def check(self, data, locks):
        case = self.case
        operation, path = self.plan[self.step]
        decision = case.propose(operation, path)
        if decision.outcome == "deny" or path != SOURCE:
            return False
        self.channel.settimeout(self.timeout)
        if operation == "edit":
            if decision.outcome != "review":
                return False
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
            self.channel.sendall(message)
            proof = self.channel.recv(signed.LIMIT + 1)
            if not signed.valid_signature(grant.public, message, proof):
                return False
        elif decision.outcome != "allow":
            return False
        else:
            # Automatic liveness acknowledgement, never a human read prompt.
            ping = decision.action_id.bytes
            self.channel.sendall(ping)
            if self.channel.recv(17) != ping:
                return False
        # Recheck after waiting, holding both locks through delivery.
        store = locks.enter_context(
            registry(
                case.state / "airsign/registry.sqlite3",
                case.original,
                f"uid:{os.getuid()}",
            )
        )
        sid = case.session.binding.session_id
        current = store.require_current(sid, decision.binding)
        if current != case.session or replay(store, sid)[-1] != decision:
            return False
        if operation == "edit":
            locks.enter_context(case.roster.authorize(grant))
            inspect(case.work)
            if time.monotonic() >= deadline:
                return False
        return (
            0
            <= (datetime.now(UTC) - current.recorded_at).total_seconds()
            < current.mandate.limits.max_seconds
        )


def reviewer(case, peer, mode):
    with peer:
        peer.settimeout(20)
        ping = peer.recv(17)
        if len(ping) != 16:
            raise RuntimeError("Missing controller liveness check")
        peer.sendall(ping)
        message = peer.recv(8192)
        if not message:
            raise RuntimeError("Expected a pending review")
        inspect(case.work)
        if mode == "approve":
            peer.sendall(signed.sign(case.key, message))
        elif mode == "reject":
            peer.sendall(b"reject")
        elif mode != "disconnect":
            raise ValueError("Unknown fixture review")


def trial(mode):
    with fixture() as original, tempfile.TemporaryDirectory() as tmp:
        work = original.parent / "projection"
        project(original, work)
        case = Scenario(original, work, Path(tmp))
        local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with local, peer, ThreadPoolExecutor(max_workers=1) as pool:
            gate = Gate(case, local, protected=mode == "deny")
            if mode != "deny":
                future = pool.submit(reviewer, case, peer, mode)
            result, calls = https.exercise(original, work, True, "accepted", gate=gate)
            if mode != "deny":
                future.result()
        approved = mode == "approve"
        steps = 2 if approved else 0 if mode == "deny" else 1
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
        expected = ["deny"] if mode == "deny" else ["allow", "review"]
        if [item["outcome"] for item in case.timeline()] != expected:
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
        print(f"PASS {mode} | tool results {steps} | original unchanged")


if __name__ == "__main__":
    for outcome in ("deny", "reject", "disconnect", "approve"):
        trial(outcome)
