"""Summarize attributable workflow observations without reading private alerts."""

import re
import sqlite3

from .community import ROOT, link
from .domain import REPO_ID
from .events import SHA, digest, positive
from .github import Page, Row
from .triage import labels

SOURCES = {
    "CI": "Actions",
    "Linux trials": "sandbox trials",
    "OSV lockfile scan": "OSV text log only",
    "Draft release notes": "Release Drafter status only",
    "Documentation": "Zensical / Pages",
    "OpenSSF Scorecard": "Scorecard status",
    "Coverage": "CI coverage",
    "Dependency review": "dependency review",
    "Secrets and dependencies": "pip-audit and secrets job",
    "ci-ok": "required gate",
}
OUTCOMES = {
    "success",
    "failure",
    "cancelled",
    "timed_out",
    "skipped",
    "startup_failure",
    "neutral",
    "stale",
    "action_required",
}


def status(row: Row) -> str:
    if row.get("status") != "completed":
        return (
            "pending"
            if row.get("status")
            in {"in_progress", "queued", "pending", "waiting", "requested"}
            else "unknown"
        )
    return row["conclusion"] if row.get("conclusion") in OUTCOMES else "unknown"


def checks(page: Page, sha: str) -> Row:
    signals = []
    gates = []
    for row in page.rows:
        if row.get("head_sha") != sha:
            continue
        name = row["name"]
        source = SOURCES.get(
            name, "CodeQL status" if name.startswith("CodeQL") else "other check"
        )
        signals.append(
            {
                "name": name,
                "provider": source,
                "status": status(row),
                "source": f"{ROOT}/runs/{positive(row['id'])}",
                "sha": sha,
            }
        )
        if name == "ci-ok" and (row.get("app") or {}).get("slug") == "github-actions":
            gates.append(status(row))
    return {
        "ci-ok": gates[0] if page.complete and len(gates) == 1 else "unknown",
        "signals": signals,
        "complete": page.complete,
        "changed_file_coverage": "unavailable",
    }


def watchers(
    issues: list[Row], comments: dict[int, Page]
) -> dict[tuple[str, str], str]:
    refs = {}
    for issue in issues:
        if "ci-failure" not in labels(issue) or issue["state"] != "open":
            continue
        number = issue["number"]
        for obj in (issue, *comments.get(number, Page(())).rows):
            if (obj.get("user") or {}).get("login") != "github-actions[bot]":
                continue
            body = obj.get("body") or ""
            run = re.search(re.escape(ROOT) + r"/actions/runs/([0-9]+)\b", body)
            sha = re.search(r"`([a-f0-9]{7})`", body)
            if run and sha:
                refs[run[1], sha[1]] = link("issues", number)
    return refs


def workflow_signals(
    page: Page, branch: str, refs: dict[tuple[str, str], str]
) -> list[Row]:
    latest: dict[str, Row] = {}
    for r in page.rows:
        if (
            r["head_branch"] != branch
            or r["name"] not in SOURCES
            or r["event"] == "pull_request"
        ):
            continue
        if not SHA.fullmatch(r["head_sha"]):
            continue
        old = latest.get(r["name"])
        if not old or (r["run_number"], r["run_attempt"]) > (
            old["run_number"],
            old["run_attempt"],
        ):
            latest[r["name"]] = r
    return [
        {
            "provider": SOURCES[name],
            "status": status(r),
            "attempt": r["run_attempt"],
            "sha": r["head_sha"],
            "source": link("actions/runs", r["id"]),
            "watcher": refs.get((str(r["id"]), r["head_sha"][:7])),
            "complete": page.complete,
        }
        for name, r in latest.items()
    ]


def releases(prs: list[Row], baseline: str | None) -> Row:
    if not baseline:
        return {"status": "no published baseline", "merged": []}
    return {
        "status": "draft",
        "merged": [
            link("pull", pr["number"])
            for pr in prs
            if pr.get("merged_at") and pr["merged_at"] > baseline
        ],
    }


def dependencies(prs: list[Row]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for pr in prs:
        if pr["state"] != "open" or (pr.get("user") or {}).get("login") not in {
            "dependabot[bot]",
            "renovate[bot]",
        }:
            continue
        groups.setdefault(pr["head"]["ref"], []).append(link("pull", pr["number"]))
    return groups


def findings(rows: list[Row]) -> list[Row]:
    """Group only exact matches from already sanitized scanner metadata."""
    groups: dict[str, Row] = {}
    for r in rows:
        key = digest(r["advisory"], r["package"], r["version"], r["path"])
        item = groups.setdefault(
            key,
            {
                "key": key,
                "identity": {
                    name: r[name] for name in ("path", "package", "version", "advisory")
                },
                "sources": [],
            },
        )
        ref = (r["provider"], r["source"])
        if ref not in item["sources"]:
            item["sources"].append(ref)
    return list(groups.values())


def changes(
    db: sqlite3.Connection, scope: str, items: list[Row], complete: bool
) -> list[Row]:
    """Never persist drafts or treat absent rows from partial reads as resolved."""
    result = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = dict(
            db.execute(
                "SELECT key,fingerprint FROM advisory_state WHERE repo=? AND scope=?",
                (REPO_ID, scope),
            )
        )
        if complete:
            db.execute(
                "DELETE FROM advisory_state WHERE repo=? AND scope=?", (REPO_ID, scope)
            )
        for row in items:
            key = digest(row["source"], row["reason"])
            fingerprint = digest(row)
            if previous.get(key) != fingerprint:
                result.append(row)
            previous[key] = fingerprint
            db.execute(
                "INSERT OR REPLACE INTO advisory_state VALUES(?,?,?,?)",
                (REPO_ID, scope, key, fingerprint),
            )
    return result
