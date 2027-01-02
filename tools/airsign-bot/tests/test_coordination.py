import json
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
        with pytest.raises(ValueError, match="reserved path"):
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
        assert exported["runs"][0]["status"] == "evidence_unverified"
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
        "issues": Page(()),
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


@pytest.mark.parametrize(
    "path",
    ["x/secrets/token.txt", "a/Credentials/db", "docs/planning/n.md", "x/secrets"],
)
def test_nested_private_paths(path: str) -> None:
    with pytest.raises(ValueError):
        path_key(path)


@pytest.mark.parametrize(
    ("held", "wanted"), [("tests", "Tests/a.py"), ("tests/unit/a.py", "tests")]
)
def test_directory_reservations(held: str, wanted: str) -> None:
    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        c.assign(brief(agent(c), paths=[held]), {})
        with pytest.raises(ValueError):
            c.assign(brief(agent(c), issue=5, paths=[wanted]), {})
        c.assign(brief(agent(c), issue=6, paths=["tests-extra/a.py"]), {})


def open_issue(body: str, pr_file: str = "other.py") -> object:
    from unittest.mock import MagicMock

    from airsign_bot.github import Page

    reader = MagicMock()
    reader.repo = {"private": False}
    reader.one.return_value = {
        "number": 4,
        "state": "open",
        "assignees": [{"login": "alice", "id": 1}],
        "labels": [],
        "body": body,
    }
    comment = {
        "created_at": "2026-12-01",
        "user": {"type": "User", "login": "alice"},
        "body": "claiming scope docs/",
        "id": 12,
    }
    assigned = {
        "event": "assigned",
        "created_at": "2026-12-02",
        "id": 4,
        "assignee": {"login": "alice"},
    }
    pages = {
        "issues": Page(()),
        "comments": Page((comment,)),
        "events": Page((assigned,)),
        "pulls": Page(({"number": 9, "state": "open", "body": ""},)),
        "files": Page(({"filename": pr_file},)),
    }
    reader.rest.side_effect = lambda kind, **kw: pages[kind]
    reader.discussions.return_value = Page(
        (
            {
                "number": 1,
                "url": f"https://github.com/{REPO}/discussions/1",
                "answer": None,
                "updatedAt": "2026-12-01",
            },
        )
    )
    return reader


def test_open_pr_inside_reserved_directory() -> None:
    from airsign_bot.connector import snapshot

    reader = open_issue("- [ ] document the accepted behaviour", "tests/a.py")
    a = "00000000-0000-4000-8000-000000000000"
    with pytest.raises(ValueError, match="PR conflict"):
        snapshot(reader, 1, brief(a, paths=["tests"]))  # type: ignore[arg-type]


def test_discussion_number_is_exact() -> None:
    from airsign_bot.connector import snapshot

    criterion = "- [ ] document the accepted behaviour\n"
    link = f"https://github.com/{REPO}/discussions/"
    a = "00000000-0000-4000-8000-000000000000"
    scoped = brief(a, discussion=1)
    with pytest.raises(ValueError, match="unlinked discussion"):
        snapshot(open_issue(f"{criterion}See {link}12"), 1, scoped)  # type: ignore[arg-type]
    for suffix in ("", ".", "#discussioncomment-7"):
        reader = open_issue(f"{criterion}See {link}1{suffix}")
        assert snapshot(reader, 1, scoped)["discussion"]["number"] == 1  # type: ignore[arg-type]


def test_report_history() -> None:
    from airsign_bot.agent_tools import invoke

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(brief(a), {})["run"]
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        states = ("blocked", "working", "working", "blocked")
        for state in states:
            invoke(
                cache._db,
                conn,
                "airsign_report_progress",
                {"state": state, "percent": 40},
            )
        stored = c.manage(a, "export")["runs"][0]["reports"]
        # An immediate repeat is a retry. A later return to a state is history.
        assert [r[1]["state"] for r in stored] == ["blocked", "working", "blocked"]


