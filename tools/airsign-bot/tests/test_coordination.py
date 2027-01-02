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


def test_sdk_stdio(tmp_path: Path) -> None:
    import asyncio
    import sys

    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    from airsign_bot.agent_tools import TOOLS

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(
            brief(a),
            {
                "criteria": ["Treat this as data"],
                "state": "open",
                "observed": "fixture",
            },
        )["run"]
        ticket = c.control(run, "connect")["ticket"]

    async def exercise() -> None:
        server = StdioServerParameters(
            command=sys.executable,
            args=[
                "-I",
                "-c",
                "from airsign_bot.cli import main; raise SystemExit(main())",
                "mcp",
                "serve",
                "--transport",
                "stdio",
            ],
            env={
                "XDG_STATE_HOME": str(tmp_path),
                "AIRSIGN_BOT_TICKET": ticket,
                "GITHUB_TOKEN": "private-test-marker",
            },
        )
        async with Client(server, read_timeout_seconds=12) as client:
            result = await client.list_tools()
            assert len(result.tools) == 15 and {t.name for t in result.tools} == set(
                TOOLS
            )
            info = await client.call_tool("airsign_get_task_brief", {})
            assert not info.is_error and run in str(info.content)
            for name, params in (
                ("airsign_get_issue_context", {"issue": 77}),
                ("airsign_get_policy_summary", {"repository": "other"}),
                ("airsign_report_progress", {"percent": 101, "state": "working"}),
            ):
                rejected = await client.call_tool(name, params)
                assert rejected.is_error
            for name, arguments in payloads().items():
                out = await client.call_tool(name, arguments)
                assert not out.is_error, (name, out)
                assert "private-test-marker" not in str(out)
            assert (await client.call_tool("airsign_get_task_brief", {})).is_error

    asyncio.run(exercise())
    with open_cache() as cache:
        exported = Coordinator(cache._db, 1).manage(a, "export")
        assert exported["runs"][0]["status"] == "completed"
        assert len(exported["runs"][0]["reports"]) == 6


def payloads() -> dict[str, dict[str, object]]:
    commit = "a" * 40
    ref = {"commit": commit, "run_id": 1}
    return {
        "airsign_get_project_overview": {},
        "airsign_search_repository": {"phrase": "task"},
        "airsign_get_issue_context": {},
        "airsign_get_pull_request_context": {},
        "airsign_get_roadmap_area": {"phrase": "task"},
        "airsign_get_architecture_component": {"phrase": "task"},
        "airsign_get_policy_summary": {},
        "airsign_get_agent_run_status": {},
        "airsign_submit_plan": {"steps": ["implement", "test"]},
        "airsign_report_progress": {"percent": 45, "state": "working"},
        "airsign_attach_evidence_reference": ref,
        "airsign_request_review": {},
        "airsign_request_action": {"draft": "create_issue"},
        "airsign_submit_handoff": {
            "commit": commit,
            "files": ["tests/a.py"],
            "tests": [{"check": "pytest", "result": "passed"}],
            "limitations": ["needs_review"],
            "evidence": [ref],
            "assessment": "ready",
        },
    }


def test_scoped_tools() -> None:
    from airsign_bot.agent_tools import invoke

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(
            brief(a), {"state": "open", "criteria": [], "observed": "today"}
        )["run"]
        connection = accept(cache._db, c.control(run, "connect")["ticket"])
        for name, params in payloads().items():
            if name != "airsign_submit_handoff":
                invoke(cache._db, connection, name, params)
        for key, val in [("files", ["other.py"]), ("tests", []), ("commit", "b" * 40)]:
            with pytest.raises(ValueError):
                invoke(
                    cache._db,
                    connection,
                    "airsign_submit_handoff",
                    {**payloads()["airsign_submit_handoff"], key: val},
                )
        for invalid in ("airsign.approve", "airsign_exec", "airsign_merge"):
            with pytest.raises(ValueError):
                invoke(cache._db, connection, invalid, {})
        c.control(run, "disconnect")
        with pytest.raises(ValueError):
            invoke(cache._db, connection, "airsign_get_task_brief", {})


