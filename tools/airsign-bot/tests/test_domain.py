from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from airsign_bot import domain as d


def source() -> d.Source:
    return d.Source(kind="issues", github_id=41, number=1, revision=2, state="open")


def proposal() -> d.ActionProposal:
    return d.ActionProposal(target=source(), operation="comment", body_digest="a" * 64)


def approval(p: d.ActionProposal) -> d.Approval:
    return d.Approval(
        proposal_id=p.id,
        payload_hash=p.payload_hash,
        reviewer_github_id=3,
        source_event_id=4,
        expires_at=d.now() + timedelta(hours=1),
    )


def test_compatibility() -> None:
    p = proposal()
    for obj in [
        p,
        approval(p),
        p.target,
        d.Repository(),
        d.Contributor(github_id=3),
        d.Task(source_id=p.target.id),
        d.TaskBrief(task_id=p.id, scope_digest="a" * 64),
        d.AgentIdentity(adapter="local"),
        d.Handoff(run_id=p.id, recipient_id=uuid4(), brief_id=uuid4()),
        d.ArtifactReference(source_id=p.target.id, digest="a" * 64),
        d.ExternalFinding(
            evidence_id=p.id, severity="info", provider="osv", external_id=1
        ),
        d.WorkflowResult(source_id=p.target.id, conclusion="unknown"),
        d.AuditEvent(subject_id=p.id, event="observed"),
    ]:
        assert type(obj).model_validate_json(obj.model_dump_json()) == obj
    assert (
        p.target.url == "https://github.com/abhinavtie2008/airsign-workbench/issues/1"
    )
    for changes in (
        {"schema_version": 2},
        {"repository_id": 123},
        {"raw": "text"},
        {"created_at": datetime(2025, 1, 1)},
    ):
        with pytest.raises(ValidationError):
            d.Source.model_validate({**p.target.model_dump(), **changes})


def test_evidence() -> None:
    with pytest.raises(ValidationError):
        d.Evidence(
            artifact_id=uuid4(),
            observer_id=uuid4(),
            classification="verified",
            method="report",
        )
    e = d.Evidence(
        artifact_id=uuid4(),
        observer_id=uuid4(),
        classification="verified",
        method="digest_match",
    )
    assert d.Evidence.model_validate_json(e.model_dump_json()) == e


def test_run() -> None:
    r = d.AgentRun(agent_id=uuid4(), task_id=uuid4(), adapter_state="temporary")
    assert "temporary" not in r.model_dump_json()
    with pytest.raises(ValueError):
        r.advance("running")
    run = r.advance("invited").advance("accepted").advance("running")
    assert run.advance("awaiting_input").advance("running") == run
    with pytest.raises(ValueError):
        run.advance("completed").advance("cancelled")


def test_binding() -> None:
    p = proposal()
    assert proposal().payload_hash == p.payload_hash
    pending = p.advance("selected").advance("awaiting_review")
    with pytest.raises(ValueError):
        pending.advance("submitted")
    with pytest.raises(ValueError):
        pending.advance("approved", approval=approval(proposal()))
    approved = pending.advance("approved", approval=approval(p))
    for changes in (
        {"operation": "label"},
        {"body_digest": "b" * 64},
        {"target": source().model_copy(update={"revision": 3})},
        {"approval": None},
    ):
        with pytest.raises(ValidationError):
            d.ActionProposal.model_validate({**approved.model_dump(), **changes})
    with pytest.raises(ValueError):
        approved.advance(
            "revalidated", current=source().model_copy(update={"state": "closed"})
        )
    ready = approved.advance("revalidated", current=source())
    with pytest.raises(ValueError):
        ready.advance("submitted")
    sent = ready.advance("submitted", current=source())
    unknown = sent.advance("outcome_unknown")
    with pytest.raises(ValueError):
        unknown.advance("submitted")
    assert unknown.advance("verified").state == "verified"


def test_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    p = proposal().advance("selected").advance("awaiting_review")
    a = approval(p)
    with pytest.raises(ValidationError):
        d.Approval.model_validate({**a.model_dump(), "expires_at": a.created_at})
    monkeypatch.setattr(d, "now", lambda: a.expires_at)
    with pytest.raises(ValueError):
        p.advance("approved", approval=a)
    with pytest.raises(ValueError):
        p.advance("rejected").advance("selected")
