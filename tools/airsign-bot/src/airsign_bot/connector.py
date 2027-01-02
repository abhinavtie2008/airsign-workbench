"""Human-operated controls. No GitHub adapter is exposed to the STDIO process."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from typing import NoReturn
from uuid import UUID

from .coordination import Brief, Coordinator, Profile, overlaps, path_key
from .domain import now
from .events import positive
from .github import GitHub, Reader, ReadFailure, Row
from .maintainer import rows
from .storage import open_cache
from .telemetry import Outcome
from .triage import claims, criteria, labels, linked


def identity() -> int:
    gh = shutil.which("gh")
    if not gh:
        raise ValueError("authentication required")
    response = subprocess.run(  # noqa: S603 - fixed GitHub CLI identity query
        [gh, "api", "--hostname", "github.com", "user", "--jq", ".id"],
        capture_output=True,
        timeout=15,
        check=True,
    )
    return positive(int(response.stdout))


def snapshot(api: Reader, owner: int, b: Brief) -> Row:
    n = b.issue
    issue = api.one("issue", n=n)
    if (
        api.repo.get("private") is not False
        or "pull_request" in issue
        or issue["state"] != "open"
        or {u["id"] for u in issue["assignees"]} != {owner}
        or labels(issue) & {"status:blocked", "status:needs-design"}
    ):
        raise ValueError("assignment required")
    result = claims(issue, api.rest("comments", n=n), api.rest("events", n=n))
    if result["flags"] or len(result["claims"]) != 1:
        raise ValueError("confirm claim")
    body = issue.get("body") or ""
    checks = criteria(body)
    if max(b.acceptance) > len(checks):
        raise ValueError("criteria unavailable")
    deps = set(b.dependencies)
    if (
        not {
            int(v)
            for v in re.findall(
                r"(?i)(?:depends on|blocked by|requires)\s+#([1-9]\d*)", body
            )
        }
        <= deps
    ):
        raise ValueError("missing dependency")
    for d in deps:
        dep = api.one("issue", n=d)
        if (
            dep["state"] != "closed"
            or dep.get("state_reason") == "not_planned"
            or ("pull_request" in dep and not dep["pull_request"].get("merged_at"))
        ):
            raise ValueError("unresolved dependency")
    shared: Row = {
        "state": issue["state"],
        "observed": now().isoformat(),
        "criteria": [checks[i - 1] for i in b.acceptance],
        "claim": result["claims"][0],
    }
    if b.discussion:
        topics = rows(api.discussions("discussions"))
        source = next((d for d in topics if d["number"] == b.discussion), None)
        # The number must end the link: /discussions/12 is not Discussion 1.
        if not source or not re.search(re.escape(source["url"]) + r"(?!\d)", body):
            raise ValueError("unlinked discussion")
        shared["discussion"] = {
            "number": b.discussion,
            "answered": bool(source["answer"]),
            "updated": source["updatedAt"],
        }
    for pr in rows(api.rest("pulls")):
        if pr["state"] != "open":
            continue
        number = pr["number"]
        if number == b.pull:
            if n not in linked(pr.get("body") or "") or pr["user"]["id"] != owner:
                raise ValueError("unlinked PR")
            shared["pull"] = {
                "number": number,
                "head": pr["head"]["sha"],
                "draft": pr["draft"],
            }
        elif b.role == "implementer":
            paths = [path_key(p) for p in b.paths]
            if n in linked(pr.get("body") or "") or any(
                overlaps(name.casefold(), path)
                for f in rows(api.rest("files", n=number))
                for name in (f["filename"], f.get("previous_filename"))
                if name
                for path in paths
            ):
                raise ValueError("PR conflict")
    if b.pull and "pull" not in shared:
        raise ValueError("missing PR")
    return shared


def launch(env: Mapping[str, str]) -> NoReturn:
    ticket = env.get("AIRSIGN_BOT_TICKET", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket):
        raise ValueError("invalid ticket")
    child = {
        k: env[k]
        for k in (
            "HOME",
            "USERPROFILE",
            "SYSTEMROOT",
            "XDG_STATE_HOME",
            "AIRSIGN_BOT_TICKET",
        )
        if k in env
    }
    os.execve(sys.executable, [sys.executable, "-I", "-m", "airsign_bot.stdio"], child)  # noqa: S606 - replace launcher with the fixed isolated module


def local(
    args: list[str], env: Mapping[str, str], outcome: Outcome | None = None
) -> int:
    if env.get("CI") or env.get("GITHUB_ACTIONS"):
        print("Local use only.", file=sys.stderr)
        return 2
    try:
        if args == ["mcp", "serve", "--transport", "stdio"]:
            launch(env)
        if args == ["agent", "doctor"]:
            print(
                json.dumps(
                    {
                        "transport": "stdio",
                        "github_cli": bool(shutil.which("gh")),
                        "live_writes": False,
                    }
                )
            )
            return 0
        if not args or args[0] != "agent" or len(args) not in {2, 3}:
            raise ValueError
        op = args[1]
        if (len(args) == 2 and op not in {"register", "assign"}) or (
            len(args) == 3
            and op
            not in {
                "status",
                "connect",
                "disconnect",
                "cancel",
                "export",
                "delete",
                "disable",
                "revoke",
            }
        ):
            raise ValueError
        owner = identity()
        with open_cache() as cache:
            c = Coordinator(cache._db, owner)
            if op in {"register", "assign"}:
                data = sys.stdin.buffer.read(8193)
                if len(data) > 8192:
                    raise ValueError
                if op == "register":
                    result: Row = {
                        "agent": c.register(Profile.model_validate_json(data)),
                        "owner": owner,
                    }
                else:
                    brief = Brief.model_validate_json(data)
                    c.profile(str(brief.agent))
                    result = c.assign(
                        brief, snapshot(Reader(GitHub.local()), owner, brief)
                    )
            else:
                key = str(UUID(args[2]))
                if op == "status":
                    result = c.status(key)
                elif op in {"connect", "disconnect", "cancel"}:
                    if op == "connect":
                        row = cache._db.execute(
                            "SELECT brief,context FROM assignments JOIN agents USING(agent) WHERE owner=? AND run=? AND consent='active'",
                            (owner, key),
                        ).fetchone()
                        if not row:
                            raise ValueError("missing task")
                        previous = json.loads(row[1])
                        current = snapshot(
                            Reader(GitHub.local()),
                            owner,
                            Brief.model_validate_json(row[0]),
                        )
                        previous.pop("observed")
                        current.pop("observed")
                        if current != previous:
                            raise ValueError("task changed")
                    result = c.control(key, op)
                else:
                    result = c.manage(key, op)
        print(json.dumps(result))
        return 0
    except ReadFailure as e:
        if outcome is not None:
            outcome.denied = e.status == "access"
        print(e.status, file=sys.stderr)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        sqlite3.Error,
        subprocess.SubprocessError,
        OSError,
    ) as error:
        if outcome is not None:
            outcome.denied = isinstance(error, ValueError)
        print(
            "Agent operation refused. Check login, consent, scope and conflicts.",
            file=sys.stderr,
        )
    return 1
