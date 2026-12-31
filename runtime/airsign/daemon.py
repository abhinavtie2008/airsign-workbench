"""Private Linux adapter channel for a single, ordered simulation session.

The trusted broker owns delivery and signature verification. No listener, tool
executor or provider code runs here. Only digests and bounded observations cross
the inherited socket. The journal must commit its writes before returning.
"""

import multiprocessing
import os
import socket
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from pydantic import Field

from .contracts import Record, Session
from .policy import Request
from .receipts import Completion, Proposal, propose, replay
from .registry import registry


class Step(Record):
    operation: Literal["read", "edit", "unsupported"]
    path: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class Observation(Record):
    action_id: UUID
    event: Literal[
        "gate_blocked",
        "gate_authorized",
        "gate_delivered",
        "gate_delivery_unknown",
        "tool_reported_success",
        "tool_reported_error",
        "effect_unchanged",
        "effect_edit_matched",
        "effect_mismatch",
        "effect_unavailable",
    ]
    reason: (
        Literal[
            "unexpected_response",
            "policy_denied",
            "mixed_tools",
            "check_failed",
            "disconnected",
            "timeout",
            "rejected",
            "invalid",
            "unavailable",
            "invalid_authorization",
            "enrollment_changed",
            "session_expired",
        ]
        | None
    ) = None
    enrollment: str | None = None

    def acknowledgement(self) -> bytes:
        return self.action_id.bytes + self.event.encode()


class Journal(Protocol):
    """Trusted, spawn-safe sink. A failed write must raise before acknowledgment."""

    def decision(self, proposal: Proposal, digest: str) -> None: ...
    def observe(self, proposal: Proposal, digest: str, item: Observation) -> None: ...


def receive(channel: socket.socket) -> bytes:
    packet = channel.recv(4097)
    if not packet or len(packet) > 4096:
        raise ConnectionError("Invalid adapter packet")
    return packet


def _observe(
    channel: socket.socket,
    decision: Proposal,
    step: Step,
    journal: Journal,
    enrollment: str | None,
) -> bool:
    expected = {"gate_blocked", "gate_authorized"}
    success = False
    while True:
        item = Observation.model_validate_json(receive(channel))
        event = item.event
        if item.action_id != decision.action_id or event not in expected:
            raise ValueError("Unexpected adapter event")
        blocked = event == "gate_blocked"
        if blocked != (item.reason is not None):
            raise ValueError("Expected reason only for a refusal")
        if not blocked:
            if step.operation == "edit":
                if (
                    decision.outcome != "review"
                    or not enrollment
                    or item.enrollment != enrollment
                ):
                    raise ValueError("Missing review binding")
            elif decision.outcome != "allow" or item.enrollment is not None:
                raise ValueError("No release permitted")
        elif item.enrollment is not None and (
            step.operation != "edit" or item.enrollment != enrollment
        ):
            raise ValueError("Invalid enrollment")
        journal.observe(decision, step.digest, item)
        channel.sendall(item.acknowledgement())
        if event == "gate_authorized":
            expected = {"gate_delivered", "gate_delivery_unknown"}
        elif event == "gate_delivered":
            expected = {"tool_reported_success", "tool_reported_error"}
        elif event in {"tool_reported_success", "tool_reported_error"}:
            success = event == "tool_reported_success"
            expected = {
                "effect_mismatch",
                "effect_unavailable",
                "effect_edit_matched"
                if success and step.operation == "edit"
                else "effect_unchanged",
            }
        else:
            return success and step.operation == "read" and event == "effect_unchanged"