@pytest.mark.parametrize(
    "change",
    [
        {"tests": [{"check": "pytest", "result": "failed"}]},
        {"limitations": ["none_reported", "unresolved_risk"]},
        {
            "tests": [{"check": "pytest", "result": "unavailable"}],
            "limitations": ["none_reported"],
        },
    ],
)
def test_contradictory_handoff(change: dict[str, object]) -> None:
    from airsign_bot.agent_tools import invoke

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        run = c.assign(brief(agent(c)), {})["run"]
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        handoff = {**payloads()["airsign_submit_handoff"], **change}
        with pytest.raises(ValueError):
            invoke(cache._db, conn, "airsign_submit_handoff", handoff)


def test_unavailable_check_with_its_limitation() -> None:
    from airsign_bot.agent_tools import invoke

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        run = c.assign(brief(agent(c)), {})["run"]
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        handoff = {
            **payloads()["airsign_submit_handoff"],
            "tests": [{"check": "pytest", "result": "unavailable"}],
            "limitations": ["incomplete_checks"],
        }
        result = invoke(cache._db, conn, "airsign_submit_handoff", handoff)
        assert result["status"] == "evidence_unverified"


def test_dashboard_omits_tickets(tmp_path: Path) -> None:
    from airsign_bot.dashboard import render

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(brief(a), {})["run"]
        ticket = c.control(run, "connect")["ticket"]
        html = render(tmp_path / "airsign-bot", False)
        assert ticket not in html and a not in html and run not in html
        assert "implementer" in html and "invited" in html
        with cache._db:
            cache._db.execute("UPDATE assignments SET expires=1")
        assert "timed out" in render(tmp_path / "airsign-bot", False)
        assert cache._db.execute("SELECT status FROM assignments").fetchone() == (
            "invited",
        )


def test_dashboard_counts_real_requests_without_payloads(tmp_path: Path) -> None:
    from airsign_bot.agent_tools import invoke
    from airsign_bot.dashboard import render

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        run = c.assign(brief(agent(c)), {})["run"]
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        for op in (
            "airsign_request_review",
            "airsign_request_action",
            "airsign_submit_handoff",
        ):
            invoke(cache._db, conn, op, payloads()[op])
        html = render(tmp_path / "airsign-bot", False)
        assert "review 1" in html and "action drafts 1" in html
        assert "0 local records awaiting review" in html
        assert "create_issue" not in html and run not in html


def test_failed_handoff_on_new_commit() -> None:
    from airsign_bot.agent_tools import invoke

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(brief(a, pull=12), {"pull": {"head": "b" * 40}})["run"]
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        name = "airsign_submit_handoff"
        data = payloads()[name]
        data.update(
            assessment="concern",
            tests=[{"check": "pytest", "result": "failed"}],
        )
        assert invoke(cache._db, conn, name, data)["status"] == "validation_failed"
        assert c.status(run)["tasks"][0]["status"] == "validation_failed"
        c.assign(brief(a), {})


def test_remote_evidence() -> None:
    from unittest.mock import MagicMock, patch

    from airsign_bot.agent_tools import Handoff
    from airsign_bot.connector import verify_handoff
    from airsign_bot.domain import REPO_ID
    from airsign_bot.github import Page

    sha = "a" * 40
    with open_cache() as cache:
        b = brief(agent(Coordinator(cache._db, 1)), pull=12)
    api = MagicMock()
    h = Handoff.model_validate_json(json.dumps(payloads()["airsign_submit_handoff"]))
    run = {
        "head_sha": sha,
        "id": 1,
        "status": "completed",
        "conclusion": "success",
        "path": ".github/workflows/ci.yml",
        "event": "pull_request",
        "repository": {"id": REPO_ID},
    }
    pr = {"state": "open", "head": {"sha": sha}, "changed_files": 1, "draft": False}
    api.one.side_effect = lambda kind, **kw: run if kind == "run" else pr
    pages = {
        "files": Page(({"filename": "tests/a.py"},)),
        "checks": Page(({**run, "name": "ci-ok", "app": {"slug": "github-actions"}},)),
    }
    api.rest.side_effect = lambda kind, **kw: pages[kind]
    with patch("airsign_bot.connector.snapshot", return_value={"pull": {"head": sha}}):
        assert verify_handoff(api, 1, b, h)["status"] == "ready_for_review"
        run["path"] = ".github/workflows/docs.yml"
        assert verify_handoff(api, 1, b, h)["status"] == "evidence_unverified"
        run["path"] = ".github/workflows/ci.yml"
        run["conclusion"] = "failure"
        assert verify_handoff(api, 1, b, h)["status"] == "validation_failed"
        run["conclusion"] = "success"
        pages["checks"] = Page(())
        assert verify_handoff(api, 1, b, h)["status"] == "evidence_unverified"
        pages["files"] = Page(({"filename": "other"},))
        assert verify_handoff(api, 1, b, h)["status"] == "validation_failed"


