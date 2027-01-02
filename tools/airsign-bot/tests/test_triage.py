import pytest

from airsign_bot.community import link
from airsign_bot.github import Page, Row
from airsign_bot.triage import claims, starter_tasks, suggest, triage

USER = {"login": "alice", "type": "User"}
ISSUE: Row = {
    "number": 1,
    "title": "Improve documentation search",
    "body": "Depends on #2",
    "state": "open",
    "created_at": "2026-01-01",
    "assignees": [USER],
    "labels": [],
}
COMMENT: Row = {
    "id": 12,
    "body": "Claiming this, scope docs/",
    "user": USER,
    "created_at": "2026-01-02",
}
ASSIGN: Row = {
    "event": "assigned",
    "created_at": "2026-01-03",
    "id": 5,
    "assignee": USER,
}
PR: Row = {
    "number": 3,
    "created_at": "2026-01-04",
    "user": USER,
    "body": "Closes #1 " + link("issues", 1) + "#issuecomment-12",
}


def test_claims() -> None:
    assert not claims(ISSUE, Page((COMMENT,)), Page((ASSIGN,)), PR)["flags"]
    bob = {**COMMENT, "user": {"login": "bob", "type": "User"}}
    assert (
        "coordinate overlapping claims"
        in claims(ISSUE, Page((COMMENT, bob)), Page((ASSIGN,)))["flags"]
    )
    release = {**bob, "body": "handing off", "created_at": "2026-01-03"}
    assert not claims(ISSUE, Page((bob, release, COMMENT)), Page((ASSIGN,)))["flags"]
    assert claims(ISSUE, Page((), False), Page(()), PR)["flags"]
    flags = claims(
        ISSUE,
        Page(({**COMMENT, "body": "claiming"},)),
        Page(({**ASSIGN, "created_at": "2026-01-01"},)),
        {**PR, "created_at": "2025-01-01", "body": "Refs #1"},
    )["flags"]
    assert {
        "missing claim permalink",
        "claim order unconfirmed",
        "scope or files unclear",
    } <= set(flags)
    assert (
        "assignment requested"
        in claims({**ISSUE, "assignees": []}, Page((COMMENT,)), Page(()))["flags"]
    )


def test_triage() -> None:
    other = {**ISSUE, "number": 2}
    result = triage(ISSUE, [ISSUE, other], [], [PR])
    assert result["dependencies"] == result["overlap"] == [link("issues", 2)]
    assert result["pulls"] == [link("pull", 3)]
    assert result["missing"]
    assert suggest(ISSUE).component == "documentation"
    starter = {**ISSUE, "assignees": [], "labels": [{"name": "good first issue"}]}
    assert starter_tasks([starter], "documentation") == [link("issues", 1)]

    class Fake:
        def suggest(self, number: int, terms: tuple[str, ...]) -> Row:
            return {
                "issue": number,
                "label": "bug",
                "component": "unknown",
                "publish": True,
            }

    with pytest.raises(ValueError):
        suggest(ISSUE, Fake())
