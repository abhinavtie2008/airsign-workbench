"""Exercise the installed adapter contract without provider or phase0 imports."""

import os
import socket
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest
from airsign import daemon
from airsign.contracts import Mandate, Session
from airsign.daemon import Client, Observation, Step, delivery_guard, service
from airsign.receipts import Proposal, replay
from airsign.registry import registry

OWNER = f"uid:{os.getuid()}"
READ = Step(operation="read", path="src/normalize.py", digest="a" * 64)
EDIT = Step(operation="edit", path=READ.path, digest="b" * 64)
DENY = Step(operation="unsupported", path="private-command", digest="c" * 64)


@dataclass
class Log:
    path: Path

    def decision(self, proposal: Proposal, digest: str) -> None:
        with self.path.open("a") as stream:
            print(proposal.action_id, proposal.outcome, file=stream)

    def observe(self, proposal: Proposal, digest: str, item: Observation) -> None:
        with self.path.open("a") as stream:
            print(item.action_id, item.event, file=stream)


@pytest.fixture
def session(tmp_path: Path) -> Session:
    mandate = Mandate.model_validate_json(
        (Path(__file__).resolve().parents[1] / "examples/mandate.json").read_bytes()
    )
    with registry(tmp_path / "db", tmp_path, OWNER, register=True) as store:
        return store.start("local", "broker", mandate)


@contextmanager
def channel(root: Path, session: Session, *steps: Step) -> Iterator[Client]:
    # Exercise the server in this interpreter too, including malformed packets.
    local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with ThreadPoolExecutor(max_workers=1) as pool, local, peer:
        local.settimeout(3)
        peer.settimeout(3)
        worker = pool.submit(
            daemon._serve,
            peer,
            session,
            root / "db",
            root,
            steps,
            Log(root / "events"),
            "demo",
        )
        try:
            yield Client(local, session, steps)
        finally:
            local.close()
            worker.result(timeout=5)


def test_spawn_commit_before_reply_and_restart(
    tmp_path: Path, session: Session
) -> None:
    log = Log(tmp_path / "events")
    db = tmp_path / "db"
    with service(session, db, tmp_path, (READ,), log) as client:
        decision = client.propose(READ.digest)
        with registry(db, tmp_path, OWNER) as store:
            assert replay(store, session.binding.session_id) == [decision]
        assert log.path.read_text() == f"{decision.action_id} allow\n"
        with delivery_guard(session, db, tmp_path, decision):
            client.record(
                Observation(action_id=decision.action_id, event="gate_authorized")
            )
            client.record(
                Observation(action_id=decision.action_id, event="gate_delivered")
            )
        client.record(
            Observation(action_id=decision.action_id, event="tool_reported_success")
        )
        client.record(
            Observation(action_id=decision.action_id, event="effect_unchanged")
        )
        assert log.path.read_text().endswith(f"{decision.action_id} effect_unchanged\n")
    with (
        service(session, db, tmp_path, (READ,), log) as restarted,
        pytest.raises(OSError),
    ):
        restarted.propose(READ.digest)
    assert restarted.interrupted
    assert READ.path not in log.path.read_text()


def test_read_then_review(tmp_path: Path, session: Session) -> None:
    with channel(tmp_path, session, READ, EDIT) as client:
        for step, grant in [(READ, None), (EDIT, "demo")]:
            decision = client.propose(step.digest)
            for event in (
                "gate_authorized",
                "gate_delivered",
                "tool_reported_success",
                "effect_unchanged" if step == READ else "effect_edit_matched",
            ):
                client.record(
                    Observation.model_validate(
                        dict(
                            action_id=decision.action_id, event=event, enrollment=grant
                        )
                    )
                )
    assert (tmp_path / "events").read_text().endswith("effect_edit_matched\n")


def test_deny_commits_only_refusal(tmp_path: Path, session: Session) -> None:
    with channel(tmp_path, session, DENY) as client:
        denied = client.propose(DENY.digest)
        assert denied.outcome == "deny"
        with (
            pytest.raises(ValueError),
            delivery_guard(session, tmp_path / "db", tmp_path, denied),
        ):
            pytest.fail("denial reached delivery")
        client.record(
            Observation(
                action_id=denied.action_id, event="gate_blocked", reason="policy_denied"
            )
        )
    assert DENY.path.encode() not in (tmp_path / "db").read_bytes()
    assert (tmp_path / "events").read_text().endswith("gate_blocked\n")


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_action",
        "premature",
        "enrollment",
        "missing_reason",
        "deny",
        "review",
        "wrong_reply",
        "unwritable",
    ],
)
def test_invalid_exchange_closes(tmp_path: Path, session: Session, fault: str) -> None:
    step = {"review": EDIT, "deny": DENY}.get(fault, READ)
    with channel(tmp_path, session, step) as client:
        decision = client.propose(step.digest)
        if fault == "unwritable":
            (tmp_path / "events").unlink()
            (tmp_path / "events").mkdir()
        item = Observation(
            action_id=uuid4() if fault == "wrong_action" else decision.action_id,
            event="effect_unchanged"
            if fault == "premature"
            else "gate_blocked"
            if fault == "missing_reason"
            else "gate_authorized",
            enrollment="unknown" if fault == "enrollment" else None,
        )
        with pytest.raises(OSError):
            if fault == "wrong_reply":
                client.propose(READ.digest)
            else:
                client.record(item)
        assert client.interrupted and client.channel.fileno() == -1
    if fault != "unwritable":
        assert len((tmp_path / "events").read_text().splitlines()) == 1


def test_stale_revision_and_wrong_frame(tmp_path: Path, session: Session) -> None:
    with channel(tmp_path, session, READ) as client, pytest.raises(OSError):
        client.exchange(b"propose:" + EDIT.digest.encode())
    assert not (tmp_path / "events").exists()
    with channel(tmp_path, session, READ) as client:
        decision = client.propose(READ.digest)
        with registry(tmp_path / "db", tmp_path, OWNER) as store:
            store.revise(session.binding.session_id, session.binding, session.mandate)
        with (
            pytest.raises(ValueError),
            delivery_guard(session, tmp_path / "db", tmp_path, decision),
        ):
            pytest.fail("stale decision reached delivery")
    with channel(tmp_path, session, READ) as client, pytest.raises(OSError):
        client.propose(READ.digest)


def test_mismatched_ack_closes(tmp_path: Path, session: Session) -> None:
    local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with local, peer:
        client = Client(local, session, (READ,))
        peer.sendall(b"wrong")
        with pytest.raises(ConnectionError):
            client.record(Observation(action_id=uuid4(), event="gate_delivered"))
        assert client.interrupted
