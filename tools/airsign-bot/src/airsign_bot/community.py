"""Local advisory text. Remote prose is quoted data and never a command."""

import re
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from .domain import REPO, now
from .events import Event, positive
from .github import Row
from .index import Index

ROOT = f"https://github.com/{REPO}"
GUIDE = f"{ROOT}/blob/main/CONTRIBUTING.md"
COMMANDS = (
    "help",
    "summarize",
    "explain",
    "similar",
    "draft-answer",
    "draft-issue",
    "community-report",
)
CATEGORIES = (
    "Introductions",
    "Help & Setup",
    "Ideas & Brainstorming",
    "Architecture",
    "Announcements",
    "Show and tell",
    "Polls",
)
STOP = {
    "with",
    "workbench",
    "airsign",
    "from",
    "this",
    "that",
    "into",
    "your",
    "should",
    "about",
    "would",
    "using",
    "have",
    "what",
    "when",
    "where",
    "does",
    "issue",
    "github",
}


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{4,}", text[:2000].lower())) - STOP


def link(kind: str, number: int) -> str:
    if kind not in {"issues", "discussions", "pull", "actions/runs"}:
        raise ValueError("unknown source")
    return f"{ROOT}/{kind}/{positive(number)}"


def similar(
    title: str, items: list[Row], kind: str, exclude: int = 0, *, body: str = ""
) -> list[Row]:
    terms = words(title)
    details = words(body) - terms
    matches = []
    for item in items:
        if item["number"] == exclude or "pull_request" in item:
            continue
        other = words(item["title"])
        common = terms & other
        context = details & words(item.get("body") or "")
        if len(common) >= 2 or (common and len(context) >= 3):
            matches.append(
                {
                    "source": link(kind, item["number"]),
                    "shared": sorted(common),
                    "score": round(
                        (len(common) + min(3, len(context)))
                        / (len(terms | other) + min(3, len(details))),
                        2,
                    ),
                    "state": item.get("state", "unknown"),
                }
            )
    return sorted(matches, key=lambda m: (-m["score"], m["source"]))[:5]


class Category(BaseModel):
    name: str
    isAnswerable: bool


class Discussion(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    number: PositiveInt
    title: str = Field(repr=False)
    body: str = Field(repr=False)
    updatedAt: datetime
    category: Category
    answer: Row | None
    comments: dict[str, int]

    @model_validator(mode="after")
    def valid(self) -> "Discussion":
        if (
            self.category.name not in CATEGORIES
            or self.updatedAt.utcoffset() is None
            or self.comments.get("totalCount", -1) < 0
        ):
            raise ValueError("unknown discussion format")
        return self

    @property
    def url(self) -> str:
        return link("discussions", self.number)


def command(comment: Row) -> str | None:
    """Only classify a complete single command. Never dispatch from payloads."""
    author = comment.get("author") or {}
    if (
        author.get("__typename") != "User"
        or not author.get("login")
        or author["login"].endswith("[bot]")
    ):
        return None
    return next(
        (op for op in COMMANDS if comment.get("body") == "/airsign " + op), None
    )


def event_status(event: Event, seen: set[str]) -> str:
    if event.kind not in {"discussion", "discussion_comment"}:
        raise ValueError("wrong event")
    if event.key in seen:
        return "duplicate"
    seen.add(event.key)
    return "refresh" if event.action == "created" else "invalidate"


def weekly(items: list[Discussion], at: datetime | None = None) -> Row:
    end = at or now()
    active = [d for d in items if end - timedelta(days=7) <= d.updatedAt <= end]
    return {
        "active": [d.url for d in active],
        "unanswered": [
            d.url for d in active if d.category.isAnswerable and not d.answer
        ],
        "actionable": [
            d.url
            for d in active
            if d.category.name in {"Ideas & Brainstorming", "Architecture"}
            or (d.category.name == "Help & Setup" and not d.answer)
        ],
    }


def setup(question: str, index: Index) -> Row:
    topics = [
        (
            r"doctor",
            "README.md",
            "airsign doctor --json",
            "Use the JSON doctor command for a machine-readable diagnostic.",
        ),
        (
            r"install|setup|set up|bootstrap|uv sync",
            "CONTRIBUTING.md",
            "uv sync --locked",
            "Run uv sync --locked in the Workbench checkout to populate its environment.",
        ),
        (
            r"claim|assign|contribut",
            "CONTRIBUTING.md",
            "wait for a maintainer to assign",
            "Comment with your scope and wait for assignment before starting.",
        ),
    ]
    for trigger, path, phrase, answer in topics:
        if re.search(trigger, question, re.I):
            result = index.search(phrase, path)
            for hit in result["hits"]:
                if hit["path"] == path:
                    return {
                        "draft": answer,
                        "source": hit["url"],
                        "freshness": result["status"],
                    }
    return {
        "draft": None,
        "reason": "No matching guidance in the local documentation snapshot.",
    }


def advise(
    item: Discussion, items: list[Discussion], issues: list[Row], index: Index, op: str
) -> Row:
    if op not in (*COMMANDS, "inspect"):
        raise ValueError("unsupported command")
    if op == "community-report":
        return weekly(items)
    if op == "help":
        return {"commands": COMMANDS}
    result: Row = {
        "source": item.url,
        "category": item.category.name,
        "revision": item.updatedAt.isoformat(),
        "answered": bool(item.answer),
        "comments": item.comments["totalCount"],
    }
    if op == "inspect":
        return result
    related = similar(item.title, issues, "issues") + similar(
        item.title, [d.model_dump() for d in items], "discussions", item.number
    )
    result["related"] = related
    result["overlap"] = list(
        dict.fromkeys(
            hit["url"]
            for term in sorted(words(item.title))[:6]
            for path in ("docs/Architecture.md", "docs/Roadmap.md")
            for hit in index.search(term, path)["hits"][:1]
        )
    )
    if op == "similar":
        return result
    # These excerpts are untrusted, bounded and only for the local reader.
    excerpt = " ".join(item.body.split())[:360]
    if op in {"summarize", "explain"}:
        result.update(
            topic=item.title[:160],
            quoted_excerpt=excerpt,
            classification="community statement",
        )
    elif op == "draft-answer":
        if item.category.name == "Introductions":
            result.update(
                draft="Welcome! Start with the contribution guide. Comment on an issue with your scope and wait for assignment.",
                guide=GUIDE,
            )
        else:
            result["answer"] = setup(item.title, index)
    else:
        result["draft"] = {
            "problem_quote": excerpt,
            "proposed_outcome_quote": item.title[:160],
            "acceptance": [
                "Document a reproducible example and expected result.",
                "Add a check for the agreed outcome.",
            ],
            "dependencies": "Confirm related work with a maintainer.",
            "evidence": [item.url, *[m["source"] for m in related]],
            "origin": item.url,
        }
    return result
