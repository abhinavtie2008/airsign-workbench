"""Offline contract for a single protected action. No production transport."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from .domain import REPO, REPO_ID, now
from .policy import VERSION, Dispatch, Operation, Proposal, Snapshot, evaluate

PILOT: Operation = "discussion_reply"


@dataclass(frozen=True)
class Receipt:
    repository_id: int
    operation: Operation
    target_id: int
    author_id: int
    number: int
    comment_id: int | None
    title: str = field(repr=False)
    body: str = field(repr=False)


@dataclass(frozen=True)
class History:
    complete: bool
    attempted: bool | None
    receipts: tuple[Receipt, ...]


@dataclass(frozen=True)
class ReceiptPage:
    rows: tuple[Receipt, ...]
    next_cursor: str | None


def collect_history(
    fetch: Callable[[str | None], ReceiptPage | None], attempted: bool | None
) -> History:
    """A missing page, cursor loop or exceeded budget cannot prove absence."""
    cursor: str | None = None
    seen: set[str] = set()
    rows: list[Receipt] = []
    for _ in range(100):
        page = fetch(cursor)
        if page is None:
            break
        rows.extend(page.rows)
        cursor = page.next_cursor
        if cursor is None:
            return History(True, attempted, tuple(rows))
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
    return History(False, attempted, ())


@dataclass(frozen=True)
class Result:
    outcome: Literal["disabled", "denied", "unknown", "verified"]
    reason: str
    permalink: str | None = None
    policy: str = VERSION


class Simulation(Protocol):
    """Synthetic host only. Reservations must outlive the invoking runner."""

    def serial(self, queue: str) -> AbstractContextManager[bool]: ...
    def refresh(self, comment_id: int, run: int) -> Snapshot: ...
    def history(self, proposal: Proposal) -> History: ...
    def reserve(
        self, queue: str, review_id: int, run: int, effect: str, snapshot: Snapshot
    ) -> bool:
        """Atomic compare-and-reserve. Reject drift, spent keys and queue overflow."""
        ...

    def simulate_once(self, proposal: Proposal) -> None: ...


def verify(history: History, p: Proposal, bot_id: int) -> Result | None:
    if history.complete is not True:
        return Result("unknown", "partial_history")
    matches = [
        r
        for r in history.receipts
        if type(r.author_id) is int and r.author_id == bot_id and p.marker in r.body
    ]
    if not matches:
        return (
            None if history.attempted is False else Result("unknown", "missing_receipt")
        )
    if len(matches) != 1:
        return Result("unknown", "conflicting_receipts")
    r = matches[0]
    if (
        r.repository_id != REPO_ID
        or r.target_id != p.target_id
        or r.operation != p.operation
        or r.body != p.wire_body
        or r.title != p.title
        or type(r.number) is not int
        or r.number <= 0
    ):
        return Result("unknown", "unverified_receipt")
    if p.operation == "discussion_reply":
        if (
            r.number != p.discussion
            or type(r.comment_id) is not int
            or r.comment_id <= 0
        ):
            return Result("unknown", "wrong_thread")
        path = f"discussions/{r.number}#discussioncomment-{r.comment_id}"
    else:
        if r.comment_id is not None:
            return Result("unknown", "wrong_object")
        path = f"issues/{r.number}"
    return Result("verified", "matching_receipt", f"https://github.com/{REPO}/{path}")


def simulate(
    request: Dispatch,
    host: Simulation,
    *,
    enabled: bool = False,
    job: Operation = PILOT,
    clock: Callable[[], datetime] = now,
) -> Result:
    """Run the contract on a fixture. No CLI, environment or event enables it."""
    if enabled is not True:
        return Result("disabled", "off")
    try:
        req = Dispatch.model_validate(request)
        p = req.proposal
        if job != p.operation:
            return Result("denied", "wrong_job")
        queue = f"{REPO_ID}/{job}/{p.target_id}"
        with host.serial(queue) as acquired:
            if acquired is not True:
                return Result("unknown", "queue_unavailable")
            state = Snapshot.model_validate(host.refresh(p.comment_id, req.run))
            # A historical result can resolve a lost response, never authorize a send.
            existing = verify(host.history(p), p, state.bot_id)
            if existing:
                return existing
            decision = evaluate(req, state, clock())
            if decision.verdict != "simulation_only":
                return Result("denied", decision.reason)
            if (
                host.reserve(queue, state.reviews[0].event_id, req.run, p.effect, state)
                is not True
            ):
                return Result("unknown", "reservation_refused")
            # Never release the spent review, even when the last check fails.
            latest = host.refresh(p.comment_id, req.run)
            if (
                latest != state
                or evaluate(req, latest, clock()).verdict != "simulation_only"
            ):
                return Result("denied", "changed_after_reservation")
            host.simulate_once(p)
            observed = verify(host.history(p), p, state.bot_id)
            return observed or Result("unknown", "unconfirmed_attempt")
    except (OSError, ValueError, TypeError, AttributeError, LookupError, OverflowError):
        return Result("unknown", "evidence_unavailable")
