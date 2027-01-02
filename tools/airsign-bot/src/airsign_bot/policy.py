"""Deterministic maintainer policy. No credentials, dispatch or GitHub writes."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from .domain import REPO, REPO_ID, Digest, utc
from .events import digest

VERSION = "workbench-v2"
MAX_REVIEW = timedelta(minutes=15)
# Unicode Bidi_Control, including the directional marks and isolates.
BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
ENVIRONMENT = "airsign-bot-write"
type Operation = Literal["discussion_reply", "create_issue"]
type Revision = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
type Level = Literal["L0", "L1", "L2", "L3", "L4", "forbidden"]
type Verdict = Literal["local_only", "review_required", "deny", "simulation_only"]
LEVELS: dict[str, Level] = {
    "read": "L0",
    "analyze": "L1",
    "draft": "L2",
    "discussion_reply": "L3",
    "create_issue": "L3",
    "create_branch": "L4",
    "commit": "L4",
    "open_pr": "L4",
}
JOBS = {
    "discussion_reply": (
        "reply",
        frozenset(
            {"actions:read", "contents:read", "issues:read", "discussions:write"}
        ),
    ),
    "create_issue": (
        "issue",
        frozenset(
            {"actions:read", "contents:read", "discussions:read", "issues:write"}
        ),
    ),
}


@dataclass(frozen=True)
class Decision:
    level: Level
    verdict: Verdict
    reason: str
    version: str = VERSION


def classify(
    action: str, *, actor: str, target: str, readable: bool, evidence: bool
) -> Decision:
    level = LEVELS.get(action, "forbidden")
    if level in {"forbidden", "L4"}:
        return Decision(level, "deny", "prohibited")
    if (
        target != REPO
        or readable is not True
        or evidence is not True
        or actor not in {"operator", "maintainer"}
    ):
        return Decision(level, "deny", "missing_authority_or_evidence")
    if level == "L3":
        if actor != "maintainer":
            return Decision(level, "deny", "maintainer_required")
        return Decision(level, "review_required", "protected_review_required")
    return Decision(level, "local_only", "read_only")


def action_verdicts() -> dict[str, Verdict]:
    """Baseline only, assuming an authorized maintainer with complete evidence."""
    return {
        action: classify(
            action, actor="maintainer", target=REPO, readable=True, evidence=True
        ).verdict
        for action in LEVELS
    }


class Strict(BaseModel):
    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        revalidate_instances="always",
        hide_input_in_errors=True,
    )


class Proposal(Strict):
    """Snapshot of a manually selected public issue comment and its source."""

    repository: Literal["abhinavtie2008/airsign-workbench"]
    repository_id: Literal[1518064886]
    issue_number: PositiveInt
    comment_id: PositiveInt
    node_id: str = Field(pattern=r"^[A-Za-z0-9_=-]{1,128}$")
    comment_digest: Digest
    edited_at: datetime
    source_id: PositiveInt
    discussion: PositiveInt
    source_revision: Digest
    target_id: PositiveInt
    target_revision: Digest
    operation: Operation
    title: str = Field(repr=False, max_length=256)
    body: str = Field(repr=False, min_length=1, max_length=30000)

    @model_validator(mode="after")
    def validate_action(self) -> Self:
        utc(self.edited_at)
        if not BIDI_CONTROLS.isdisjoint(self.title + self.body):
            raise ValueError("directional control in payload")
        if not self.body.strip() or any(
            s in self.body + self.title for s in ("<!-- airsign-bot:", "\x00", "\r")
        ):
            raise ValueError("invalid payload")
        if self.operation == "discussion_reply":
            if (
                self.title
                or self.target_id != self.source_id
                or self.target_revision != self.source_revision
            ):
                raise ValueError("invalid discussion target")
        elif self.target_id != REPO_ID or not self.title.strip() or "\n" in self.title:
            raise ValueError("invalid issue target")
        return self

    @property
    def effect(self) -> str:
        # Stable across approval, workflow and dispatch retries.
        return digest(
            REPO_ID,
            self.source_id,
            self.source_revision,
            self.discussion,
            self.target_id,
            self.operation,
            self.title,
            self.body,
        )

    @property
    def marker(self) -> str:
        return f"<!-- airsign-bot:v1:{self.effect} -->"

    @property
    def wire_body(self) -> str:
        return f"{self.body}\n\nhttps://github.com/{REPO}/discussions/{self.discussion}\n{self.marker}"

    @property
    def review_text(self) -> str:
        """Exact public comment source, including generated link and marker."""
        prefix = f"Title: {self.title}\n\n" if self.operation == "create_issue" else ""
        return prefix + self.wire_body


class Dispatch(Strict):
    proposal: Proposal
    expected_reviewer: PositiveInt
    requester: PositiveInt
    run: PositiveInt
    attempt: PositiveInt
    workflow_sha: Revision
    code_sha: Revision
    policy_digest: Digest
    expires_at: datetime

    @property
    def binding(self) -> str:
        return digest(
            VERSION,
            ENVIRONMENT,
            JOBS[self.proposal.operation][0],
            self.model_dump(mode="json"),
            self.proposal.wire_body,
        )

    def preview(self) -> dict[str, str]:
        p = self.proposal
        return {
            "proposal": f"https://github.com/{REPO}/issues/{p.issue_number}#issuecomment-{p.comment_id}",
            "binding": self.binding,
            "operation": p.operation,
            "expires": utc(self.expires_at).isoformat(),
        }


class Review(Strict):
    event_id: PositiveInt
    reviewer: PositiveInt
    binding: Digest
    approved_at: datetime
    environment: str
    run: PositiveInt
    attempt: PositiveInt
    state: str
    bypassed: bool


class Snapshot(Strict):
    """Independent authoritative observations, never populated from a draft."""

    proposal: Proposal
    observed_comment: str = Field(repr=False)
    requester: PositiveInt
    dispatchers: frozenset[PositiveInt]
    owner: PositiveInt
    reviewers: frozenset[PositiveInt]
    bot_id: PositiveInt
    event: str
    ref: str
    workflow: str
    job: str
    permissions: frozenset[str]
    protected_main: bool
    main_sha: Revision
    policy_digest: Digest
    policy_version: str
    environment: str
    owner_required: bool
    protected_main_only: bool
    bypass_disabled: bool
    prevent_self_review: bool
    history_complete: bool
    reviews: tuple[Review, ...]
    run: PositiveInt
    attempt: PositiveInt
    queue_verified: bool
    enabled: bool


def evaluate(request: Dispatch, current: Snapshot, at: datetime) -> Decision:
    """A favorable decision applies to a simulation only and cannot be spent."""

    def deny(reason: str) -> Decision:
        return Decision("L3", "deny", reason)

    try:
        req = Dispatch.model_validate(request)
        state = Snapshot.model_validate(current)
        instant = utc(at)
        expiry = utc(req.expires_at)
        if not state.enabled or not state.queue_verified:
            return deny("disabled")
        job, scopes = JOBS[req.proposal.operation]
        if (
            state.event != "workflow_dispatch"
            or state.ref != "refs/heads/main"
            or not state.protected_main
            or state.workflow
            != f"{REPO}/.github/workflows/maintainer-{job}.yml@refs/heads/main"
            or req.workflow_sha != state.main_sha
            or req.code_sha != state.main_sha
            or state.job != job
            or state.permissions != scopes
            or state.run != req.run
            or state.attempt != 1
            or req.attempt != 1
        ):
            return deny("untrusted_dispatch")
        if (
            req.policy_digest != state.policy_digest
            or state.policy_version != VERSION
            or req.proposal != state.proposal
            or state.observed_comment != req.proposal.review_text
            or digest(state.observed_comment) != req.proposal.comment_digest
        ):
            return deny("revision_changed")
        if (
            state.requester != req.requester
            or req.requester not in state.dispatchers
            or req.requester in {state.bot_id, state.owner}
        ):
            return deny("invalid_requester")
        if (
            state.environment != ENVIRONMENT
            or not state.protected_main_only
            or not state.bypass_disabled
            or not state.prevent_self_review
            or not state.owner_required
        ):
            return deny("unsafe_environment")
        if not state.history_complete or len(state.reviews) != 1:
            return deny("ambiguous_review")
        review = state.reviews[0]
        if (
            review.environment != ENVIRONMENT
            or review.bypassed
            or review.state != "approved"
            or review.reviewer != req.expected_reviewer
            or review.reviewer != state.owner
            or review.reviewer not in state.reviewers
            or review.reviewer in {req.requester, state.bot_id}
            or review.run != req.run
            or review.attempt != 1
            or review.binding != req.binding
        ):
            return deny("invalid_review")
        approved = utc(review.approved_at)
        if (
            not req.proposal.edited_at <= approved <= instant < expiry
            or expiry - approved > MAX_REVIEW
        ):
            return deny("outside_review_window")
    except (ValueError, TypeError, AttributeError, OverflowError):
        return deny("invalid_evidence")
    return Decision("L3", "simulation_only", "review_matched")
