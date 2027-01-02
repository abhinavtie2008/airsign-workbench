from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from airsign_bot.cli import run
from airsign_bot.dashboard import public_panels
from airsign_bot.domain import REPO_ID
from airsign_bot.github import Page, ReadFailure
from airsign_bot.storage import open_cache


@pytest.fixture
def output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return tmp_path / "airsign-bot" / "dashboard.html"


def test_offline(output: Path) -> None:
    with patch("socket.socket", side_effect=AssertionError):
        assert run(["dashboard"], {"CI": "true"}) == 2
        assert run(["dashboard"], {"AIRSIGN_BOT_REPOSITORY": "other/repo"}) == 1
        assert run(["dashboard", "approve"], {}) == 2
        assert not output.exists()
        assert run(["dashboard"], {}) == 0
        html = output.read_text()
        assert "No local cache" in html and "Offline" in html
        assert "default-src 'none'" in html and "<script" not in html
        assert output.stat().st_mode & 0o077 == 0
        with open_cache() as cache, cache._db:
            cache._db.execute(
                "INSERT INTO records VALUES(?,?,?,?)",
                (
                    REPO_ID,
                    "1",
                    "ActionProposal",
                    '{"state":"awaiting_review","body":"hidden-marker"}',
                ),
            )
        assert run(["dashboard"], {}) == 0
        assert (
            "1 local records" in output.read_text()
            and "hidden-marker" not in output.read_text()
        )
        assert (
            run(["dashboard", "delete", "--confirm"], {}) == 0 and not output.exists()
        )


def test_cache_scope(output: Path) -> None:
    with open_cache() as cache, cache._db:
        cache._db.execute("DELETE FROM repositories")
    assert run(["dashboard"], {}) == 1 and not output.exists()


def test_public(output: Path) -> None:
    reader = MagicMock()
    reader.repo = {"id": REPO_ID, "private": False, "default_branch": "main"}
    marker = "<script>synthetic-marker</script>"
    base = {
        "state": "open",
        "title": marker,
        "number": 118,
        "labels": [{"name": "status:blocked"}],
    }
    sha = "a" * 40
    check = {
        "id": 9,
        "name": "ci-ok",
        "head_sha": sha,
        "status": "completed",
        "conclusion": "success",
        "app": {"slug": "github-actions"},
    }
    pages = {
        "issues": Page(
            (base, {**base, "number": 7, "labels": [], "assignees": []}), False
        ),
        "pulls": Page(({**base, "number": 117, "draft": False, "head": {"sha": sha}},)),
        "checks": Page((check,)),
        "runs": Page(
            (
                {
                    **check,
                    "head_branch": "main",
                    "name": "CI",
                    "event": "push",
                    "run_number": 12,
                    "run_attempt": 1,
                    "html_url": marker,
                },
            )
        ),
    }
    reader.rest.side_effect = lambda kind, **kwargs: pages[kind]
    with patch("airsign_bot.dashboard.Reader", return_value=reader):
        assert run(["dashboard", "--github"], {}) == 0
        html = output.read_text()
        assert marker not in html and "Partial GitHub" in html
        for word in [
            "/issues/118",
            "/pull/117",
            "ci-ok success",
            "/actions/runs/9",
            "unassigned",
            "blockers",
        ]:
            assert word in html
        reader.repo["private"] = True
        with pytest.raises(ValueError):
            public_panels(reader)
    with patch("airsign_bot.dashboard.Reader", side_effect=ReadFailure("throttled")):
        assert run(["dashboard", "--github"], {}) == 0
        assert "GitHub data unavailable" in output.read_text()


def test_local_watch(output: Path) -> None:
    def stop(seconds: int) -> None:
        assert seconds == 60 and 'http-equiv="refresh"' in output.read_text()
        raise KeyboardInterrupt

    with (
        patch("airsign_bot.dashboard.time.sleep", side_effect=stop),
        patch("socket.socket", side_effect=AssertionError),
    ):
        assert run(["dashboard", "--watch"], {}) == 0
        assert 'http-equiv="refresh"' not in output.read_text()
        assert run(["dashboard", "--watch", "--github"], {}) == 2


def test_snapshot_rejects_unrecognized_schema(output: Path) -> None:
    with open_cache() as cache:
        cache._db.execute("PRAGMA user_version=999")
    assert run(["dashboard"], {}) == 1
    assert not output.exists()


def test_check_failure_is_local_to_one_pr() -> None:
    reader = MagicMock()
    reader.repo = {"id": REPO_ID, "private": False, "default_branch": "main"}
    prs = tuple(
        {"state": "open", "number": n, "draft": False, "head": {"sha": str(n) * 40}}
        for n in (1, 2)
    )
    workflow = {
        "id": 20,
        "head_sha": "a" * 40,
        "status": "completed",
        "conclusion": "success",
        "head_branch": "main",
        "name": "CI",
        "event": "push",
        "run_number": 3,
        "run_attempt": 1,
    }
    gate = {
        **workflow,
        "head_sha": "2" * 40,
        "conclusion": "failure",
        "app": {"slug": "github-actions"},
        "name": "ci-ok",
    }
    reader.rest.side_effect = [
        Page(()),
        Page(prs),
        Page((workflow,)),
        ReadFailure("throttled"),
        Page((gate,)),
    ]
    panels = public_panels(reader)
    assert "Partial GitHub" in panels["Repository health"][0]
    assert "ci-ok unknown" in panels["Pull requests and CI"][0]
    assert "ci-ok failure" in panels["Pull requests and CI"][1]
    assert "success · aaaaaaa" in panels["Workflow evidence"][0]
    assert "1 failed or interrupted · 1 unresolved" in panels["Release review"][1]
