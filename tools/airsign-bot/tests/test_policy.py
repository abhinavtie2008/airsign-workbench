from datetime import datetime, timedelta

import pytest

from airsign_bot.domain import REPO
from airsign_bot.policy import VERSION, Dispatch, Proposal, Snapshot, classify, evaluate

type Fixture = tuple[Dispatch, Snapshot, datetime]


def test_authority_levels() -> None:
    def check(
        action: str, actor: str = "maintainer", target: str = REPO, known: bool = True
    ) -> str:
        decision = classify(
            action, actor=actor, target=target, readable=known, evidence=known
        )
        assert decision.version == VERSION
        return decision.verdict

    for action in (
        "approve_pr",
        "merge_pr",
        "change_rules",
        "grant_permissions",
        "manage_secrets",
        "publish_release",
        "bypass_check",
        "assign",
        "label",
        "commit",
        "open_pr",
        "create_branch",
        "",
        "Discussion_Reply",
    ):
        assert check(action) == "deny"
    for action in ("read", "analyze", "draft", "discussion_reply", "create_issue"):
        assert (
            check(action, "model")
            == check(action, target="fork")
            == check(action, known=False)
            == "deny"
        )
        if action in {"discussion_reply", "create_issue"}:
            assert check(action) == "review_required"
            assert check(action, "operator") == "deny"
        else:
            assert check(action) == "local_only"


@pytest.mark.parametrize(
    "reviewed", ["discussion_reply", "create_issue"], indirect=True
)
def test_exact_binding(reviewed: Fixture) -> None:
    req, s, at = reviewed
    assert evaluate(req, s, at).verdict == "simulation_only"
    assert "Synthetic" not in str(req.preview()) + repr(req)
    assert req.proposal.marker in req.proposal.wire_body
    assert evaluate(req, s, req.expires_at).reason == "outside_review_window"
    assert evaluate(req, s, at - timedelta(minutes=2)).verdict == "deny"
    assert evaluate(req, s, at.replace(tzinfo=None)).verdict == "deny"
    for key, value in {
        "body": "Synthetic body ",
        "title": "changed",
        "target_id": 25,
        "target_revision": "a" * 64,
        "source_revision": "c" * 64,
        "discussion": 6,
        "node_id": "other",
        "comment_digest": "0" * 64,
        "comment_id": 42,
        "edited_at": at,
    }.items():
        proposal = req.proposal.model_copy(update={key: value})
        edited = req.model_copy(update={"proposal": proposal})
        assert (
            evaluate(edited, s.model_copy(update={"proposal": proposal}), at).verdict
            == "deny"
        )
    for patch in (
        {"repository_id": 1},
        {"repository": "fork"},
        {"body": "<!-- airsign-bot:v1:fake -->"},
        {"operation": "assign"},
        {"body": " "},
        {"extra": "anything"},
    ):
        with pytest.raises(ValueError):
            Proposal.model_validate({**req.proposal.model_dump(), **patch})


def test_refresh_and_revocation(reviewed: Fixture) -> None:
    req, s, at = reviewed
    for field, value in {
        "job": "other",
        "requester": 9,
        "dispatchers": frozenset(),
        "owner": 1,
        "bot_id": 2,
        "reviewers": frozenset(),
        "run": 14,
        "attempt": 2,
        "workflow": "other",
        "event": "issue_comment",
        "ref": "refs/heads/pr",
        "main_sha": "a" * 40,
        "permissions": s.permissions | {"contents:write"},
        "policy_digest": "f" * 64,
        "policy_version": "old",
        "environment": "dev",
        "reviews": s.reviews * 2,
    }.items():
        assert (
            evaluate(req, s.model_copy(update={field: value}), at).verdict == "deny"
        ), field
    for field in (
        "enabled",
        "queue_verified",
        "owner_required",
        "protected_main_only",
        "bypass_disabled",
        "prevent_self_review",
        "protected_main",
        "history_complete",
    ):
        assert (
            evaluate(req, s.model_copy(update={field: False}), at).verdict == "deny"
        ), field
    for field, value in {
        "binding": "f" * 64,
        "reviewer": 1,
        "environment": "dev",
        "attempt": 2,
        "run": 99,
        "bypassed": True,
        "state": "rejected",
    }.items():
        review = s.reviews[0].model_copy(update={field: value})
        assert (
            evaluate(req, s.model_copy(update={"reviews": (review,)}), at).verdict
            == "deny"
        )
    assert evaluate(req, s.model_copy(update={"reviews": ()}), at).verdict == "deny"
    assert evaluate(req.model_copy(update={"attempt": 2}), s, at).verdict == "deny"
    assert (
        evaluate(
            req,
            s.model_copy(
                update={"proposal": req.proposal.model_copy(update={"body": "changed"})}
            ),
            at,
        ).reason
        == "revision_changed"
    )


def test_public_cli(capsys: pytest.CaptureFixture[str]) -> None:
    from airsign_bot.cli import run

    assert run(["policy", "explain"], {}) == 0
    assert '"live_writes": false' in capsys.readouterr().out
    assert run(["policy", "approve"], {}) == 2
