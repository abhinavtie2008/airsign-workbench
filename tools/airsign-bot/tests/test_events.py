from dataclasses import replace
from typing import Any

import pytest

from airsign_bot.domain import REPO, REPO_ID
from airsign_bot.events import ACTIONS, Context, normalize, token_trigger

REPOSITORY = {"full_name": REPO, "id": REPO_ID}
CTX = Context(
    f"{REPO}/.github/workflows/maintainer-read.yml@refs/heads/main",
    "a" * 40,
    "a" * 40,
    5,
    6,
    1,
    {3: "CI"},
    frozenset({"contents", "discussions"}),
)
PAYLOAD: dict[str, Any] = {
    "repository": REPOSITORY,
    "sender": {"type": "User", "id": 5},
    "action": "edited",
    "discussion": {"id": 7, "number": 2, "updated_at": "2026-12-01T00:00:00Z"},
    "comment": {
        "id": 8,
        "updated_at": "2026-12-01T00:00:00Z",
        "body": "synthetic private text",
    },
}


@pytest.mark.parametrize("kind", ["discussion", "discussion_comment"])
def test_discussions(kind: str) -> None:
    for action in ACTIONS[kind]:
        data = {**PAYLOAD, "action": action}
        e = normalize(CTX, kind, data)
        assert e.key == normalize(replace(CTX, attempt=2, run_id=9), kind, data).key
        assert "synthetic" not in repr(e)
        assert e.parent_id == 7


def test_bad_input() -> None:
    for ctx in (
        replace(CTX, actor_id=0),
        replace(CTX, workflow_sha="b" * 40),
        replace(CTX, scopes=frozenset()),
        replace(CTX, workflow_ref="fork"),
    ):
        with pytest.raises(ValueError):
            normalize(ctx, "discussion", PAYLOAD)
    patch: dict[str, Any]
    for patch in (
        {"repository": {"id": 12, "full_name": REPO}},
        {"sender": {"type": "Bot", "id": 5}},
        {"action": "run"},
        {"discussion": {}},
        {"discussion": {"id": 1, "number": 2}},
    ):
        with pytest.raises(ValueError):
            normalize(CTX, "discussion", {**PAYLOAD, **patch})


def test_run() -> None:
    ctx = replace(CTX, scopes=frozenset({"contents", "actions"}))
    run = {
        **PAYLOAD["discussion"],
        "workflow_id": 3,
        "event": "push",
        "run_attempt": 2,
        "head_sha": "b" * 40,
        "status": "completed",
        "name": "CI",
        "repository": REPOSITORY,
    }
    data = {**PAYLOAD, "action": "completed", "workflow_run": run}
    assert normalize(ctx, "workflow_run", data).number == 7
    with pytest.raises(ValueError):
        normalize(replace(ctx, workflows={}), "workflow_run", data)
    assert token_trigger("workflow_dispatch", "") == "dispatch"
    assert token_trigger("repository_dispatch", "") == "dispatch"
    for action in ("opened", "synchronize", "reopened"):
        assert token_trigger("pull_request", action) == "approval_required"
    assert token_trigger("issue_comment", "created") == "suppressed"


def test_issue_and_review_context() -> None:
    issue = {**PAYLOAD["discussion"], "pull_request": {}}
    data = {**PAYLOAD, "issue": issue}
    event = normalize(
        replace(CTX, scopes=frozenset({"contents", "issues"})), "issue_comment", data
    )
    assert event.kind == "pr_issue_comment"
    pr_ctx = replace(CTX, scopes=frozenset({"contents", "pull-requests"}))
    review = {**PAYLOAD, "pull_request": issue, "review": PAYLOAD["comment"]}
    assert normalize(pr_ctx, "pull_request_review", review).object_id == 8
    with pytest.raises(ValueError):
        normalize(
            pr_ctx,
            "pull_request",
            {**review, "pull_request": {**issue, "updated_at": "yesterday"}},
        )