def test_local_emergency_and_revalidation() -> None:
    from unittest.mock import patch

    from airsign_bot.agent_tools import invoke
    from airsign_bot.connector import local

    with open_cache() as cache:
        c = Coordinator(cache._db, 1)
        a = agent(c)
        run = c.assign(brief(a), {})["run"]
        other = c.assign(brief(agent(c), issue=8, paths=["tests/b.py"]), {})["run"]
        pending = c.control(other, "connect")["ticket"]
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        with cache._db:
            cache._db.execute("UPDATE assignments SET deadline=1 WHERE run=?", (run,))
        with pytest.raises(ValueError):
            invoke(cache._db, conn, "airsign_get_task_brief", {})
        assert c.status(run)["tasks"][0]["status"] == "awaiting_input"
        conn = accept(cache._db, c.control(run, "connect")["ticket"])
        with (
            patch("airsign_bot.connector.identity", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
        ):
            assert local(["agent", "emergency-stop"], {}) != 0
            assert local(["agent", "emergency-stop", "--confirm"], {}) == 0
        with pytest.raises(ValueError):
            invoke(cache._db, conn, "airsign_get_task_brief", {})
        with pytest.raises(ValueError):
            accept(cache._db, pending)
        assert not cache._db.execute("SELECT 1 FROM reservations").fetchall()
        assert c.manage(a, "export")["consent"] == "revoked"


def test_shared_claims() -> None:
    from unittest.mock import MagicMock

    from airsign_bot.connector import shared_claims
    from airsign_bot.github import Page

    with open_cache() as cache:
        b = brief(agent(Coordinator(cache._db, 1)))
    reader = MagicMock()
    issue = {
        "number": 13,
        "state": "open",
        "assignees": [{"id": 2}],
        "body": "AirSign paths: docs/a.md, tests/A.py",
    }
    reader.rest.return_value = Page(
        (
            issue,
            {**issue, "number": 14, "state": "closed"},
            {**issue, "number": 15, "assignees": []},
        )
    )
    assert shared_claims(reader, b) == [13]


def test_shared_directory_and_active_claims() -> None:
    from unittest.mock import MagicMock

    from airsign_bot.connector import shared_claims
    from airsign_bot.github import Page

    with open_cache() as cache:
        b = brief(agent(Coordinator(cache._db, 1)))
    api = MagicMock()
    issue = {"number": 9, "state": "open", "assignees": [{"id": 2}], "comments": 0}
    for path in ["tests", "`tests/a.py`", "`Tests/`"]:
        api.rest.return_value = Page(({**issue, "body": "AirSign paths: " + path},))
        assert shared_claims(api, b) == [9]
    comment = {
        "id": 1,
        "created_at": "2026-01-01",
        "user": {"type": "User", "id": 2},
        "body": "Claiming this\nAirSign paths: tests",
    }
    for comments, expected in [
        ((comment,), [9]),
        ((comment, {**comment, "id": 2, "body": "I'm stepping down"}), []),
        (({**comment, "user": {"type": "User", "id": 3}},), []),
    ]:
        api.rest.side_effect = [
            Page(
                (
                    {
                        **issue,
                        "comments": len(comments),
                        "body": "AirSign paths: tests-other",
                    },
                )
            ),
            Page(comments),
        ]
        assert shared_claims(api, b) == expected
