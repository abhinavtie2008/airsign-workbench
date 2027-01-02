"""Advisory triage. Missing or ambiguous evidence needs human confirmation."""

import re
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .community import GUIDE, link, similar, words
from .events import positive
from .github import Page, Row

COMPONENTS = {
    "documentation": {"docs", "documentation", "readme", "guide"},
    "tooling": {"workflow", "workflows", "dependabot", "bot", "ci", "tooling"},
    "runtime": {"sandbox", "daemon", "runtime", "permissions", "doctor", "approval"},
    "trials": {"fixture", "trial", "trials", "experiment", "phase0"},
}


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    component: Literal["documentation", "tooling", "runtime", "trials", "unknown"]
    label: Literal["documentation", "bug", "enhancement", "needs clarification"]
    issue: int = Field(gt=0)


class Advisor(Protocol):
    def suggest(self, number: int, terms: tuple[str, ...]) -> Row: ...


def labels(issue: Row) -> set[str]:
    return {x["name"] for x in issue["labels"]}


def suggest(issue: Row, advisor: Advisor | None = None) -> Suggestion:
    number = positive(issue["number"])
    terms = words(issue["title"]) | set(
        re.findall(r"\b(?:ci|bot)\b", issue["title"].lower())
    )
    if advisor:
        result = Suggestion.model_validate(
            advisor.suggest(number, tuple(sorted(terms)))
        )
        if result.issue != number:
            raise ValueError("wrong recommendation source")
        return result
    component = next(
        (name for name, tokens in COMPONENTS.items() if terms & tokens), "unknown"
    )
    label = (
        "bug"
        if terms & {"fails", "failure", "crash", "broken", "regression"}
        else "documentation"
        if component == "documentation"
        else "enhancement"
    )
    return Suggestion.model_validate(
        {"issue": number, "label": label, "component": component}
    )


def linked(body: str) -> list[int]:
    return sorted(
        {
            int(n)
            for n in re.findall(
                r"(?i)\b(?:refs?|close[sd]?|fix(?:es|ed)?|resolve[sd]?)\s+#([1-9]\d{0,8})\b",
                body,
            )
        }
    )


def criteria(body: str) -> list[str]:
    """Prefer task-template sections, retaining checkbox fallback for older issues."""
    chosen: list[str] = []
    fallback: list[str] = []
    found = False
    depth = 0
    fence = ""
    for line in body.splitlines():
        line = line.strip()
        if fence:
            if line.startswith(fence):
                fence = ""
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
            continue
        if line.startswith(">"):
            continue
        heading = re.match(r"^(#{1,6})\s+", line)
        if heading:
            level = len(heading[1])
            if depth and level > depth:
                continue
            inside = line.lstrip("# ").rstrip(":").casefold() in {
                "acceptance",
                "acceptance criteria",
                "done when",
                "definition of done",
            }
            depth = level if inside else 0
            found |= inside
            continue
        check = re.match(r"^[-*+]\s+\[[ xX]\]\s+(.+)", line)
        if check:
            fallback.append(check[1])
        if depth:
            item = check or re.match(r"^(?:[-*+]|\d+[.)])\s+(.+)", line)
            if item:
                chosen.append(item[1])
    return chosen if found else fallback


def claim_intent(body: str) -> str:
    text = body.strip().casefold().replace("\u2019", "'")
    if re.match(
        r"^(?:/airsign\s+)?(?:unclaim|(?:i'm |i am )?stepping down|releasing my claim|handing off)\b",
        text,
    ):
        return "release"
    if re.match(
        r"^(?:/airsign\s+claim|claiming|i claim|i(?:'d like to| would like to|'ll| will| want to| can) (?:work on|take|claim)|can i work on this|(?:please )?assign me)\b",
        text,
    ):
        return "claim"
    if re.search(
        r"\b(?:do not|don't|never|cannot|can't|not)\s+(?:please\s+)?assign\b", text
    ):
        return ""
    if text.startswith(("i ", "i'm ", "i'd ", "hello", "hi ")) and re.search(
        r"\bassign (?:this (?:issue )?to )?me\b", text
    ):
        return "claim"
    return ""


