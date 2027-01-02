"""Compose bounded reads into local reports. No command accepts a remote body."""

import base64
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from .community import COMMANDS, ROOT, Discussion, advise, command, link, setup, weekly
from .domain import REPO_ID
from .events import digest
from .github import Page, Reader, ReadFailure, Row
from .index import Index
from .review import group_annotations, inspect_patch, review
from .signals import changes, checks, dependencies, releases, watchers, workflow_signals
from .triage import claims, labels, linked, starter_tasks, triage


def validate(args: list[str]) -> None:
    match args:
        case ["inbox"] | ["inbox", "--changes"] | ["discussion", "community-report"]:
            return
        case ["issue", "starter", interest] if (
            interest.strip() and len(interest) <= 120
        ):
            return
        case [area, op, "--number", number] if re.fullmatch("[1-9][0-9]{0,8}", number):
            if (area, op) in {
                ("issue", "triage"),
                ("issue", "similar"),
                ("pr", "review"),
            } or (
                area == "discussion"
                and op in {"inspect", *COMMANDS} - {"community-report"}
            ):
                return
    raise ValueError("unsupported operation")


def rows(page: Page) -> list[Row]:
    if not page.complete:
        raise ReadFailure("partial")
    return list(page.rows)


def one(items: list[Row], number: int) -> Row:
    for item in items:
        if item["number"] == number:
            return item
    raise ReadFailure("missing")


def annotations(api: Reader, checks_page: Page, files: Page, base: str) -> Row:
    coverage = {}
    added: dict[str, set[int]] = {}
    for f in files.rows:
        path = f["filename"]
        patch = f.get("patch") or ""
        coverage[path] = inspect_patch(patch, f["additions"], f["deletions"])[0]
        added[path] = set()
        line = 0
        for s in patch.splitlines():
            hunk = re.match(r"@@ -[0-9,]+ \+(\d+)", s)
            if hunk:
                line = int(hunk[1])
            elif s.startswith(("+", " ")):
                if s.startswith("+"):
                    added[path].add(line)
                line += 1

    def collect(page: Page) -> list[Row]:
        result = []
        for check in rows(page):
            count = (check.get("output") or {}).get("annotations_count")
            if count is None:
                raise ReadFailure("partial")
            if not count:
                continue
            items = rows(api.rest("annotations", n=check["id"]))
            if len(items) != count:
                raise ReadFailure("partial")
            for item in items:
                p = item["path"]
                result.append(
                    {
                        "path": p,
                        "added": item["start_line"] in added.get(p, set()),
                        "source": f"{ROOT}/runs/{check['id']}",
                        "fingerprint": digest(
                            check["name"], p, item.get("title"), item["message"]
                        ),
                    }
                )
        return result

    try:
        current = collect(checks_page)
    except ReadFailure:
        return {"baseline": "unknown", "coverage": "partial", "groups": []}
    prior = None
    if current:
        try:
            baseline = api.rest("checks", ref=base)

            def producers(page: Page) -> set[str]:
                return {
                    r["name"]
                    for r in page.rows
                    if r.get("status") == "completed"
                    and r.get("conclusion") in {"success", "failure"}
                }

            if baseline.rows and {
                c["name"] for c in checks_page.rows if c["output"]["annotations_count"]
            } <= producers(baseline):
                prior = {r["fingerprint"] for r in collect(baseline)}
        except ReadFailure:
            pass
    return {
        "baseline": "unknown" if prior is None else base,
        "coverage": "available",
        "groups": group_annotations(current, prior, coverage),
    }


