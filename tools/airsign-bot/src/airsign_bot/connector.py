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

from .agent_tools import Handoff
from .coordination import (
    Brief,
    Coordinator,
    Profile,
    emergency_stop,
    overlaps,
    path_key,
)
from .domain import REPO_ID, now
from .events import digest, positive
from .github import GitHub, Reader, ReadFailure, Row
from .maintainer import rows
from .signals import checks
from .storage import open_cache
from .telemetry import Outcome
from .triage import claim_intent, claims, criteria, labels, linked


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


def declarations(body: str) -> set[str]:
    paths = set()
    for line in body.splitlines():
        if line.startswith("AirSign paths: "):
            for part in line.removeprefix("AirSign paths: ").split(","):
                value = part.strip()
                if value.startswith("`") and value.endswith("`"):
                    value = value[1:-1]
                if value:
                    paths.add(path_key(value.removesuffix("/")))
    return paths


def shared_claims(api: Reader, b: Brief) -> list[int]:
    """Only assigned open issues and their assignees' explicit active claims."""
    paths = {path_key(p) for p in b.paths}
    conflicts = []
    for issue in rows(api.rest("issues")):
        if (
            issue["state"] != "open"
            or "pull_request" in issue
            or issue["number"] == b.issue
            or not issue["assignees"]
        ):
            continue
        declared = declarations(issue.get("body") or "")
        if issue.get("comments", 0):
            owners = {user["id"] for user in issue["assignees"]}
            active: dict[int, set[str]] = {}
            comments = rows(api.rest("comments", n=positive(issue["number"])))
            for comment in sorted(comments, key=lambda c: (c["created_at"], c["id"])):
                author = comment.get("user") or {}
                who = author.get("id")
                if (
                    type(who) is not int
                    or author.get("type") != "User"
                    or who not in owners
                ):
                    continue
                body = comment.get("body") or ""
                intent = claim_intent(body)
                if intent == "release":
                    active.pop(who, None)
                elif intent == "claim":
                    active[who] = declarations(body)
            for claimed in active.values():
                declared.update(claimed)
        if any(overlaps(path, other) for path in paths for other in declared):
            conflicts.append(positive(issue["number"]))
    return sorted(conflicts)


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
        "criteria": [checks[i - 1][:200] for i in b.acceptance],
        "criterion_ids": [digest(n, checks[i - 1]) for i in b.acceptance],
        "claim": result["claims"][0],
    }
    if b.role == "implementer":
        conflicts = shared_claims(api, b)
        if conflicts:
            print(json.dumps({"overlapping_issues": conflicts}), file=sys.stderr)
            raise ValueError("shared file conflict")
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


def verify_handoff(api: Reader, owner: int, b: Brief, h: Handoff) -> Row:
    """Transient read-only corroboration. A report never grants approval."""
    unknown = {"status": "evidence_unverified", "requires_human_review": True}
    failed = {**unknown, "status": "validation_failed"}
    if any(t.result == "failed" for t in h.tests):
        return failed
    if (
        not b.pull
        or any(t.result != "passed" for t in h.tests)
        or h.assessment != "ready"
        or set(h.limitations) - {"none_reported", "needs_review"}
    ):
        return unknown
    if {t.check for t in h.tests} != set(b.checks) or any(
        e.commit != h.commit for e in h.evidence
    ):
        return failed
    current = snapshot(api, owner, b)
    if current["pull"]["head"] != h.commit:
        return failed
    files = rows(api.rest("files", n=b.pull))
    paths = {f["filename"] for f in files}
    old = {f["previous_filename"] for f in files if "previous_filename" in f}
    if b.role == "implementer" and (
        paths != set(h.files) or not (paths | old) <= set(b.paths)
    ):
        return failed
    for ref in h.evidence:
        run = api.one("run", n=ref.run_id)
        if (
            run["repository"]["id"] != REPO_ID
            or run["head_sha"] != h.commit
            or run["id"] != ref.run_id
        ):
            return failed
        if (
            run.get("path") != ".github/workflows/ci.yml"
            or run.get("event") != "pull_request"
        ):
            return unknown
        if run["status"] != "completed":
            return unknown
        if run["conclusion"] != "success":
            return failed
    gate = checks(api.rest("checks", ref=h.commit), h.commit)["ci-ok"]
    if gate != "success":
        return failed if gate in {"failure", "timed_out", "cancelled"} else unknown
    latest = api.one("pull", n=b.pull)
    if (
        latest["state"] != "open"
        or latest["head"]["sha"] != h.commit
        or latest["changed_files"] != len(files)
        or latest["draft"]
    ):
        return unknown
    return {
        **unknown,
        "status": "ready_for_review",
        "head": h.commit,
        "individual_checks": "self_reported",
    }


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
        if args == ["agent", "emergency-stop", "--confirm"]:
            with open_cache() as cache:
                emergency_stop(cache._db)
            print(
                "All active local agent registrations revoked. Stop external processes separately."
            )
            return 0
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
                "conflicts",
                "verify",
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
                if op == "conflicts":
                    record = cache._db.execute(
                        "SELECT brief FROM assignments JOIN agents USING(agent) WHERE run=? AND owner=? AND repo=?",
                        (key, owner, REPO_ID),
                    ).fetchone()
                    if not record:
                        raise ValueError
                    result = {
                        "overlapping_issues": shared_claims(
                            Reader(GitHub.local()), Brief.model_validate_json(record[0])
                        )
                    }
                elif op == "verify":
                    record = cache._db.execute(
                        """SELECT brief,payload FROM assignments JOIN agents USING(agent) JOIN reports USING(run)
                        WHERE run=? AND owner=? AND repo=? AND kind='submit_handoff'""",
                        (key, owner, REPO_ID),
                    ).fetchone()
                    if not record:
                        raise ValueError
                    result = verify_handoff(
                        Reader(GitHub.local()),
                        owner,
                        Brief.model_validate_json(record[0]),
                        Handoff.model_validate_json(record[1]),
                    )
                elif op == "status":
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
