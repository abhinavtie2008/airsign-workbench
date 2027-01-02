"""Read-only reconciliation. No result authorizes a submission."""

from dataclasses import dataclass, field
from typing import Literal

from .domain import REPO, REPO_ID
from .events import Event, digest, fingerprint, positive, verify_run
from .github import Page, Reader, ReadFailure, Row

type Result = Literal[
    "current", "invalidate", "unknown", "confirmed", "inspect", "conflict"
]


def _find(page: Page, identifier: int, field: str = "id") -> Row:
    matches = [row for row in page.rows if row.get(field) == identifier]
    if not page.complete or len(matches) != 1:
        raise ReadFailure("partial")
    return matches[0]


def _fresh(client: Reader, event: Event, workflows: dict[int, str]) -> Row:
    kind = event.kind
    n = event.number
    if kind == "workflow_run":
        run = client.one("run", n=n)
        verify_run(run, workflows)
        return run
    if kind.startswith("discussion"):
        parent = _find(client.discussions("discussions"), event.parent_id, "databaseId")
        if parent["number"] != n:
            raise ReadFailure("invalid")
        obj = (
            parent
            if kind == "discussion"
            else _find(client.discussions("comments", n), event.object_id, "databaseId")
        )
        return {
            "id": obj["databaseId"],
            "body": obj["body"],
            "updated_at": obj["updatedAt"],
            "category": obj.get("category", {}),
            "answer_html_url": (obj.get("answer") or {}).get("url"),
        }
    parent = client.one(
        "issue" if kind in {"issues", "issue_comment", "pr_issue_comment"} else "pull",
        n=n,
    )
    if parent["id"] != event.parent_id or parent["number"] != n:
        raise ReadFailure("invalid")
    if kind == "pr_issue_comment" and "pull_request" not in parent:
        raise ReadFailure("invalid")
    route = {
        "issue_comment": "comments",
        "pr_issue_comment": "comments",
        "pull_request_review": "reviews",
        "pull_request_review_comment": "review_comments",
    }.get(kind)
    return _find(client.rest(route, n=n), event.object_id) if route else parent


def refresh(client: Reader, event: Event, workflows: dict[int, str]) -> Result:
    if event.action in {"deleted", "category_changed", "answered", "unanswered"}:
        return "invalidate"
    try:
        obj = _fresh(client, event, workflows)
        if (
            positive(obj["id"]) != event.object_id
            or fingerprint(obj, event.kind) != event.revision
        ):
            return "invalidate"
        return "current"
    except (ReadFailure, KeyError, TypeError, ValueError, AttributeError):
        return "unknown"


@dataclass(frozen=True)
class Effect:
    source: Event
    target: int
    operation: Literal["comment", "issue"]
    payload: str = field(repr=False)
    command_id: int

    @property
    def key(self) -> str:
        return digest(
            REPO_ID,
            self.source.parent_id,
            self.source.object_id,
            self.source.revision,
            positive(self.target),
            self.operation,
            self.payload,
            positive(self.command_id),
        )

    @property
    def marker(self) -> str:
        return f"<!-- airsign-bot:v1:{self.key} -->"

    @property
    def link(self) -> str:
        kind = self.source.kind
        path = (
            "discussions"
            if kind.startswith("discussion")
            else "pull"
            if kind.startswith(("pull", "pr_"))
            else "actions/runs"
            if kind == "workflow_run"
            else "issues"
        )
        return f"https://github.com/{REPO}/{path}/{self.source.number}"


def reconcile(
    client: Reader, effect: Effect, bot_id: int, *, attempted: bool, pending: int = 0
) -> Result:
    if not 0 <= pending < 100:
        return "unknown"
    try:
        page = (
            client.rest("issues")
            if effect.operation == "issue"
            else client.rest("comments", n=effect.target)
        )
        if not page.complete:
            return "unknown"
        matches = 0
        for row in page.rows:
            if effect.operation == "issue" and "pull_request" in row:
                continue
            body = row["body"] or ""
            if effect.marker not in body:
                continue
            if (
                row["user"]["id"] != positive(bot_id)
                or row["user"]["type"] != "Bot"
                or body != effect.payload + "\n\n" + effect.link + "\n" + effect.marker
                or matches
            ):
                return "conflict"
            matches += 1
        if matches:
            return "confirmed"
        return "unknown" if attempted else "inspect"
    except (ReadFailure, KeyError, TypeError, ValueError):
        return "unknown"