def claims(issue: Row, comments: Page, events: Page, pr: Row | None = None) -> Row:
    url = link("issues", issue["number"])
    owners = {a["login"] for a in issue["assignees"]}
    flags = set()
    active: dict[str, Row] = {}
    if not comments.complete or not events.complete:
        flags.add("incomplete history")
    for c in sorted(comments.rows, key=lambda c: c["created_at"]):
        if (c.get("user") or {}).get("type") != "User":
            continue
        who = c["user"]["login"]
        body = c.get("body") or ""
        intent = claim_intent(body)
        if intent == "release":
            active.pop(who, None)
        elif intent == "claim":
            active.setdefault(who, c)
    if len(owners) > 1 or len(active.keys() | owners) > 1:
        flags.add("coordinate overlapping claims")
    if active and not owners:
        flags.add("assignment requested")
    if owners - active.keys():
        flags.add("confirm claim with maintainer")
    if pr:
        if issue["number"] not in linked(pr.get("body") or ""):
            flags.add("missing issue link")
        if datetime.fromisoformat(pr["created_at"]) <= datetime.fromisoformat(
            issue["created_at"]
        ):
            flags.add("issue first order unconfirmed")
        if pr["user"]["login"] not in owners:
            flags.add("confirm PR author assignment")
    links = []
    for who, c in active.items():
        permalink = f"{url}#issuecomment-{positive(c['id'])}"
        links.append(permalink)
        if not re.search(
            r"(?i)\b(?:files?|paths?|scope)\b|[\w-]+/|\.(?:py|md|yml)\b", c["body"]
        ):
            flags.add("scope or files unclear")
        if who not in owners:
            continue
        history = [
            e
            for e in events.rows
            if e["event"] in {"assigned", "unassigned"}
            and (e.get("assignee") or {}).get("login") == who
        ]
        latest = max(history, key=lambda e: (e["created_at"], e["id"]), default=None)
        if not latest or latest["event"] != "assigned":
            flags.add("assignment history unknown")
        else:
            assigned = datetime.fromisoformat(latest["created_at"])
            if datetime.fromisoformat(c["created_at"]) >= assigned:
                flags.add("claim order unconfirmed")
            if pr and assigned >= datetime.fromisoformat(pr["created_at"]):
                flags.add("PR precedes confirmed assignment")
        if (
            pr
            and pr["user"]["login"] == who
            and not re.search(re.escape(permalink) + r"(?!\d)", pr.get("body") or "")
        ):
            flags.add("missing claim permalink")
    return {"source": url, "claims": links, "flags": sorted(flags), "policy": GUIDE}


def triage(
    issue: Row, all_issues: list[Row], discussions: list[Row], prs: list[Row]
) -> Row:
    body = issue.get("body") or ""
    number = issue["number"]
    missing = []
    if not re.search(
        r"(?i)goal|problem|outcome|what happened|question to investigate", body
    ):
        missing.append("problem or goal")
    if not criteria(body) and not re.search(
        r"(?i)(?:expected behaviour|done when|acceptance criteria)\s+\S.{12}", body
    ):
        missing.append("testable acceptance")
    related = similar(issue["title"], all_issues, "issues", number, body=body)
    claimed = {
        link("issues", i["number"])
        for i in all_issues
        if i.get("assignees") and i["state"] == "open"
    }
    dependencies = {
        int(n)
        for n in re.findall(
            r"(?i)(?:depends on|blocked by|requires)\s+#([1-9]\d{0,8})", body
        )
    }
    return {
        "source": link("issues", number),
        "missing": missing,
        "suggestion": suggest(issue).model_dump(),
        "possible_duplicates": related,
        "overlap": [x["source"] for x in related if x["source"] in claimed],
        "dependencies": [link("issues", n) for n in sorted(dependencies)],
        "pulls": [
            link("pull", pr["number"])
            for pr in prs
            if number in linked(pr.get("body") or "")
        ],
        "discussions": similar(issue["title"], discussions, "discussions"),
        "welcome_draft": f"Thanks for offering to help. Please describe the scope and files on this issue, then wait for assignment. {GUIDE}",
    }


def starter_tasks(issues: list[Row], interest: str) -> list[str]:
    return [
        link("issues", i["number"])
        for i in issues
        if i["state"] == "open"
        and not i["assignees"]
        and "good first issue" in labels(i)
        and not labels(i) & {"status:blocked", "status:in-progress"}
        and words(interest) & words(i["title"])
    ]
