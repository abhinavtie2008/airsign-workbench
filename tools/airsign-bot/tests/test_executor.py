from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from threading import Lock

import pytest

from airsign_bot.domain import REPO_ID
from airsign_bot.executor import History, Receipt, Result, simulate, verify
from airsign_bot.policy import Dispatch, Proposal, Snapshot

type Fixture = tuple[Dispatch, Snapshot, datetime]


class Service:
    """Only this simulated remote host survives between fresh runner calls."""

    def __init__(self, snapshot: Snapshot) -> None:
        self.state = snapshot
        self.gate = Lock()
        self.serial_lock = Lock()
        self.spent: set[int] = set()
        self.runs: set[int] = set()
        self.effects: set[str] = set()
        self.receipts: list[Receipt] = []
        self.calls = 0
        self.pending = 0
        self.complete = True
        self.failure = ""
        self.queue = ""

    @contextmanager
    def serial(self, queue: str) -> Iterator[bool]:
        with self.serial_lock:
            yield self.pending < 100

    def refresh(self, comment_id: int, run: int) -> Snapshot:
        if self.failure == "deleted":
            raise KeyError("synthetic secret")
        if self.failure == "revoked" and self.spent:
            return self.state.model_copy(update={"enabled": False})
        return self.state

    def history(self, proposal: Proposal) -> History:
        return History(
            self.complete, proposal.effect in self.effects, tuple(self.receipts)
        )

    def reserve(
        self, queue: str, review_id: int, run: int, effect: str, snapshot: Snapshot
    ) -> bool:
        with self.gate:
            if (
                snapshot != self.state
                or review_id in self.spent
                or run in self.runs
                or effect in self.effects
            ):
                return False
            self.spent.add(review_id)
            self.runs.add(run)
            self.effects.add(effect)
            self.queue = queue
            return True

    def simulate_once(self, proposal: Proposal) -> None:
        self.calls += 1
        if self.failure == "timeout":
            raise TimeoutError("synthetic secret")
        if self.failure == "invisible":
            return
        reply = proposal.operation == "discussion_reply"
        self.receipts.append(
            Receipt(
                REPO_ID,
                proposal.operation,
                proposal.target_id,
                self.state.bot_id,
                proposal.discussion if reply else 7,
                13 if reply else None,
                proposal.title,
                proposal.wire_body,
            )
        )
        if self.failure == "lost":
            raise OSError("synthetic secret")


def attempt(fixture: Fixture, host: Service) -> Result:
    req, _, at = fixture
    # Serialize and reload instead of relying on object identity across runs.
    return simulate(
        Dispatch.model_validate_json(req.model_dump_json()),
        host,
        enabled=True,
        job=req.proposal.operation,
        clock=lambda: at,
    )


@pytest.mark.parametrize(
    "reviewed", ["discussion_reply", "create_issue"], indirect=True
)
def test_both_operations(reviewed: Fixture) -> None:
    req, s, at = reviewed
    host = Service(s)
    assert simulate(req, host).outcome == "disabled"
    if req.proposal.operation == "create_issue":
        assert simulate(req, host, enabled=True, clock=lambda: at).reason == "wrong_job"
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: attempt(reviewed, host), range(8)))
    result = attempt(reviewed, host)
    assert result.outcome == "verified" and host.calls == 1
    assert host.queue.endswith("/" + str(req.proposal.target_id))
    assert result.permalink and result.permalink.endswith(
        "discussioncomment-13"
        if req.proposal.operation == "discussion_reply"
        else "issues/7"
    )
    assert "Synthetic" not in repr(result) + repr(host.receipts)
    host.receipts.clear()
    assert attempt(reviewed, host).outcome == "unknown"
    assert host.calls == 1


@pytest.mark.parametrize(
    "failure", ["lost", "timeout", "invisible", "deleted", "revoked"]
)
def test_failure_replay(reviewed: Fixture, failure: str) -> None:
    host = Service(reviewed[1])
    host.failure = failure
    result = attempt(reviewed, host)
    assert result.outcome in {"unknown", "denied"} and "secret" not in repr(result)
    again = attempt(reviewed, host)
    assert again.outcome == (
        "verified"
        if failure == "lost"
        else "denied"
        if failure == "revoked"
        else "unknown"
    )
    assert host.calls == (0 if failure in {"deleted", "revoked"} else 1)


def test_stop_before_send(reviewed: Fixture) -> None:
    req, s, at = reviewed
    host = Service(s)
    host.pending = 100
    assert attempt(reviewed, host).reason == "queue_unavailable"
    host.pending = 0
    host.complete = False
    assert attempt(reviewed, host).reason == "partial_history"
    host.complete = True
    host.state = s.model_copy(update={"policy_digest": "1" * 64})
    assert attempt(reviewed, host).outcome == "denied"
    host.state = s
    times = iter([at, req.expires_at])
    assert (
        simulate(req, host, enabled=True, clock=lambda: next(times)).reason
        == "changed_after_reservation"
    )
    assert attempt(reviewed, host).outcome == "unknown"
    assert host.calls == 0


def test_forgery_and_ambiguity(reviewed: Fixture) -> None:
    req, s, _ = reviewed
    host = Service(s)
    assert attempt(reviewed, host).outcome == "verified"
    receipt = host.receipts[0]
    for fake in (
        replace(receipt, author_id=1),
        replace(receipt, body="forged" + req.proposal.marker),
        replace(receipt, number=33),
        replace(receipt, comment_id=None),
        replace(receipt, repository_id=9),
    ):
        other = Service(s)
        other.receipts = [fake]
        assert attempt(reviewed, other).outcome == "unknown" and other.calls == 0
    assert verify(History(True, None, ()), req.proposal, 3) == Result(
        "unknown", "missing_receipt"
    )
    host.receipts.append(receipt)
    assert attempt(reviewed, host).reason == "conflicting_receipts"


def test_review_cannot_be_spent_again(reviewed: Fixture) -> None:
    _, state, _ = reviewed
    host = Service(state)
    host.spent.add(state.reviews[0].event_id)
    assert attempt(reviewed, host).reason == "reservation_refused"
    assert host.calls == 0
