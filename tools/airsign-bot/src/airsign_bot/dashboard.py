"""Render a private, script-free snapshot. No server or action handlers."""

import os
import sqlite3
import sys
import time
from collections.abc import Mapping
from contextlib import closing
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from .community import link
from .coordination import ACTIVE, Brief, Profile
from .domain import REPO, REPO_ID, now
from .github import GitHub, Reader, ReadFailure
from .signals import checks, workflow_signals
from .storage import MIGRATIONS
from .telemetry import private_dir, require_private_file
from .triage import labels

HEADER = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AirSign Workbench | Maintainer snapshot</title>
<style>
body{font:1rem/1.55 system-ui,sans-serif;color:#16293b;background:#f5f7fa;max-width:72rem;margin:auto;padding:3vw}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,27rem),1fr));gap:1rem}
section{background:white;padding:1.3rem;border:1px solid #ccd6df;border-radius:.6rem;overflow-wrap:anywhere}
h1,h2{line-height:1.2;margin:0 0 .7rem}h2{font-size:1.2rem}
a{color:#064e93;text-underline-offset:.2em}a:focus-visible{outline:3px solid #a13c06}
ul{padding-left:1.2rem}li{margin:.4rem 0}nav{display:flex;flex-wrap:wrap;gap:1rem;margin:1rem 0}
</style></head><body><header><h1>Maintainer snapshot</h1>"""

type Panels = dict[str, list[str]]


def reference(kind: str, number: int) -> str:
    return f'<a href="{link(kind, number)}">#{number}</a>'


def local_panels(path: Path) -> Panels:
    panels: Panels = {"Tasks and runs": [], "Agent consent": [], "Approval queue": []}
    if path.is_symlink():
        raise ValueError
    if not path.exists():
        return {k: ["No local cache yet."] for k in panels}
    require_private_file(path)
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone() != (len(MIGRATIONS),):
            raise ValueError("unsupported cache version")
        if db.execute("SELECT id FROM repositories").fetchall() != [(REPO_ID,)]:
            raise ValueError
        for consent, raw in db.execute(
            "SELECT consent,profile FROM agents WHERE repo=? ORDER BY rowid DESC LIMIT 50",
            (REPO_ID,),
        ):
            profile = Profile.model_validate_json(raw)
            if consent not in {"active", "revoked", "disabled"}:
                raise ValueError
            panels["Agent consent"].append(
                f"{profile.provider} {profile.version} · {consent} · {', '.join(profile.capabilities)}"
            )
        for data, state, expiry, deadline in db.execute(
            """SELECT brief,status,expires,deadline FROM assignments JOIN agents USING(agent)
            WHERE repo=? ORDER BY assignments.rowid DESC LIMIT 50""",
            (REPO_ID,),
        ):
            b = Brief.model_validate_json(data)
            if state == "completed":
                state = "evidence_unverified"
            if state not in (
                *ACTIVE,
                "validation_failed",
                "evidence_unverified",
                "cancelled",
                "timed_out",
            ):
                raise ValueError
            if state in ACTIVE and expiry <= now().timestamp():
                state = "timed_out"
            elif state == "running" and (not deadline or deadline <= now().timestamp()):
                state = "awaiting_input"
            panels["Tasks and runs"].append(
                f"{reference('issues', b.issue)} · {b.role} · {state.replace('_', ' ')}"
            )
        count = db.execute(
            """SELECT count(*) FROM records WHERE repo=? AND kind='ActionProposal'
        AND json_extract(data,'$.state')='awaiting_review'""",
            (REPO_ID,),
        ).fetchone()[0]
        panels["Approval queue"].append(
            f"{count} local records awaiting review. Approval is unavailable here."
        )
        # Requests are historical reports. There is no resolution event to infer pending status.
        requests = dict(
            db.execute(
                """SELECT kind, count(*) FROM reports JOIN assignments USING(run)
               JOIN agents USING(agent) WHERE repo=? AND kind IN ('request_review','request_action')
               GROUP BY kind""",
                (REPO_ID,),
            )
        )
        panels["Approval queue"].append(
            f"Recorded requests (all runs) · review {requests.get('request_review', 0)} · "
            f"action drafts {requests.get('request_action', 0)}. These counts include past requests."
        )
    return panels


def public_panels(api: Reader) -> Panels:
    if api.repo.get("private") is not False or api.repo["id"] != REPO_ID:
        raise ValueError
    issues = api.rest("issues")
    pulls = api.rest("pulls")
    runs = api.rest("runs")
    queue: list[str] = []
    blockers: list[str] = []
    for issue in issues.rows:
        if issue["state"] != "open" or "pull_request" in issue:
            continue
        flags = labels(issue)
        blocked = "status:blocked" in flags or "ci-failure" in flags
        reason = (
            "CI failure"
            if "ci-failure" in flags
            else "blocked"
            if blocked
            else "assigned"
            if issue["assignees"]
            else "unassigned"
        )
        (blockers if blocked else queue).append(
            f"{reference('issues', issue['number'])} · {reason}"
        )
    active = [pr for pr in pulls.rows if pr["state"] == "open"]
    reviews = []
    failed = unknown = 0
    for pr in active[:10]:
        sha = pr["head"]["sha"]
        try:
            gate = checks(api.rest("checks", ref=sha), sha)["ci-ok"]
        except (ReadFailure, KeyError, ValueError, TypeError, AttributeError, OSError):
            gate = "unknown"
        if gate in {
            "failure",
            "timed_out",
            "startup_failure",
            "cancelled",
            "action_required",
        }:
            failed += 1
        elif gate != "success":
            unknown += 1
        state = "draft" if pr["draft"] else "open"
        reviews.append(
            f"{reference('pull', pr['number'])} · {state} · ci-ok {escape(gate)} · {escape(sha[:7])}"
        )
    signals = workflow_signals(runs, api.repo["default_branch"], {})
    workflows = [
        f'<a href="{escape(s["source"])}">{escape(s["provider"])}</a> · {escape(s["status"])} · {escape(s["sha"][:7])}'
        for s in signals
    ]
    complete = (
        issues.complete
        and pulls.complete
        and runs.complete
        and not unknown
        and len(active) <= 10
    )
    note = "Partial GitHub results." if not complete else "Public GitHub snapshot."
    failures = sum(s["status"] not in {"success", "skipped"} for s in signals)
    return {
        "Repository health": [
            note,
            f"{len(queue) + len(blockers)} open issues · {len(active)} open PRs",
        ],
        "Blockers": blockers[:50],
        "Issue triage": queue[:50],
        "Pull requests and CI": reviews,
        "Workflow evidence": workflows or ["No matching default-branch runs found."],
        "Release review": [
            f"{len(blockers)} visible blockers · {failures} workflow signals to inspect.",
            f"PR ci-ok · {failed} failed or interrupted · {unknown} unresolved · {max(0, len(active) - 10)} unexamined.",
            "Check the current head, release criteria and independent reviews on GitHub. Readiness is unverified.",
        ],
    }


def render(directory: Path, online: bool) -> str:
    panels = local_panels(directory / "workbench.sqlite3")
    message = "Offline. Use --github for public issues, CI and release signals."
    if online:
        try:
            panels.update(public_panels(Reader(GitHub())))
            message = "Public GitHub reads enabled."
        except (ReadFailure, KeyError, ValueError, TypeError, AttributeError, OSError):
            message = "GitHub data unavailable. Check connectivity and rate limits before refreshing."
    nav = "".join(f'<a href="#p{i}">{name}</a>' for i, name in enumerate(panels))
    sections = []
    for i, (name, items) in enumerate(panels.items()):
        content = (
            "".join(f"<li>{row}</li>" for row in items)
            or "<li>No matching records in this view.</li>"
        )
        sections.append(
            f'<section id="p{i}"><h2>{name}</h2><ul>{content}</ul></section>'
        )
    return (
        HEADER + f"<p>{REPO} · {now():%Y-%m-%d %H:%M UTC}</p><p>{message}</p>"
        "<p>Read only · Local OS account · Up to 50 rows per list and 10 PRs. Links open GitHub.</p>"
        f'<nav aria-label="Sections">{nav}</nav></header><main>{"".join(sections)}</main></body></html>'
    )


def dashboard(args: list[str], env: Mapping[str, str]) -> int:
    if (
        env.get("CI")
        or env.get("GITHUB_ACTIONS")
        or args not in ([], ["--github"], ["--watch"], ["delete", "--confirm"])
    ):
        return 2
    try:
        directory = private_dir()
        target = directory / "dashboard.html"
        if args == ["delete", "--confirm"]:
            target.unlink(missing_ok=True)
            return 0
        if args == ["--watch"]:
            try:
                while True:
                    save(
                        target,
                        render(directory, False).replace(
                            "<head>",
                            '<head><meta http-equiv="refresh" content="60">',
                            1,
                        ),
                    )
                    time.sleep(60)
            except KeyboardInterrupt:
                save(target, render(directory, False))
                return 0
        save(target, render(directory, bool(args)))
        print("Snapshot saved in the bot state directory as dashboard.html.")
        return 0
    except (OSError, ValueError, TypeError, sqlite3.Error):
        print(
            "Snapshot unavailable. Check cache version and directory permissions. Earlier snapshots may be stale.",
            file=sys.stderr,
        )
        return 1


def save(target: Path, html: str) -> None:
    with NamedTemporaryFile(
        dir=target.parent, mode="w", encoding="utf-8", delete_on_close=False
    ) as tmp:
        tmp.write(html)
        tmp.close()
        os.replace(tmp.name, target)
