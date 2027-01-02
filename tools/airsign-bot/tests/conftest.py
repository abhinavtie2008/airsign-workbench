from datetime import UTC, datetime, timedelta

import pytest

from airsign_bot.domain import REPO, REPO_ID
from airsign_bot.events import digest
from airsign_bot.policy import (
    ENVIRONMENT,
    JOBS,
    VERSION,
    Dispatch,
    Operation,
    Proposal,
    Review,
    Snapshot,
)


@pytest.fixture
def reviewed(request: pytest.FixtureRequest) -> tuple[Dispatch, Snapshot, datetime]:
    op: Operation = getattr(request, "param", "discussion_reply")
    job, scopes = JOBS[op]
    at = datetime(2027, 1, 1, tzinfo=UTC)
    p = Proposal(
        repository="abhinavtie2008/airsign-workbench",
        repository_id=REPO_ID,
        issue_number=4,
        comment_id=11,
        node_id="IC_fixture",
        comment_digest="d" * 64,
        edited_at=at - timedelta(minutes=3),
        source_id=90,
        discussion=5,
        source_revision="b" * 64,
        target_id=90 if job == "reply" else REPO_ID,
        target_revision="b" * 64,
        operation=op,
        title="" if job == "reply" else "Synthetic title",
        body="Synthetic body",
    )
    observed = p.review_text
    p = p.model_copy(update={"comment_digest": digest(observed)})
    dispatch = Dispatch(
        expected_reviewer=2,
        proposal=p,
        requester=1,
        run=12,
        attempt=1,
        workflow_sha="c" * 40,
        code_sha="c" * 40,
        policy_digest="e" * 64,
        expires_at=at + timedelta(minutes=5),
    )
    approval = Review(
        event_id=19,
        reviewer=2,
        binding=dispatch.binding,
        approved_at=at - timedelta(minutes=1),
        environment=ENVIRONMENT,
        run=12,
        attempt=1,
        state="approved",
        bypassed=False,
    )
    snapshot = Snapshot(
        observed_comment=observed,
        proposal=p,
        requester=1,
        dispatchers=frozenset({1}),
        owner=2,
        reviewers=frozenset({2}),
        bot_id=3,
        event="workflow_dispatch",
        ref="refs/heads/main",
        workflow=f"{REPO}/.github/workflows/maintainer-{job}.yml@refs/heads/main",
        job=job,
        permissions=scopes,
        protected_main=True,
        main_sha=dispatch.code_sha,
        policy_digest=dispatch.policy_digest,
        policy_version=VERSION,
        environment=ENVIRONMENT,
        owner_required=True,
        protected_main_only=True,
        bypass_disabled=True,
        prevent_self_review=True,
        history_complete=True,
        reviews=(approval,),
        run=12,
        attempt=1,
        queue_verified=True,
        enabled=True,
    )
    return dispatch, snapshot, at
