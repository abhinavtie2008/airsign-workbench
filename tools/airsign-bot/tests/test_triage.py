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


def test_template_and_claim_intent() -> None:
    from airsign_bot.triage import claim_intent, criteria

    assert criteria(
        "## Checklist\n- [x] Update changelog\n### Done when\n- [ ] Runs\n2. Green\n### Out of scope\n- [ ] Other"
    ) == ["Runs", "Green"]
    assert criteria("- [ ] OK") == ["OK"]
    for text in (
        "Please leave a claim comment with your scope before starting.",
        "Please claim this first.",
        "Hi, please do not assign this to me.",
        "I can't take this, don't assign me.",
        "Hello, never assign me to this task.",
        "> /airsign claim docs/",
        "Do you want to work on this?",
    ):
        assert not claim_intent(text)
    assert claim_intent("I'd like to add tests. Please assign this to me.") == "claim"
    assert claim_intent("/airsign claim scope docs/") == "claim"
    assert claim_intent("/airsign unclaim") == "release"


def test_context_orders_duplicates() -> None:
    current = {**ISSUE, "body": "missing search results during offline restore"}
    nearby = [{**ISSUE, "number": 2}, {**current, "number": 3}]
    assert triage(current, nearby, [], [])["possible_duplicates"][0]["source"] == link(
        "issues", 3
    )


def test_claim_phrases_and_nested_acceptance() -> None:
    from airsign_bot.triage import claim_intent, criteria

    for body in [
        "I would like to work on this",
        "I'll work on this",
        "Can I work on this?",
        "Claiming this. I will not work on the docs part",
    ]:
        assert claim_intent(body) == "claim"
    assert claim_intent("I'm stepping down") == "release"
    assert not claim_intent("Hi, do not assign me")
    assert criteria(
        "## Done when\n### Tests\n- pass\n#### Build\n1. check\n## Other\n- ignored"
    ) == ["pass", "check"]
