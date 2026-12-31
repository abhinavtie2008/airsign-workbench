"""Read committed evidence after the fixture service exits. Never dispatch work."""

import os
import re
import sqlite3
from contextlib import closing
from uuid import UUID

from airsign.contracts import Workspace
from airsign.receipts import Proposal, replay
from airsign.registry import Registry


def outcome(decision, rows, digest):
    if decision.operation == "unsupported" and decision.outcome != "deny":
        return "conflict"
    if not rows:
        return "decision_only"
    if any(
        row["proposal_sha256"] != digest
        or row["action"] != "fixture.gate." + decision.operation
        for row in rows
    ):
        return "conflict"
    events = [row["event"] for row in rows]
    if events == ["gate_blocked"]:
        return "blocked"
    if decision.outcome != ("allow" if decision.operation == "read" else "review"):
        return "conflict"
    if events in (["gate_authorized"], ["gate_authorized", "gate_delivery_unknown"]):
        return "delivery_unknown"
    if events[:2] != ["gate_authorized", "gate_delivered"]:
        return "conflict"
    if len(events) == 2:
        return "delivered_unconfirmed"
    if events[2] not in {"tool_reported_success", "tool_reported_error"}:
        return "conflict"
    if len(events) == 3:
        return "effect_unknown"
    if len(events) != 4:
        return "conflict"
    if events[3] in {"effect_unavailable", "effect_mismatch"}:
        return events[3]
    if events[2] == "tool_reported_error":
        return "tool_error" if events[3] == "effect_unchanged" else "conflict"
    expected = (
        "effect_unchanged" if decision.operation == "read" else "effect_edit_matched"
    )
    return expected if events[3] == expected else "conflict"


def reconcile(case, audit, plan):
    """Summarize the pinned session, including decisions whose replies were lost."""
    database = case.state / "airsign/registry.sqlite3"
    binding = case.session.binding
    workspace = Workspace(
        project_id=binding.project_id, root=case.original, owner=f"uid:{os.getuid()}"
    )
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            project = db.execute(
                "SELECT id,owner FROM projects WHERE root=?", (str(workspace.root),)
            ).fetchone()
            if project != (str(workspace.project_id), workspace.owner):
                return {"status": "conflict"}
            store = Registry(db, workspace)
            if store.get(binding.session_id) != case.session:
                return {"status": "stale_session"}
            decisions = replay(store, binding.session_id)
            if not decisions:
                return {"status": "no_decision"}
            if len(decisions) > len(plan):
                return {"status": "conflict"}
            actions: list[dict[str, str]] = []
            for decision, (operation, _, digest) in zip(decisions, plan, strict=False):
                if (
                    not isinstance(decision, Proposal)
                    or decision.binding != binding
                    or decision.operation != operation
                ):
                    return {"status": "conflict"}
                rid = str(decision.action_id)
                result = outcome(decision, audit.history(rid), digest)
                if result == "conflict" or (
                    actions and actions[-1]["outcome"] != "effect_unchanged"
                ):
                    return {"status": "conflict"}
                actions.append(
                    {"action_id": rid, "decision": decision.outcome, "outcome": result}
                )
            return {"status": "recorded", "actions": actions}
    except (ValueError, OSError, sqlite3.Error, TypeError):
        return {"status": "unavailable"}


def recorded_sessions(audit, session_id=None):
    """Rebuild recorded outcomes from a single read-only workspace snapshot."""
    try:
        audit._check_directory()
        audit._check_database()
    except FileNotFoundError:
        return []
    with closing(
        sqlite3.connect(audit.path.as_uri() + "?mode=ro", uri=True, timeout=3)
    ) as db:
        db.execute("BEGIN")
        if not db.execute("PRAGMA table_info(gate_decisions)").fetchone():
            return []
        workspace = str(audit.root)
        selected = str(session_id) if session_id else None
        ids = db.execute(
            """SELECT session FROM gate_decisions
            WHERE workspace=? AND (? IS NULL OR session=?)
            GROUP BY session ORDER BY MAX(rowid) DESC""",
            (workspace, selected, selected),
        ).fetchall()
        reports = []
        for (sid,) in ids:
            try:
                if str(UUID(sid)) != sid:
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                raise ValueError("Invalid recorded session identifier") from None
            try:
                report = _recorded_session(db, audit, sid)
            except (TypeError, ValueError):
                report = {"status": "conflict"}
            reports.append({"session_id": sid, **report})
        return reports


def _recorded_session(db, audit, sid):
    rows = db.execute(
        """SELECT step,action_id,digest,receipt FROM gate_decisions
        WHERE workspace=? AND session=? ORDER BY step LIMIT 3""",
        (str(audit.root), sid),
    ).fetchall()
    if len(rows) not in (1, 2):
        return {"status": "conflict"}
    actions: list[dict[str, str]] = []
    first = Proposal.model_validate_json(rows[0][3])
    operations = (
        ("unsupported",) if first.operation == "unsupported" else ("read", "edit")
    )
    if len(rows) > len(operations):
        return {"status": "conflict"}
    for index, (step, rid, digest, raw) in enumerate(rows):
        decision = Proposal.model_validate_json(raw)
        if (
            step != index + 1
            or decision.sequence != step
            or str(decision.binding.session_id) != sid
            or decision.binding != first.binding
            or decision.agent_instance_id != first.agent_instance_id
            or str(decision.action_id) != rid
            or decision.operation != operations[index]
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or (actions and actions[-1]["outcome"] != "effect_unchanged")
        ):
            return {"status": "conflict"}
        result = outcome(decision, audit._history_rows(db, rid), digest)
        if result == "conflict":
            return {"status": "conflict"}
        actions.append(
            {
                "action_id": rid,
                "operation": decision.operation,
                "decision": decision.outcome,
                "outcome": result,
            }
        )
    status = {
        "blocked": "blocked",
        "effect_edit_matched": "verified_edit",
        "effect_mismatch": "needs_review",
        "effect_unavailable": "needs_review",
        "tool_error": "needs_review",
    }.get(actions[-1]["outcome"], "incomplete")
    return {"status": status, "actions": actions}
