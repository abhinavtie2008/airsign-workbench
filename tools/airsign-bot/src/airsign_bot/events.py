"""Normalize untrusted Actions data separately from the trusted job context."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .domain import REPO, REPO_ID

SHA = re.compile("[0-9a-f]{40}")
COMMENTS = {"created", "edited", "deleted"}
ACTIONS = {
    "discussion": {
        "created",
        "edited",
        "deleted",
        "category_changed",
        "answered",
        "unanswered",
    },
    "discussion_comment": COMMENTS,
    "issue_comment": COMMENTS,
    "pull_request_review_comment": COMMENTS,
    "issues": {"opened", "edited", "assigned", "unassigned", "closed", "reopened"},
    "pull_request": {"opened", "edited", "synchronize", "reopened", "closed"},
    "pull_request_review": {"submitted", "edited", "dismissed"},
    "workflow_run": {"completed"},
}
WORKFLOWS = {
    "CI",
    "Linux trials",
    "Documentation",
    "OSV lockfile scan",
    "OpenSSF Scorecard",
    "Draft release notes",
}


def digest(*parts: object) -> str:
    return hashlib.sha256(
        json.dumps(
            parts, separators=(",", ":"), sort_keys=True, allow_nan=False
        ).encode()
    ).hexdigest()


def positive(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("invalid identifier")
    return value


def identity(repo: dict[str, Any]) -> None:
    if repo["full_name"] != REPO or positive(repo["id"]) != REPO_ID:
        raise ValueError("wrong repository")


@dataclass(frozen=True)
class Context:
    workflow_ref: str
    workflow_sha: str
    trusted_main: str
    actor_id: int
    run_id: int
    attempt: int
    workflows: dict[int, str]
    scopes: frozenset[str]


@dataclass(frozen=True)
class Event:
    kind: str
    action: str
    number: int
    parent_id: int
    object_id: int
    revision: str
    run_id: int
    attempt: int
    schema_version: int = 1

    @property
    def key(self) -> str:
        return digest(
            self.schema_version,
            REPO_ID,
            self.kind,
            self.parent_id,
            self.object_id,
            self.action,
            self.revision,
        )


def normalize(ctx: Context, kind: str, data: dict[str, Any]) -> Event:
    try:
        identity(data["repository"])
        if (
            ctx.workflow_ref
            != f"{REPO}/.github/workflows/maintainer-read.yml@refs/heads/main"
            or not SHA.fullmatch(ctx.trusted_main)
            or ctx.workflow_sha != ctx.trusted_main
            or positive(data["sender"]["id"]) != positive(ctx.actor_id)
            or data["sender"]["type"] != "User"
            or data["action"] not in ACTIONS[kind]
        ):
            raise ValueError
        area = kind.split("_")[0]
        required = {
            "discussion": "discussions",
            "issues": "issues",
            "issue": "issues",
            "pull": "pull-requests",
            "workflow": "actions",
        }[area]
        if ctx.scopes != frozenset({"contents", required}):
            raise ValueError
        parent = data[
            {
                "discussion": "discussion",
                "issues": "issue",
                "issue": "issue",
                "pull": "pull_request",
                "workflow": "workflow_run",
            }[area]
        ]
        parent_id = positive(parent["id"])
        if area == "workflow":
            verify_run(parent, ctx.workflows)
            number = parent_id
        else:
            number = positive(parent["number"])
        obj = (
            data["comment"]
            if kind.endswith("_comment")
            else data["review"]
            if kind == "pull_request_review"
            else parent
        )
        revision = (
            obj.get("updated_at") or obj.get("submitted_at") or obj.get("created_at")
        )
        if (
            not isinstance(revision, str)
            or datetime.fromisoformat(revision).tzinfo is None
        ):
            raise ValueError
        if kind == "issue_comment" and "pull_request" in parent:
            kind = "pr_issue_comment"
        return Event(
            kind,
            data["action"],
            number,
            parent_id,
            positive(obj["id"]),
            fingerprint(obj, kind),
            positive(ctx.run_id),
            positive(ctx.attempt),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError("untrusted or incomplete event") from None


def verify_run(run: dict[str, Any], allowed: dict[int, str]) -> None:
    identity(run["repository"])
    positive(run["id"])
    positive(run["run_attempt"])
    if (
        run["name"] not in WORKFLOWS
        or allowed.get(positive(run["workflow_id"])) != run["name"]
        or run["event"]
        not in {"pull_request", "push", "schedule", "workflow_dispatch", "release"}
        or run["status"] != "completed"
        or not SHA.fullmatch(run["head_sha"])
    ):
        raise ValueError("unknown run")


def token_trigger(event: str, action: str) -> str:
    if event in {"workflow_dispatch", "repository_dispatch"}:
        return "dispatch"
    if event == "pull_request" and action in {"opened", "synchronize", "reopened"}:
        return "approval_required"
    return "suppressed"


def fingerprint(obj: dict[str, Any], kind: str = "") -> str:
    """Compare fields common to webhook and refreshed API representations."""
    if kind.startswith("discussion"):
        return digest(
            obj.get("updated_at"),
            obj.get("body"),
            obj.get("category", {}).get("name"),
            obj.get("answer_html_url"),
        )
    return digest(
        obj.get("updated_at") or obj.get("submitted_at") or obj.get("created_at"),
        obj.get("body"),
        obj.get("state"),
        obj.get("head", {}).get("sha"),
        obj.get("head_sha"),
        obj.get("run_attempt"),
        obj.get("workflow_id"),
        obj.get("event"),
        obj.get("category", {}).get("id"),
        obj.get("answer_html_url"),
    )
