"""Session-scoped tools. Only local structured reports can change state."""

import json
import re
import sqlite3
from typing import Literal, Self

from pydantic import Field, PositiveInt, model_validator

from .coordination import SHA, Brief, Connection, Contract, Coordinator, Paths, Test
from .domain import REPO, REPO_ID, now
from .github import Row
from .index import Index
from .policy import VERSION


class Query(Contract):
    phrase: str = Field(min_length=1, max_length=120)


class Plan(Contract):
    steps: tuple[
        Literal["inspect", "design", "implement", "test", "document", "review"], ...
    ] = Field(min_length=1, max_length=12)


class Progress(Contract):
    state: Literal["working", "blocked", "ready_for_review"]
    percent: int = Field(ge=0, le=100)


class EvidenceRef(Contract):
    commit: SHA
    run_id: PositiveInt


class Check(Contract):
    check: Test
    result: Literal["passed", "failed", "unavailable"]


class Handoff(Contract):
    commit: SHA
    files: Paths
    tests: tuple[Check, ...] = Field(min_length=1, max_length=6)
    limitations: tuple[
        Literal[
            "none_reported",
            "missing_access",
            "incomplete_checks",
            "needs_review",
            "unresolved_risk",
        ],
        ...,
    ] = Field(min_length=1, max_length=5)
    evidence: tuple[EvidenceRef, ...] = Field(min_length=1, max_length=8)
    assessment: Literal["ready", "concern", "uncertain"]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        results = {t.result for t in self.tests}
        none = "none_reported" in self.limitations
        if (
            (self.assessment == "ready" and "failed" in results)
            or (none and len(set(self.limitations)) > 1)
            or (none and "unavailable" in results)
        ):
            raise ValueError("contradictory handoff")
        return self


class Request(Contract):
    draft: Literal["discussion_reply", "create_issue"]


READS: dict[str, type[Contract]] = {
    "get_project_overview": Contract,
    "search_repository": Query,
    "get_issue_context": Contract,
    "get_pull_request_context": Contract,
    "get_roadmap_area": Query,
    "get_architecture_component": Query,
    "get_policy_summary": Contract,
    "get_task_brief": Contract,
    "get_agent_run_status": Contract,
}
REPORTS: dict[str, type[Contract]] = {
    "submit_plan": Plan,
    "report_progress": Progress,
    "submit_handoff": Handoff,
    "attach_evidence_reference": EvidenceRef,
    "request_review": Contract,
    "request_action": Request,
}


def catalog() -> dict[str, type[Contract]]:
    tools = {}
    for short, model in [*READS.items(), *REPORTS.items()]:
        name = "airsign_" + short
        if not re.fullmatch("[A-Za-z0-9_]{1,64}", name) or name in tools:
            raise ValueError("invalid tool registration")
        tools[name] = model
    return tools


TOOLS = catalog()


def context(
    db: sqlite3.Connection, brief: Brief, shared: Row, run: str, op: str, data: Contract
) -> Row:
    if op == "get_project_overview":
        return {
            "repository": REPO,
            "index": Index(db).status(),
            "authority": "coordination only",
        }
    if op == "get_task_brief":
        return {
            **brief.model_dump(mode="json"),
            "run": run,
            "branch": f"feat/{brief.issue}-{run}",
            "worktree": f"work-{run}",
            "restricted": "Only exact listed files. No OS or GitHub authority.",
        }
    if op == "get_agent_run_status":
        return {
            "run": run,
            "state": "running",
            "shared": shared["state"],
            "observed": shared["observed"],
        }
    if op == "get_policy_summary":
        return {"policy": VERSION, "writes": False, "authority": "local reports only"}
    if op == "get_issue_context":
        return {
            "issue": brief.issue,
            "state": shared["state"],
            "criteria": shared["criteria"],
            "criterion_ids": shared.get("criterion_ids", []),
            "discussion": shared.get("discussion"),
        }
    if op == "get_pull_request_context":
        return {"pull": shared.get("pull")}
    if not isinstance(data, Query):
        raise ValueError("missing search phrase")
    docs = {
        "get_roadmap_area": "docs/Roadmap.md",
        "get_architecture_component": "docs/Architecture.md",
    }
    allowed = (docs[op],) if op in docs else brief.paths
    hits: list[Row] = []
    for path in allowed:
        matches = Index(db).search(data.phrase, path)
        hits.extend(h for h in matches["hits"] if h["path"] == path)
        if len(hits) >= 8:
            break
    return {"hits": hits[:8], "freshness": "unknown"}


def report(
    db: sqlite3.Connection, brief: Brief, owner: int, run: str, op: str, data: Contract
) -> Row:
    if op not in brief.operations:
        raise ValueError("outside brief")
    if (
        brief.role != "implementer"
        and isinstance(data, Plan)
        and set(data.steps) & {"implement", "document"}
    ):
        raise ValueError("read only")
    if isinstance(data, Handoff) and (
        not set(data.files) <= set(brief.paths)
        or (brief.role != "implementer" and data.files)
        or {t.check for t in data.tests} != set(brief.checks)
        or len(data.tests) != len(set(brief.checks))
        or any(ref.commit != data.commit for ref in data.evidence)
    ):
        raise ValueError("incomplete handoff")
    if db.execute("SELECT count(*) FROM reports WHERE run=?", (run,)).fetchone()[0] >= (
        128 if isinstance(data, Handoff) else 127
    ):
        raise ValueError("report limit")
    payload = data.model_dump_json()
    latest = db.execute(
        "SELECT payload FROM reports WHERE run=? AND kind=? ORDER BY rowid DESC LIMIT 1",
        (run, op),
    ).fetchone()
    # Skip an immediate retry, but keep a later return to an earlier report.
    if not latest or latest[0] != payload:
        db.execute("INSERT INTO reports VALUES(?,?,?)", (run, op, payload))
    if isinstance(data, Handoff):
        state = (
            "validation_failed"
            if any(t.result == "failed" for t in data.tests)
            else "evidence_unverified"
        )
        Coordinator(db, owner).finish(run, state)
        return {"status": state, "verified": False, "requires_human_review": True}
    return {
        "status": "draft_only" if op == "request_action" else "reported",
        "verified": False,
    }


def invoke(db: sqlite3.Connection, connection: Connection, name: str, args: Row) -> Row:
    raw = json.dumps(args, allow_nan=False)
    if len(raw) > 8192 or name not in TOOLS:
        raise ValueError("unknown or oversized")
    data = TOOLS[name].model_validate_json(raw)
    op = name.removeprefix("airsign_")
    with db:
        db.execute("BEGIN IMMEDIATE")
        stamp = int(now().timestamp())
        row = db.execute(
            """SELECT owner,brief,context FROM assignments JOIN agents USING(agent)
              WHERE run=? AND session=? AND status='running' AND consent='active' AND expires>? AND deadline>? AND repo=?""",
            (connection.run, connection.session, stamp, stamp, REPO_ID),
        ).fetchone()
        if not row:
            raise ValueError("inactive")
        owner, source, shared = row
        brief = Brief.model_validate_json(source)
        if op in READS:
            result = context(db, brief, json.loads(shared), connection.run, op, data)
        else:
            result = report(db, brief, owner, connection.run, op, data)
        if len(json.dumps(result)) > 12288:
            raise ValueError("result limit")
        return result
