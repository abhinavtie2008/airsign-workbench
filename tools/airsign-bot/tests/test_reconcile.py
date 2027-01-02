from dataclasses import replace
from typing import Any

from airsign_bot.domain import REPO, REPO_ID
from airsign_bot.events import Event, fingerprint
from airsign_bot.github import Reader, Response
from airsign_bot.reconcile import Effect, reconcile, refresh

OBJ = {"id": 5, "number": 9, "updated_at": "2027-01-01T00:00:00Z", "state": "open"}
EVENT = Event("issues", "opened", 9, 5, 5, fingerprint(OBJ), 3, 1)
EFFECT = Effect(EVENT, 9, "comment", "hello", 5)
META = {"id": REPO_ID, "full_name": REPO, "default_branch": "main"}


def fresh(*pages: Response) -> Reader:
    responses = iter([Response(200, META), *pages])
    return Reader(lambda p, q: next(responses), limit=2)


def test_refresh() -> None:
    assert refresh(fresh(Response(200, OBJ)), EVENT, {}) == "current"
    assert (
        refresh(fresh(Response(200, {**OBJ, "state": "closed"})), EVENT, {})
        == "invalidate"
    )
    assert refresh(fresh(Response(404, None)), EVENT, {}) == "unknown"
    assert refresh(fresh(), replace(EVENT, action="deleted"), {}) == "invalidate"
    assert (
        refresh(fresh(), replace(EVENT, action="category_changed"), {}) == "invalidate"
    )
    comment = {"id": 6, "body": "test", "updated_at": OBJ["updated_at"]}
    event = replace(
        EVENT, kind="issue_comment", object_id=6, revision=fingerprint(comment)
    )
    assert (
        refresh(fresh(Response(200, OBJ), Response(200, [comment])), event, {})
        == "current"
    )


def test_replay() -> None:
    receipt: dict[str, Any] = {
        "user": {"id": 4, "type": "Bot"},
        "body": "hello\n\n" + EFFECT.link + "\n" + EFFECT.marker,
    }
    more = Response(200, [], {"link": 'rel="next"'})
    for attempt in (1, 2):
        effect = replace(EFFECT, source=replace(EVENT, attempt=attempt))
        assert (
            reconcile(fresh(more, Response(200, [receipt])), effect, 4, attempted=True)
            == "confirmed"
        )
    for row in (
        {**receipt, "user": {"id": 9}},
        {**receipt, "body": "edited" + EFFECT.marker},
    ):
        assert (
            reconcile(fresh(Response(200, [row])), EFFECT, 4, attempted=False)
            == "conflict"
        )
    assert reconcile(fresh(more, more), EFFECT, 4, attempted=False) == "unknown"
    assert reconcile(fresh(Response(200, [])), EFFECT, 4, attempted=True) == "unknown"
    assert reconcile(fresh(Response(200, [])), EFFECT, 4, attempted=False) == "inspect"
    assert reconcile(fresh(Response(429, None)), EFFECT, 4, attempted=True) == "unknown"
    assert reconcile(fresh(), EFFECT, 4, pending=100, attempted=False) == "unknown"


def test_discussion_freshness() -> None:
    item = {
        "databaseId": 5,
        "id": "D",
        "body": "text",
        "updatedAt": OBJ["updated_at"],
        "category": {"name": "Q&A"},
        "number": 9,
        "answer": None,
    }
    repo = {
        "nameWithOwner": REPO,
        "databaseId": REPO_ID,
        "discussions": {"nodes": [item], "pageInfo": {"hasNextPage": False}},
    }
    response = Response(200, {"data": {"repository": repo}})
    event = replace(
        EVENT,
        kind="discussion",
        revision=fingerprint(
            {**OBJ, "body": "text", "category": {"name": "Q&A"}}, "discussion"
        ),
    )
    assert refresh(fresh(response), event, {}) == "current"
    item["category"] = {"name": "General"}
    assert refresh(fresh(response), event, {}) == "invalidate"