def _serve(
    channel: socket.socket,
    session: Session,
    database: Path,
    root: Path,
    plan: tuple[Step, ...],
    journal: Journal,
    enrollment: str | None,
    paired_reads: bool = False,
) -> None:
    with channel:
        try:
            prior: list[Proposal | Completion] = []
            for step in plan:
                if receive(channel) != b"propose:" + step.digest.encode():
                    return
                request = Request(
                    binding=session.binding,
                    agent_instance_id=session.agent.instance_id,
                    operation=step.operation,
                    path=step.path,
                )
                with registry(database, root, f"uid:{os.getuid()}") as store:
                    sid = session.binding.session_id
                    if store.get(sid) != session or replay(store, sid) != prior:
                        return
                    decision = propose(store, request)
                journal.decision(decision, step.digest)
                channel.sendall(decision.model_dump_json().encode())
                if not _observe(channel, decision, step, journal, enrollment):
                    return
                prior.append(decision)
                if paired_reads:
                    with registry(database, root, f"uid:{os.getuid()}") as store:
                        history = replay(store, sid)
                    result = history[-1]
                    if (
                        history[:-1] != prior
                        or not isinstance(result, Completion)
                        or result.action_id != decision.action_id
                        or result.result != "succeeded"
                    ):
                        return
                    prior.append(result)
        except (OSError, ValueError, sqlite3.Error):
            # Never retry an uncertain write or return exception text over the wire.
            return


@contextmanager
def delivery_guard(
    session: Session, database: Path, root: Path, decision: Proposal
) -> Iterator[None]:
    """Hold the session revision stable across the trusted broker's delivery.

    Review decisions still require independent signature verification by the
    broker. Never hold this lock while waiting for a reviewer.
    """
    with registry(database, root, f"uid:{os.getuid()}") as store:
        sid = session.binding.session_id
        current = store.require_current(sid, decision.binding)
        history = replay(store, sid)
        if (
            current != session
            or not history
            or history[-1] != decision
            or (decision.operation, decision.outcome)
            not in {("read", "allow"), ("edit", "review")}
        ):
            raise ValueError("No matching pending decision")
        require_active(session, store.get(sid, 1).recorded_at)
        yield


def require_active(session: Session, started: datetime) -> None:
    if (
        not 0
        <= (datetime.now(UTC) - started).total_seconds()
        < session.mandate.limits.max_seconds
    ):
        raise TimeoutError("Expired session")


class Client:
    def __init__(
        self,
        channel: socket.socket,
        session: Session,
        plan: tuple[Step, ...],
        *,
        paired_reads: bool = False,
    ):
        self.channel = channel
        self.session = session
        self.plan = plan
        self.index = 0
        self.stride = 2 if paired_reads else 1
        self.interrupted = False

    def _stop(self) -> None:
        self.interrupted = True
        self.channel.close()

    def exchange(self, packet: bytes) -> bytes:
        try:
            self.channel.sendall(packet)
            return receive(self.channel)
        except OSError:
            self._stop()
            raise

    def propose(self, digest: str) -> Proposal:
        try:
            if self.index >= len(self.plan) or digest != self.plan[self.index].digest:
                raise ValueError("Unexpected step")
            decision = Proposal.model_validate_json(
                self.exchange(b"propose:" + digest.encode())
            )
            if (
                decision.binding != self.session.binding
                or decision.agent_instance_id != self.session.agent.instance_id
                or decision.operation != self.plan[self.index].operation
                or decision.sequence != self.index * self.stride + 1
            ):
                raise ValueError("Unmatched decision")
            self.index += 1
            return decision
        except ValueError:
            self._stop()
            raise ConnectionError("Invalid adapter decision") from None

    def record(self, item: Observation) -> None:
        if self.exchange(item.model_dump_json().encode()) != item.acknowledgement():
            self._stop()
            raise ConnectionError("Unmatched adapter acknowledgment")


@contextmanager
def service(
    session: Session,
    database: Path,
    root: Path,
    plan: tuple[Step, ...],
    journal: Journal,
    *,
    enrollment: str | None = None,
    paired_reads: bool = False,
) -> Iterator[Client]:
    """Spawn a private daemon for a trusted adapter and a fresh session."""
    if paired_reads and any(step.operation != "read" for step in plan):
        raise ValueError("Expected read-only plan")
    local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with local, peer:
        local.settimeout(8)
        process = multiprocessing.get_context("spawn").Process(
            target=_serve,
            args=(
                peer,
                session,
                database,
                root,
                plan,
                journal,
                enrollment,
                paired_reads,
            ),
        )
        process.start()
        peer.close()
        try:
            client = Client(local, session, plan, paired_reads=paired_reads)
            yield client
        finally:
            local.close()
            process.join(2)
            if process.is_alive():
                process.kill()
                process.join()
            if process.exitcode != 0:
                client.interrupted = True
            process.close()
