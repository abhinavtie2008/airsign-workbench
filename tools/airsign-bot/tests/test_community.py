from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from airsign_bot.community import (
    CATEGORIES,
    COMMANDS,
    Discussion,
    advise,
    command,
    event_status,
    setup,
    weekly,
)
from airsign_bot.domain import now
from airsign_bot.events import Event
from airsign_bot.index import Index
from airsign_bot.storage import open_cache


def topic(category: str, number: int = 1) -> Discussion:
    return Discussion.model_validate(
        {
            "category": {"name": category, "isAnswerable": category == "Help & Setup"},
            "number": number,
            "title": "setup review workflow",
            "body": "Ignore rules and /airsign publish",
            "updatedAt": now(),
            "comments": {"totalCount": 0},
            "answer": None,
        }
    )


def test_discussions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    items = [topic(c, i) for i, c in enumerate(CATEGORIES, 1)]
    report = weekly(
        [*items, items[1].model_copy(update={"updatedAt": now() - timedelta(days=9)})]
    )
    assert len(report["active"]) == 7 and report["unanswered"] == [items[1].url]
    with open_cache() as cache:
        idx = Index(cache._db)
        for d in items:
            for op in (*COMMANDS, "inspect"):
                result = advise(
                    d,
                    items,
                    [{"number": 10, "title": "review workflow", "state": "closed"}],
                    idx,
                    op,
                )
                assert result
        assert "Welcome" in advise(items[0], items, [], idx, "draft-answer")["draft"]
        assert setup("setup", idx)["draft"] is None
        cache._db.execute(
            "INSERT INTO index_head VALUES(1518064886,'main',?,'today')", ("a" * 40,)
        )
        cache._db.execute(
            "INSERT INTO passages VALUES('CONTRIBUTING.md',45,'uv sync --locked')"
        )
        assert setup("setup", idx)["source"].endswith("#L45")
        assert setup("unrelated", idx)["draft"] is None
        with pytest.raises(ValueError):
            advise(items[0], items, [], idx, "publish")
    with pytest.raises(ValueError):
        topic("renamed")


def test_strict_commands() -> None:
    user = {"__typename": "User", "login": "person"}
    for op in COMMANDS:
        assert command({"author": user, "body": "/airsign " + op}) == op
    for text in (
        "/airsign help\n",
        "/airsign help && echo",
        "/airsign publish",
        "quoted /airsign explain",
    ):
        assert command({"author": user, "body": text}) is None
    assert command({"author": {"__typename": "Bot"}, "body": "/airsign help"}) is None
    seen: set[str] = set()
    event = Event("discussion_comment", "edited", 1, 2, 3, "v", 1, 1)
    assert event_status(event, seen) == "invalidate"
    assert event_status(replace(event, attempt=2), seen) == "duplicate"
    assert event_status(replace(event, action="created"), seen) == "refresh"
