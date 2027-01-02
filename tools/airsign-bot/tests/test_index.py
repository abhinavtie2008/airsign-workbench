import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from airsign_bot.cli import run
from airsign_bot.domain import REPO, REPO_ID, Source, Task
from airsign_bot.github import Reader, ReadFailure, Response, Row
from airsign_bot.index import Index
from airsign_bot.storage import open_cache

SHA = "a" * 40
BLOB = "b" * 40
TEXT = b"review and approve\nTest phrase here\n"
META = {"id": REPO_ID, "full_name": REPO, "default_branch": "main", "private": False}


class Fake:
    def __init__(self) -> None:
        self.fetched = 0
        self.blob = BLOB
        self.bad = False

    def __call__(self, path: str, query: Row | None) -> Response:
        key = path.split("?")[0]
        if not key:
            return Response(200, META)
        if key == "/branches/main":
            return Response(200, {"commit": {"sha": SHA}})
        if key == "/git/trees/" + SHA:
            return Response(
                200,
                {
                    "tree": [
                        {
                            "path": p,
                            "mode": "100644",
                            "size": len(TEXT),
                            "sha": self.blob,
                        }
                        for p in [
                            "docs/Test.md",
                            "docs/private.md",
                            "docs/.env.md",
                            "tests/secret.py",
                            "tmp/file",
                            "docs/omit.md",
                        ]
                    ]
                },
            )
        if key.startswith("/contents/"):
            assert key == "/contents/docs/Test.md" and SHA in path
            self.fetched += 1
            return Response(
                200,
                {
                    "type": "file",
                    "path": "docs/Test.md",
                    "encoding": "base64",
                    "sha": "wrong" if self.bad else self.blob,
                    "content": base64.b64encode(TEXT).decode(),
                },
            )
        if key == "/actions/runs":
            return Response(200, {"workflow_runs": [{"id": 8, "head_sha": SHA}]})
        assert key in {"/issues", "/pulls"}
        return Response(
            200,
            [
                {
                    "number": 2,
                    "user": {"id": 3},
                    "assignees": [{"id": 4}],
                    "head": {"sha": SHA},
                    "merged_at": "yesterday",
                    "merge_commit_sha": SHA,
                }
            ],
        )


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


def test_index() -> None:
    fake = Fake()
    reader = Reader(fake)
    with open_cache() as cache:
        index = Index(cache._db)
        assert index.status() == {"status": "empty"}
        assert index.sync(reader, ("docs/omit.md",))["updated"] == 1
        assert index.sync(reader, ("docs/omit.md",))["updated"] == 0
        assert fake.fetched == 1
        assert index.status(("main", "c" * 40))["status"] == "stale"
        assert index.status(("other", SHA))["status"] == "stale"
        assert index.search("Test phrase", "tests/")["hits"] == []
        assert index.search("Test phrase", "docs/")["hits"][0]["url"].endswith(
            SHA + "/docs/Test.md#L2"
        )
        assert not index.search('Test" OR "approve')["hits"]
        with pytest.raises(ValueError):
            index.search("")
        s = Source(kind="issues", github_id=1, number=2, revision=1, state="open")
        cache.save(s)
        task = Task(source_id=s.id)
        cache.save(task)
        assert (str(s.id), "issue:2", "source") in index.neighbors("issue:2")
        assert (str(task.id), str(s.id), "references") in index.neighbors(str(s.id))
        assert ("workflow:8", "commit:" + SHA, "head") in index.neighbors(
            "commit:" + SHA
        )
        fake.blob = "c" * 40
        fake.bad = True
        with pytest.raises(ReadFailure):
            index.sync(reader, ("docs/omit.md",))
        assert index.search("Test phrase")["hits"]
        index.sync(reader, ("docs/*",))
        assert not index.search("Test phrase")["hits"]


def test_cli(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("airsign_bot.cli.GitHub", return_value=Fake()):
        assert run(["repo", "status"], {}) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "empty"
    for args in (["repo", "search", "hello"], ["repo", "links", "issue:1"]):
        assert run(args, {}) == 0
    with patch("airsign_bot.cli.GitHub.local", side_effect=ReadFailure("access")):
        assert run(["repo", "sync", "--gh"], {}) == 1
    assert run(["repo", "search", ""], {}) == 1
    assert run(["repo", "write"], {}) == 2


def test_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from urllib.parse import parse_qs, urlsplit

    from airsign_bot.index import allowed

    assert allowed("tools/airsign-bot/src/airsign_bot/connector.py", (), True)
    assert not allowed("tools/airsign-bot/tests/test_private.py", (), True)
    assert not allowed("tools/airsign-bot/.env.example", (), True)
    assert not allowed("tools/airsign-bot/tests/test_index.py", ())
    pages = []
    latest = 501
    fake = Fake()

    def send(path: str, query: Row | None) -> Response:
        if path.startswith("/actions/runs"):
            n = int(parse_qs(urlsplit(path).query)["page"][0])
            pages.append(n)
            return Response(
                200,
                {
                    "total_count": latest,
                    "workflow_runs": [
                        {"id": latest - i, "head_sha": SHA}
                        for i in range((n - 1) * 100, n * 100)
                    ],
                },
                {"link": '<next>; rel="next"'},
            )
        return fake(path, query)

    with open_cache() as cache:
        index = Index(cache._db)
        reader = Reader(send)
        assert (
            index.sync(reader, ("docs/omit.md",))["workflow_history"] == "recent_window"
        )
        assert len(pages) == 5
        latest = 502
        index.sync(reader, ("docs/omit.md",))
        assert len(pages) == 6
        assert index.neighbors("workflow:502") and not index.neighbors("workflow:2")
        assert index.neighbors("workflow:3")
