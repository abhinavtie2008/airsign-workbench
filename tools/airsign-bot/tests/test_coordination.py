import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from airsign_bot.coordination import Brief, Coordinator, Profile, accept, path_key
from airsign_bot.domain import REPO, now
from airsign_bot.storage import open_cache


def agent(c: Coordinator) -> str:
    return c.register(
        Profile(
            provider="local",
            version="1.2",
            adapter="mcp-stdio",
            capabilities=("implementer", "reviewer", "tester"),
            consent=True,
        )
    )


def brief(a: str, **params: object) -> Brief:
    fields = {
        "schema_version": 1,
        "repository": REPO,
        "agent": a,
        "issue": 4,
        "role": "implementer",
        "paths": ["tests/a.py"],
        "operations": [
            "submit_plan",
            "report_progress",
            "submit_handoff",
            "request_review",
            "attach_evidence_reference",
            "request_action",
        ],
        "checks": ["pytest"],
        "acceptance": [1],
        "expires_at": (now() + timedelta(hours=1)).isoformat(),
    }
    return Brief.model_validate_json(json.dumps({**fields, **params}))


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


@pytest.mark.parametrize(
    "path",
    [
        "../a",
        "/absolute/foo",
        "a\\b",
        ".github/workflows/ci.yml",
        ".github/CODEOWNERS",
        "SECURITY.md",
        "a/./b",
        "x%2f",
        "a..",
        "docs/security.md",
        "a/.env",
        "a.key",
    ],
)
def test_paths(path: str) -> None:
    with pytest.raises(ValueError):
        path_key(path)


def test_leases() -> None:
    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a, b = agent(c), agent(c)
        one = c.assign(brief(a), {})
        two = c.assign(brief(b, issue=5, paths=["tests/b.py"]), {})
        assert one["worktree"] != two["worktree"]
        with pytest.raises(ValueError):
            c.assign(brief(b, paths=["tests/c.py"]), {})
        with pytest.raises(sqlite3.IntegrityError):
            c.assign(brief(b, issue=6, paths=["tests/A.py"]), {})
        review = c.assign(brief(b, role="reviewer", operations=["submit_handoff"]), {})
        c.control(review["run"], "cancel")
        ticket = c.control(one["run"], "connect")["ticket"]
    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        assert accept(cache._db, ticket).run == one["run"]
        with pytest.raises(ValueError):
            accept(cache._db, ticket)
        c.control(one["run"], "disconnect")
        c.manage(a, "disable")
        c.assign(brief(b, issue=6), {})
        assert ticket not in str(c.manage(a, "export"))
        c.manage(a, "revoke")
        c.manage(a, "delete")
        with pytest.raises(ValueError):
            c.manage(a, "export")


def test_consent() -> None:
    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(brief(a), {})["run"]
        other = Coordinator(cache._db, 2)
        with pytest.raises(ValueError):
            other.manage(a, "delete")
        with pytest.raises(ValueError):
            other.control(run, "connect")
        with pytest.raises(ValueError):
            brief(a, role="tester")
        with pytest.raises(ValueError):
            c.assign(brief(a, expires_at=now().isoformat()), {})
        with cache._db:
            cache._db.execute("UPDATE assignments SET expires=1")
            c.expire()
        assert c.manage(a, "export")["runs"][0]["status"] == "timed_out"
        assert not cache._db.execute("SELECT * FROM reservations").fetchall()
