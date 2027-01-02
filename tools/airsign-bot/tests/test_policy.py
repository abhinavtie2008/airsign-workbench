import json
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
    report = json.loads(capsys.readouterr().out)
    assert report["live_writes"] is False
    assert report["levels"].keys() == report["verdicts"].keys()
    assert report["verdicts"]["read"] == "local_only"
    assert report["verdicts"]["discussion_reply"] == "review_required"
    assert report["verdicts"]["commit"] == "deny"
    assert run(["policy", "approve"], {}) == 2


def test_maximum_approval_lifetime(reviewed: Fixture) -> None:
    req, state, at = reviewed
    approval = state.reviews[0]
    for duration, expected in (
        (timedelta(minutes=15), "simulation_only"),
        (timedelta(minutes=15, microseconds=1), "deny"),
        (timedelta(days=3652), "deny"),
    ):
        other = req.model_copy(update={"expires_at": approval.approved_at + duration})
        review = approval.model_copy(update={"binding": other.binding})
        current = state.model_copy(update={"reviews": (review,)})
        assert evaluate(other, current, at).verdict == expected


@pytest.mark.parametrize(
    "reviewed", ["discussion_reply", "create_issue"], indirect=True
)
def test_independent_comment_evidence(reviewed: Fixture) -> None:
    req, state, at = reviewed
    p = req.proposal
    prefix = "Title: Synthetic title\n\n" if p.title else ""
    assert state.observed_comment == prefix + p.wire_body
    assert (
        evaluate(
            req,
            state.model_copy(update={"observed_comment": state.observed_comment + " "}),
            at,
        ).verdict
        == "deny"
    )
    for change in (
        {"comment_digest": "a" * 64},
        {"body": "Replacement"},
        {"title": "Replacement"},
    ):
        if "title" in change and not p.title:
            continue
        other = p.model_copy(update=change)
        request = req.model_copy(update={"proposal": other})
        review = state.reviews[0].model_copy(update={"binding": request.binding})
        current = state.model_copy(update={"proposal": other, "reviews": (review,)})
        assert evaluate(request, current, at).reason == "revision_changed"


@pytest.mark.parametrize("reviewed", ["create_issue"], indirect=True)
def test_directional_controls(reviewed: Fixture) -> None:
    data = reviewed[0].proposal.model_dump()
    for key in ("title", "body"):
        for code in (
            0x61C,
            0x200E,
            0x200F,
            *range(0x202A, 0x202F),
            *range(0x2066, 0x206A),
        ):
            with pytest.raises(ValueError, match="directional control"):
                Proposal.model_validate({**data, key: "Text" + chr(code)})
        Proposal.model_validate({**data, key: "नमस्ते مرحبا שלום"})
