"""Read committed evidence after the fixture service exits. Never dispatch work."""

import os
import sqlite3
from contextlib import closing

from airsign.contracts import Workspace
from airsign.receipts import Proposal, replay
from airsign.registry import Registry


def outcome(decision, rows, digest):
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