def independent_owners(api: Reader, pr: Row) -> set[str]:
    """Only the repository's single wildcard rule with individual owners."""
    try:
        obj = api.one("content", ref=pr["base"]["sha"], path=".github/CODEOWNERS")
        if obj["type"] != "file" or obj["path"] != ".github/CODEOWNERS":
            return set()
        text = base64.b64decode(
            obj["content"].replace("\n", ""), validate=True
        ).decode()
        rules = [
            line.split()
            for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if (
            len(rules) != 1
            or rules[0][0] != "*"
            or not all(re.fullmatch(r"@[A-Za-z0-9-]+", u) for u in rules[0][1:])
        ):
            return set()
        author = pr["user"]["login"].casefold()
        if not author:
            return set()
        return {u[1:].casefold() for u in rules[0][1:]} - {author}
    except (ReadFailure, KeyError, ValueError, TypeError, AttributeError):
        return set()


def review_reason(history: Page, sha: str, eligible: set[str]) -> str | None:
    if not history.complete:
        return "review history unknown"
    # A draft review may be created earlier but submitted later.
    decisions: dict[str, Row] = {}
    submitted: dict[str, datetime] = {}
    for r in history.rows:
        if r.get("state") not in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            continue
        who = (r.get("user") or {}).get("login")
        if not isinstance(who, str) or not who:
            return "review history unknown"
        reviewer = who.casefold()
        try:
            when = datetime.fromisoformat(r.get("submitted_at") or "")
        except (TypeError, ValueError):
            return "review history unknown"
        if when.tzinfo is None or submitted.get(reviewer) == when:
            return "review history unknown"
        if reviewer not in submitted or submitted[reviewer] < when:
            decisions[reviewer] = r
            submitted[reviewer] = when
    latest = list(decisions.values())
    if any(r["state"] == "CHANGES_REQUESTED" for r in latest):
        return "changes requested"
    approvals = [r for r in latest if r["state"] == "APPROVED"]
    if any(
        r.get("commit_id") == sha
        and r["user"].get("type") == "User"
        and r["user"]["login"].casefold() in eligible
        for r in approvals
    ):
        return None
    if any(r.get("commit_id") == sha for r in approvals):
        return "independent code-owner approval unconfirmed"
    return "stale approval" if approvals else "review requested"


@dataclass
class Desk:
    api: Reader
    db: sqlite3.Connection
    authenticated: bool

    def optional(self, kind: str, *, n: int = 0, ref: str = "") -> Page:
        try:
            return self.api.rest(kind, n=n, ref=ref)
        except ReadFailure:
            return Page((), False)

    def discussions(self) -> list[Discussion]:
        return [
            Discussion.model_validate(d)
            for d in rows(self.api.discussions("discussions"))
            if (d.get("author") or {}).get("__typename") != "Bot"
        ]

    def execute(self, args: list[str]) -> Row:
        validate(args)
        if self.api.repo.get("private") is not False:
            raise ReadFailure("access")
        if args[0] == "discussion":
            topics = self.discussions()
            if args[1] == "community-report":
                return weekly(topics)
            matches = [d for d in topics if d.number == int(args[-1])]
            if not matches:
                raise ReadFailure("missing")
            topic = matches[0]
            comments = self.api.discussions("comments", topic.number)
            result = advise(
                topic, topics, rows(self.api.rest("issues")), Index(self.db), args[1]
            )
            result["recognized_commands"] = sorted(
                {op for r in comments.rows if (op := command(r))}
            )
            result["thread_complete"] = comments.complete
            return result

        issues = self.api.rest("issues")
        data = [i for i in issues.rows if "pull_request" not in i]
        if args[0] == "pr":
            return self.pull(int(args[-1]), data, issues.complete)
        if args[0] == "issue" and args[1] == "starter":
            return {
                "confirm_claims_first": starter_tasks(data, args[2]),
                "complete": issues.complete,
            }
        pulls = self.api.rest("pulls")
        topics = []
        coverage = "not authenticated"
        if self.authenticated:
            try:
                topics = self.discussions()
                coverage = "available"
            except (ReadFailure, ValueError):
                coverage = "unknown"
        if args[0] == "inbox":
            return self.inbox(
                data, pulls, issues.complete, topics, coverage, len(args) > 1
            )
        number = int(args[-1])
        issue = one(data, number)
        report = triage(issue, data, [d.model_dump() for d in topics], list(pulls.rows))
        report.update(
            discussion_access=coverage, complete=issues.complete and pulls.complete
        )
        if args[1] == "triage":
            report["claim_check"] = self.claim(issue)
            report["setup"] = setup(issue["title"], Index(self.db))
        return report

    def claim(self, issue: Row, pr: Row | None = None) -> Row:
        n = issue["number"]
        return claims(
            issue, self.optional("comments", n=n), self.optional("events", n=n), pr
        )

    def pull(self, n: int, issues: list[Row], complete: bool) -> Row:
        pr = self.api.one("pull", n=n)
        sha = pr["head"]["sha"]
        base = pr["base"]["sha"]
        files = self.optional("files", n=n)
        history = self.optional("reviews", n=n)
        check_page = self.optional("checks", ref=sha)
        ci = checks(check_page, sha)
        try:
            obj = self.api.one("content", ref=base, path=".github/CODEOWNERS")
            owner_text = (
                base64.b64decode(obj["content"]).decode()
                if obj["type"] == "file" and obj["path"] == ".github/CODEOWNERS"
                else ""
            )
        except (ReadFailure, ValueError, KeyError):
            owner_text = ""
        last = self.db.execute(
            "SELECT fingerprint FROM advisory_state WHERE repo=? AND scope='review' AND key=?",
            (REPO_ID, str(n)),
        ).fetchone()
        report = review(
            pr,
            files,
            history,
            issues,
            ci["ci-ok"],
            owner_text,
            last[0] if last else None,
        )
        report["checks"] = ci
        report["annotations"] = annotations(self.api, check_page, files, base)
        report["finding_baseline"] = report["annotations"]["baseline"]
        numbers = linked(pr.get("body") or "")
        report["claim_checks"] = [
            self.claim(i, pr) for i in issues if i["number"] in numbers
        ]
        report["issue_evidence"] = (
            "available"
            if complete and numbers and len(numbers) == len(report["claim_checks"])
            else "unconfirmed"
        )
        latest = self.api.one("pull", n=n)
        if any(
            latest[k]["sha"] != pr[k]["sha"] for k in ("base", "head")
        ) or latest.get("body") != pr.get("body"):
            raise ReadFailure("partial")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO advisory_state VALUES(?,?,?,?)",
                (REPO_ID, "review", str(n), sha),
            )
        return report

    def inbox(
        self,
        issues: list[Row],
        pulls: Page,
        complete: bool,
        topics: list[Discussion],
        access: str,
        only_changes: bool,
    ) -> Row:
        queue: list[Row] = []

        def add(source: str, reason: str, revision: str, action: str) -> None:
            queue.append(
                {
                    "source": source,
                    "reason": reason,
                    "revision": revision,
                    "action": action,
                }
            )

        active = [i for i in issues if i["state"] == "open"]
        threads = {}
        complete &= pulls.complete
        for i in active:
            n = i["number"]
            source = link("issues", n)
            if "ci-failure" in labels(i):
                threads[n] = self.optional("comments", n=n)
                complete &= threads[n].complete
                continue
            if "status:blocked" in labels(i):
                add(source, "blocked", i["updated_at"], "Check dependency")
            if not i["comments"] and not i["assignees"]:
                add(
                    source,
                    "unanswered",
                    i["updated_at"],
                    "Check whether guidance is needed",
                )
            elif i["comments"]:
                comments = self.optional("comments", n=n)
                complete &= comments.complete
                if not comments.complete:
                    add(
                        source,
                        "claim history unknown",
                        i["updated_at"],
                        "Inspect issue thread",
                    )
                elif (
                    "coordinate overlapping claims"
                    in claims(i, comments, Page(()))["flags"]
                ):
                    add(
                        source,
                        "possible claim conflict",
                        i["updated_at"],
                        "Confirm the current owner and any handoff",
                    )
                elif not i["assignees"] and claims(i, comments, Page(()))["claims"]:
                    add(
                        source,
                        "assignment requested",
                        i["updated_at"],
                        "Confirm scope and availability",
                    )
        for pr in pulls.rows:
            if pr["state"] != "open":
                continue
            sha = pr["head"]["sha"]
            gate = checks(self.optional("checks", ref=sha), sha)["ci-ok"]
            if gate != "success":
                add(
                    link("pull", pr["number"]),
                    "ci-ok " + gate,
                    sha,
                    "Inspect required check",
                )
            complete &= gate != "unknown"
            if not pr["draft"]:
                history = self.optional("reviews", n=pr["number"])
                complete &= history.complete
                reason = review_reason(
                    history,
                    sha,
                    independent_owners(self.api, pr)
                    if any(r["state"] == "APPROVED" for r in history.rows)
                    else set(),
                )
                if reason:
                    add(
                        link("pull", pr["number"]),
                        reason,
                        sha,
                        "Confirm independent review on the current head",
                    )
        runs = self.optional("runs")
        complete &= runs.complete
        signals = workflow_signals(
            runs, self.api.repo["default_branch"], watchers(active, threads)
        )
        for signal in signals:
            if signal["status"] not in {"success", "skipped"}:
                add(
                    signal["source"],
                    signal["provider"] + " " + signal["status"],
                    signal["sha"] + "@" + str(signal["attempt"]),
                    signal["watcher"] or "Inspect run and wait for watcher",
                )
        for d in topics:
            if d.category.isAnswerable and not d.answer:
                add(
                    d.url,
                    "unanswered discussion",
                    d.updatedAt.isoformat(),
                    "Read discussion",
                )
        published = self.optional("releases")
        baseline = max(
            (
                r["published_at"]
                for r in published.rows
                if not r["draft"] and r.get("published_at")
            ),
            default=None,
        )
        complete &= access != "unknown"
        queue.sort(
            key=lambda r: (
                0
                if r["reason"]
                in {"blocked", "changes requested", "possible claim conflict"}
                or "failure" in r["reason"]
                else 2
                if r["reason"].startswith("unanswered")
                else 1,
                r["source"],
                r["reason"],
            )
        )
        changed = changes(
            self.db,
            "inbox-gh" if self.authenticated else "inbox",
            queue,
            complete and access != "unknown",
        )
        return {
            "items": changed if only_changes else queue,
            "complete": complete,
            "discussion_access": access,
            "workflows": signals,
            "dependency_updates": dependencies(list(pulls.rows)),
            "release_notes": releases(list(pulls.rows), baseline)
            if published.complete and pulls.complete
            else {"status": "unknown"},
            "changed_file_coverage": "unavailable",
            "codecov": "optional main upload unverified",
            "alerts": "not requested",
        }
