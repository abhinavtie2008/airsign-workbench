"""Local health check. Only validated constants and presence flags reach output."""

import json
import os
import sqlite3
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from .github import GitHub, Reader, ReadFailure
from .index import Index, head
from .maintainer import Desk, validate
from .policy import LEVELS, VERSION, action_verdicts
from .storage import open_cache
from .telemetry import Outcome

USAGE = """Usage: airsign-bot doctor [--json]
       airsign-bot dashboard [--github | --watch | delete --confirm]
       airsign-bot traces (export|delete --confirm)
       airsign-bot policy explain
       airsign-bot agent emergency-stop --confirm
       airsign-bot agent (doctor|register|assign)
       airsign-bot agent (status|conflicts|verify|connect|disconnect|cancel) RUN_ID
       airsign-bot agent (export|delete|disable|revoke) AGENT_ID
       airsign-bot mcp serve --transport stdio
       airsign-bot repo (sync|status) [--gh]
       airsign-bot repo search PHRASE [PATH_PREFIX]
       airsign-bot repo links NODE
       airsign-bot inbox [--changes] [--gh]
       airsign-bot issue (triage|similar) --number N [--gh]
       airsign-bot issue starter INTEREST [--gh]
       airsign-bot pr review --number N [--gh]
       airsign-bot discussion community-report
       airsign-bot discussion (inspect|summarize|explain|similar|draft-answer|draft-issue|help) --number N"""
TARGET = "AIRSIGN_BOT_REPOSITORY"
IDENTITY = "AIRSIGN_BOT_REPOSITORY_ID"
LOG = "AIRSIGN_BOT_LOG"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    repository: Literal["abhinavtie2008/airsign-workbench"] = (
        "abhinavtie2008/airsign-workbench"
    )
    repository_id: Literal["1518064886"] = "1518064886"
    log: Literal["off", "json"] = "off"

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Settings":
        keys = {"repository": TARGET, "repository_id": IDENTITY, "log": LOG}
        return cls.model_validate({k: env[v] for k, v in keys.items() if v in env})


def run(args: Sequence[str], env: Mapping[str, str]) -> int:
    mode = env.get("AIRSIGN_BOT_TRACE", "off")
    if mode not in ("off", "local", "counts"):
        print(
            "Invalid AIRSIGN_BOT_TRACE. Choose off, local or counts.", file=sys.stderr
        )
        return 1
    outcome = Outcome()
    if (
        mode not in ("local", "counts")
        or not args
        or args[0]
        not in {"doctor", "repo", "inbox", "issue", "pr", "discussion", "agent"}
    ):
        return dispatch(args, env, outcome)
    start = time.monotonic()
    code = dispatch(args, env, outcome)
    with suppress(Exception):
        Settings.load(env)
        from .telemetry import completed

        completed(
            mode,
            code,
            start,
            bool(env.get("CI") or env.get("GITHUB_ACTIONS")),
            args,
            outcome,
        )
    return code


def dispatch(args: Sequence[str], env: Mapping[str, str], outcome: Outcome) -> int:
    if list(args) in (["-h"], ["--help"], ["doctor", "--help"]):
        print(USAGE)
        return 0
    if list(args) == ["policy", "explain"]:
        print(
            json.dumps(
                {
                    "policy": VERSION,
                    "levels": LEVELS,
                    "verdicts": action_verdicts(),
                    "assumptions": "maintainer with read access and complete Workbench evidence",
                    "default": "deny",
                    "live_writes": False,
                },
                sort_keys=True,
            )
        )
        return 0
    repo_command = tuple(args[:1]) == ("repo",)
    connector = bool(args and args[0] in {"agent", "mcp"})
    management = bool(args and args[0] in {"inbox", "issue", "pr", "discussion"})
    if (
        tuple(args[:1]) not in {("traces",), ("dashboard",)}
        and not connector
        and not management
        and not repo_command
        and list(args) not in (["doctor"], ["doctor", "--json"])
    ):
        print(USAGE, file=sys.stderr)
        return 2

    try:
        settings = Settings.load(env)
    except ValidationError:
        # Never serialize exception details, arguments or raw environment values.
        print("Invalid configuration. Check the target and log mode.", file=sys.stderr)
        return 1

    if args and args[0] == "dashboard":
        from .dashboard import dashboard

        return dashboard(list(args[1:]), env)
    if args and args[0] == "traces":
        from .telemetry import manage

        return manage(list(args[1:]), env)
    if connector:
        from .connector import local

        return local(list(args), env, outcome)
    if management:
        if env.get("GITHUB_ACTIONS") or env.get("CI"):
            print("Local use only.", file=sys.stderr)
            return 2
        return local_report(list(args), outcome)
    if repo_command:
        return repository(list(args[1:]), outcome)

    report = {
        "status": "ok",
        "mode": "offline",
        "repository": settings.repository,
        "repository_id": settings.repository_id,
        "repository_configured": TARGET in env,
        "repository_id_configured": IDENTITY in env,
        "log_configured": LOG in env,
        "log_mode": settings.log,
    }
    if "--json" in args:
        print(json.dumps(report, sort_keys=True))
    else:
        for key, value in report.items():
            print(f"{key}: {value}")
    if settings.log == "json":
        # Closed event schema. No arbitrary fields or free text.
        print(json.dumps({"event": "doctor", "status": "ok"}), file=sys.stderr)
    return 0


def main() -> int:
    return run(sys.argv[1:], os.environ)


def repository(args: list[str], outcome: Outcome) -> int:
    try:
        with open_cache() as cache:
            index = Index(cache._db)
            if args in (["sync"], ["status"], ["sync", "--gh"], ["status", "--gh"]):
                reader = Reader(GitHub.local() if "--gh" in args else GitHub())
                result = (
                    index.sync(reader, include_bot="--gh" in args)
                    if args[0] == "sync"
                    else index.status(head(reader))
                )
            elif len(args) in (2, 3) and args[0] == "search":
                result = index.search(args[1], args[2] if len(args) == 3 else "")
            elif len(args) == 2 and args[0] == "links":
                result = {**index.status(), "edges": index.neighbors(args[1])}
            else:
                print(USAGE, file=sys.stderr)
                return 2
        print(json.dumps(result, sort_keys=True))
        return 0
    except ReadFailure as exc:
        outcome.denied = exc.status == "access"
        print(json.dumps({"status": exc.status, "reset": exc.reset}), file=sys.stderr)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error):
        print("Repository data or local cache unavailable.", file=sys.stderr)
    return 1


def local_report(args: list[str], outcome: Outcome) -> int:
    opt_in = args[-1] == "--gh"
    if opt_in:
        args = args[:-1]
    try:
        validate(args)
    except ValueError:
        print(USAGE, file=sys.stderr)
        return 2
    authenticated = opt_in or args[0] == "discussion"
    try:
        client = Reader(GitHub.local() if authenticated else GitHub())
        with open_cache() as cache:
            report = Desk(client, cache._db, authenticated).execute(args)
        print(json.dumps(report, sort_keys=True))
        return 0
    except ReadFailure as exc:
        outcome.denied = exc.status == "access"
        print(json.dumps({"status": exc.status, "reset": exc.reset}), file=sys.stderr)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error):
        print("Incomplete repository evidence or unavailable cache.", file=sys.stderr)
    return 1
