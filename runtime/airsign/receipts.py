"""Local simulation events. Never serialize a raw request or tool response."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field

from .contracts import Binding, Positive, Record
from .policy import VERSION, Request, Usage, evaluate
from .registry import Registry

Result = Literal["succeeded", "failed", "skipped"]


class Event(Record):
    schema_version: Literal["1"] = "1"
    source: Literal["simulation"] = "simulation"
    binding: Binding
    sequence: Positive
    recorded_at: AwareDatetime
    action_id: UUID
    agent_instance_id: UUID


class Proposal(Event):
    kind: Literal["decision"] = "decision"
    operation: Literal["read", "edit", "unsupported"]
    policy_version: Literal["local-v1"]
    usage: Usage
    outcome: Literal["allow", "review", "deny"]
    risk: Literal["low", "medium", "high"]
    rule_id: Literal[
        "limits.actions",
        "limits.time",
        "operation.unsupported",
        "path.invalid",
        "path.excluded",
        "path.protected",
        "read.listed",
        "edit.listed",
        "scope.unlisted",
    ]


class Review(Record):
    choice: Literal["approved", "rejected"]
    scratch: Literal["verified", "unverified"] | None = None
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class Completion(Event):
    kind: Literal["result"] = "result"
    result: Result
    review: Review | None = None


def _append(store: Registry, event: Proposal | Completion) -> None:
    store.db.execute(
        """INSERT INTO receipts(project,session,sequence,action,kind,record)
           VALUES(?,?,?,?,?,?)""",
        (
            str(event.binding.project_id),
            str(event.binding.session_id),
            event.sequence,
            str(event.action_id),
            event.kind,
            event.model_dump_json(),
        ),
    )


def _next(store: Registry, binding: Binding) -> int:
    row = store.db.execute(
        "SELECT MAX(sequence) FROM receipts WHERE project=? AND session=?",
        (str(binding.project_id), str(binding.session_id)),
    ).fetchone()
    return (row[0] or 0) + 1


def propose(store: Registry, request: Request) -> Proposal:
    """Evaluate and append under the registry's immediate write transaction."""
    binding = request.binding
    session = store.require_current(binding.session_id, binding)
    if request.agent_instance_id != session.agent.instance_id:
        raise ValueError("Agent mismatch")
    started = store.get(binding.session_id, 1).recorded_at
    now = datetime.now(UTC)
    count = store.db.execute(
        "SELECT COUNT(*) FROM receipts WHERE project=? AND session=? AND kind='decision'",
        (str(binding.project_id), str(binding.session_id)),
    ).fetchone()[0]
    usage = Usage(
        actions_used=count, elapsed_seconds=int((now - started).total_seconds())
    )
    decision = evaluate(session, request, usage, policy_version=VERSION)
    event = Proposal.model_validate(
        dict(
            binding=binding,
            sequence=_next(store, binding),
            recorded_at=now,
            action_id=uuid4(),
            agent_instance_id=session.agent.instance_id,
            operation=request.operation
            if request.operation in ("read", "edit")
            else "unsupported",
            policy_version=VERSION,
            usage=usage,
            outcome=decision.outcome,
            risk=decision.risk,
            rule_id=decision.rule_id,
        )
    )
    _append(store, event)
    return event


def _check_result(proposal: Proposal, result: Result, review: Review | None) -> None:
    if (
        review is not None
        and review.scratch is not None
        and review.choice != "approved"
    ):
        raise ValueError("A scratch effect requires approval")
    if review is not None and (proposal.operation, proposal.outcome, result) != (
        "edit",
        "review",
        "skipped",
    ):
        raise ValueError("Review requires an unexecuted edit")
    if result != "skipped" and proposal.outcome != "allow":
        raise ValueError("Only an allowed simulation can succeed or fail")


def complete(
    store: Registry,
    session_id: UUID,
    action_id: UUID,
    result: Result,
    *,
    review: Review | None = None,
) -> Completion:
    current = store.get(session_id)
    rows = store.db.execute(
        """SELECT record FROM receipts WHERE project=? AND session=? AND action=?
           ORDER BY sequence""",
        (str(current.binding.project_id), str(session_id), str(action_id)),
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("No pending proposal for this action")
    proposal = Proposal.model_validate_json(rows[0][0])
    if (
        proposal.binding != current.binding
        or proposal.action_id != action_id
        or proposal.agent_instance_id != current.agent.instance_id
    ):
        raise ValueError("Stale or mismatched proposal")
    _check_result(proposal, result, review)
    event = Completion(
        binding=current.binding,
        sequence=_next(store, current.binding),
        recorded_at=datetime.now(UTC),
        action_id=action_id,
        agent_instance_id=current.agent.instance_id,
        result=result,
        review=review,
    )
    _append(store, event)
    return event


def replay(store: Registry, session_id: UUID) -> list[Proposal | Completion]:
    """Validate the timeline before returning any events, without evaluating policy."""
    current = store.get(session_id)
    rows = store.db.execute(
        """SELECT sequence,action,kind,record FROM receipts
           WHERE project=? AND session=? ORDER BY sequence""",
        (str(current.binding.project_id), str(session_id)),
    )
    events: list[Proposal | Completion] = []
    pending: dict[UUID, Proposal] = {}
    revision = 1
    for seq, action, kind, raw in rows:
        event = (
            Proposal.model_validate_json(raw)
            if kind == "decision"
            else Completion.model_validate_json(raw)
        )
        if (
            seq != len(events) + 1
            or event.sequence != seq
            or str(event.action_id) != action
            or event.kind != kind
            or event.binding.project_id != current.binding.project_id
            or event.binding.session_id != session_id
            or not revision <= event.binding.revision <= current.binding.revision
            or event.agent_instance_id != current.agent.instance_id
        ):
            raise ValueError("Invalid receipt timeline")
        revision = event.binding.revision
        if isinstance(event, Proposal):
            pending[event.action_id] = event
        else:
            parent = pending.pop(event.action_id, None)
            if parent is None or parent.binding != event.binding:
                raise ValueError("Unmatched result")
            _check_result(parent, event.result, event.review)
        events.append(event)
    return events
