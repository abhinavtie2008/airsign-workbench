"""Versioned, local Workbench records. These records grant no authority."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    field_validator,
    model_validator,
)

REPO_ID: Literal[1518064886] = 1518064886
REPO = "abhinavtie2008/airsign-workbench"
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
FeatureStatus = Literal[
    "implemented", "experimental", "proposed", "deprecated", "unknown"
]


def now() -> datetime:
    return datetime.now(UTC)


def utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("timezone required")
    return value.astimezone(UTC)


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    schema_version: Literal[1] = 1
    repository_id: Literal[1518064886] = REPO_ID
    id: UUID = Field(default_factory=uuid4)
    created_at: datetime = Field(default_factory=now)

    @field_validator("created_at")
    @classmethod
    def normalized(cls, value: datetime) -> datetime:
        return utc(value)


class Repository(Record):
    name: Literal["abhinavtie2008/airsign-workbench"] = (
        "abhinavtie2008/airsign-workbench"
    )


class Source(Record):
    kind: Literal["issues", "pull", "discussions", "actions/runs"]
    github_id: PositiveInt
    number: PositiveInt
    revision: PositiveInt
    state: Literal["open", "closed", "merged", "pending", "complete", "unknown"]

    @property
    def url(self) -> str:
        return f"https://github.com/{REPO}/{self.kind}/{self.number}"


class Contributor(Record):
    github_id: PositiveInt


class Task(Record):
    source_id: UUID
    assignee_id: UUID | None = None
    feature_status: FeatureStatus = "unknown"


class TaskBrief(Record):
    task_id: UUID
    scope_digest: Digest


class AgentIdentity(Record):
    adapter: Literal["local", "mcp", "external"]


RunState = Literal[
    "registered",
    "invited",
    "accepted",
    "running",
    "awaiting_input",
    "completed",
    "blocked",
    "failed",
    "cancelled",
    "timed_out",
]
RUN_NEXT: dict[str, set[str]] = {
    "registered": {"invited"},
    "invited": {"accepted"},
    "accepted": {"running"},
    "running": {"awaiting_input", "completed"},
    "awaiting_input": {"running", "completed"},
}


class AgentRun(Record):
    agent_id: UUID
    task_id: UUID
    state: RunState = "registered"
    adapter_state: str | None = Field(
        default=None, max_length=64, exclude=True, repr=False
    )

    def advance(self, state: RunState) -> Self:
        if self.state not in RUN_NEXT or state not in RUN_NEXT[self.state] | {
            "blocked",
            "cancelled",
            "timed_out",
            "failed",
        }:
            raise ValueError("invalid run transition")
        return self.model_copy(update={"state": state})


class Handoff(Record):
    run_id: UUID
    recipient_id: UUID
    brief_id: UUID


class ArtifactReference(Record):
    source_id: UUID
    digest: Digest


class Evidence(Record):
    artifact_id: UUID
    observer_id: UUID
    classification: Literal["reported", "observed", "verified", "inferred"]
    method: Literal["report", "api", "digest_match", "heuristic"]

    @model_validator(mode="after")
    def check_method(self) -> Self:
        if {
            "report": "reported",
            "api": "observed",
            "digest_match": "verified",
            "heuristic": "inferred",
        }[self.method] != self.classification:
            raise ValueError("incompatible evidence method")
        return self


class Finding(Record):
    evidence_id: UUID
    severity: Literal["info", "warning", "error"]


class ExternalFinding(Finding):
    provider: Literal["codeql", "scorecard", "osv"]
    external_id: PositiveInt


class WorkflowResult(Record):
    source_id: UUID
    conclusion: Literal["success", "failure", "cancelled", "skipped", "unknown"]


class AuditEvent(Record):
    subject_id: UUID
    event: Literal["observed", "proposed", "reviewed", "invalidated"]


class Approval(Record):
    proposal_id: UUID
    payload_hash: Digest
    reviewer_github_id: PositiveInt
    source_event_id: PositiveInt
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def expire_utc(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def check_expiry(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("invalid approval lifetime")
        return self


ActionState = Literal[
    "draft",
    "selected",
    "awaiting_review",
    "approved",
    "revalidated",
    "submitted",
    "verified",
    "outcome_unknown",
    "rejected",
    "expired",
    "stale",
    "cancelled",
]
ACTION_NEXT: dict[str, set[str]] = {
    "draft": {"selected"},
    "selected": {"awaiting_review"},
    "awaiting_review": {"approved", "rejected"},
    "approved": {"revalidated"},
    "revalidated": {"submitted"},
    "submitted": {"verified", "outcome_unknown"},
    "outcome_unknown": {"verified"},
}


class ActionProposal(Record):
    target: Source
    operation: Literal["comment", "label"]
    body_digest: Digest
    state: ActionState = "draft"
    approval: Approval | None = None

    @property
    def payload_hash(self) -> str:
        target = self.target.model_dump(mode="json", exclude={"created_at", "id"})
        data = {
            "version": self.schema_version,
            "target": target,
            "operation": self.operation,
            "body_digest": self.body_digest,
        }
        return hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @model_validator(mode="after")
    def bound(self) -> Self:
        if (
            self.state
            in {"approved", "revalidated", "submitted", "verified", "outcome_unknown"}
            and not self.approval
        ):
            raise ValueError("missing approval")
        if self.approval and (
            self.approval.proposal_id != self.id
            or self.approval.payload_hash != self.payload_hash
            or self.approval.created_at < self.created_at
        ):
            raise ValueError("approval mismatch")
        return self

    def advance(
        self,
        state: ActionState,
        *,
        approval: Approval | None = None,
        current: Source | None = None,
    ) -> Self:
        allowed = ACTION_NEXT.get(self.state, set())
        if self.state in {
            "draft",
            "selected",
            "awaiting_review",
            "approved",
            "revalidated",
        }:
            allowed = allowed | {"cancelled", "stale", "expired"}
        if state not in allowed or (approval is not None) != (state == "approved"):
            raise ValueError("invalid proposal transition")
        binding = approval or self.approval
        if state in {"approved", "revalidated", "submitted"}:
            if not binding or not binding.created_at <= now() < binding.expires_at:
                raise ValueError("inactive approval")
            if state != "approved" and (
                current is None
                or current.model_dump(exclude={"id", "created_at"})
                != self.target.model_dump(exclude={"id", "created_at"})
            ):
                raise ValueError("refresh target before submission")
        return type(self).model_validate(
            {**self.model_dump(), "state": state, "approval": binding}
        )