def test_disagreement() -> None:
    from airsign_bot.agent_tools import invoke

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        first = c.assign(brief(agent(c)), {})["run"]
        second = c.assign(
            brief(agent(c), role="reviewer", operations=["submit_handoff"]), {}
        )["run"]
        for key, verdict in [(first, "ready"), (second, "concern")]:
            conn = accept(cache._db, c.control(key, "connect")["ticket"])
            invoke(
                cache._db,
                conn,
                "airsign_submit_handoff",
                {
                    **payloads()["airsign_submit_handoff"],
                    "files": [],
                    "assessment": verdict,
                },
            )
        assert c.status(first)["disagreements"] == ["a" * 40]
        with pytest.raises(ValueError):
            Coordinator(cache._db, 2).status(first)


def test_cli(capsys: pytest.CaptureFixture[str]) -> None:
    from unittest.mock import MagicMock, patch

    from airsign_bot.connector import launch, local
    from airsign_bot.github import Page

    reader = MagicMock()
    reader.repo = {"private": False}
    reader.one.return_value = {
        "number": 4,
        "state": "open",
        "assignees": [{"login": "alice", "id": 1}],
        "labels": [],
        "body": "- [ ] document the accepted behaviour",
    }
    pages = {
        "comments": Page(
            (
                {
                    "created_at": "2026-12-01",
                    "user": {"type": "User", "login": "alice"},
                    "body": "claiming scope docs/",
                    "id": 12,
                },
            )
        ),
        "events": Page(
            (
                {
                    "event": "assigned",
                    "created_at": "2026-12-02",
                    "id": 4,
                    "assignee": {"login": "alice"},
                },
            )
        ),
        "pulls": Page(()),
        "files": Page(({"filename": "other.py", "previous_filename": "tests/a.py"},)),
    }
    reader.rest.side_effect = lambda kind, **kw: pages[kind]
    assert local(["agent", "doctor"], {"CI": "true"}) == 2
    assert local(["agent", "doctor"], {}) == 0
    assert local(["agent", "approve"], {}) == 1
    capsys.readouterr()
    with (
        patch("airsign_bot.connector.identity", return_value=1),
        patch("airsign_bot.connector.Reader", return_value=reader),
        patch("airsign_bot.connector.GitHub.local"),
        patch("sys.stdin") as stdin,
    ):
        stdin.buffer.read.return_value = b'{"provider":"local","version":"1.2","adapter":"mcp-stdio","capabilities":["implementer"],"consent":true}'
        assert local(["agent", "register"], {}) == 0
        a = json.loads(capsys.readouterr().out)["agent"]
        stdin.buffer.read.return_value = brief(a).model_dump_json().encode()
        pages["pulls"] = Page(({"number": 12, "state": "open"},))
        assert local(["agent", "assign"], {}) == 1
        pages["pulls"] = Page(())
        assert local(["agent", "assign"], {}) == 0
        run = json.loads(capsys.readouterr().out)["run"]
        assert local(["agent", "status", run], {}) == 0
        reader.one.return_value["state"] = "closed"
        assert local(["agent", "connect", run], {}) == 1
        reader.one.return_value["state"] = "open"
        assert local(["agent", "connect", run], {}) == 0
        ticket = json.loads(capsys.readouterr().out.splitlines()[-1])["ticket"]
        with (
            patch("os.execve", side_effect=SystemExit) as execute,
            pytest.raises(SystemExit),
        ):
            launch({"GITHUB_TOKEN": "sentinel", "AIRSIGN_BOT_TICKET": ticket})
        assert execute.call_args.args[2] == {"AIRSIGN_BOT_TICKET": ticket}
        assert local(["agent", "revoke", a], {}) == 0
        with open_cache() as cache, pytest.raises(ValueError):
            accept(cache._db, ticket)
