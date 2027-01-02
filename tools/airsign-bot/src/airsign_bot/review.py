"""Local patch analysis. Treat every byte of a PR as untrusted data."""

import re
from functools import lru_cache

from .community import ROOT, link
from .events import SHA, digest, positive
from .github import Page, Row
from .triage import criteria, linked

VIEWS = (
    "correctness",
    "security",
    "architecture",
    "tests",
    "documentation",
    "workflow",
    "maintainer",
)


def component(path: str) -> str:
    if path.startswith(".github/") or path.endswith(("uv.lock", "pyproject.toml")):
        return "workflow"
    if path.endswith(".md"):
        return "documentation"
    if "tests/" in path or path.split("/")[-1].startswith("test_"):
        return "tests"
    if path.startswith("tools/airsign-bot/"):
        return "tooling"
    return path.split("/")[0] if "/" in path else "root"


@lru_cache(maxsize=256)
def inspect_patch(patch: str, added: int, removed: int) -> tuple[bool, bool, bool]:
    """Reuse identical diffs across revisions in one process. Never persist patches."""
    lines = patch.splitlines()
    plus = [s[1:].strip() for s in lines if s.startswith("+")]
    minus = [s for s in lines if s.startswith("-")]
    complete = bool(
        lines
        and lines[0].startswith("@@")
        and len(plus) == added
        and len(minus) == removed
    )
    checks = any(
        re.search(r"\bassert\b|\bassert[A-Z]|pytest\.raises", line)
        and not line.startswith("#")
        and line not in {"assert True", "assert 1"}
        for line in plus
    )
    risk = any(
        re.search(r"\b(?:subprocess|shell|permissions|secrets|sudo|eval|exec)\b", line)
        for line in plus
    )
    return complete, checks, risk


def group_annotations(
    annotations: list[Row], prior: set[str] | None, files: dict[str, bool]
) -> list[Row]:
    grouped: dict[str, Row] = {}
    for item in annotations:
        key = item["fingerprint"]
        if prior is None or not files.get(item["path"]):
            group = "unknown"
        elif key in prior:
            group = "inherited"
        else:
            group = "added line" if item["added"] else "elsewhere in changed file"
        row = grouped.setdefault(key, {"group": group, "evidence": []})
        if item["source"] not in row["evidence"]:
            row["evidence"].append(item["source"])
    return list(grouped.values())


def review(
    pr: Row,
    files: Page,
    reviews: Page,
    issues: list[Row],
    gate: str,
    owners: str,
    previous_sha: str | None = None,
) -> Row:
    head, base = pr["head"]["sha"], pr["base"]["sha"]
    if not SHA.fullmatch(head) or not SHA.fullmatch(base):
        raise ValueError("invalid ref")
    url = link("pull", pr["number"])
    result: dict[str, list[Row]] = {v: [] for v in VIEWS}

    def note(view: str, level: str, text: str, evidence: str = url) -> None:
        row = {"confidence": level, "message": text, "source": evidence}
        if row not in result[view]:
            result[view].append(row)

    complete = files.complete and len(files.rows) == pr["changed_files"]
    mapping = []
    has_checks = False
    paths = set()
    for f in files.rows:
        path = f["filename"]
        paths.add(path)
        area = component(path)
        ok, checks, risk = inspect_patch(
            f.get("patch") or "", f["additions"], f["deletions"]
        )
        complete &= ok
        has_checks |= area == "tests" and checks
        if path == "CHANGELOG.md" and "+### Added" in (f.get("patch") or ""):
            note(
                "documentation",
                "question",
                "Check whether the existing Unreleased section already has an Added heading.",
                url + "/files",
            )
        mapping.append(
            {"path": path, "component": area, "patch": "available" if ok else "partial"}
        )
        if risk or re.search(r"permission|approval|sandbox|policy|auth", path, re.I):
            note(
                "security",
                "question",
                "Verify privilege boundaries and refusal tests.",
                url + "/files",
            )
        if area == "workflow":
            note(
                "workflow",
                "question",
                "Verify permissions, pins and dependency integrity.",
                url + "/files",
            )
    if not complete:
        note(
            "correctness",
            "question",
            "Incomplete diff. Check full files before drawing conclusions.",
            url + "/files",
        )
    if any(component(p) in {"runtime", "tooling", "phase0"} for p in paths):
        note(
            "architecture",
            "question",
            "Check compatibility with existing CLI and stored records.",
            url + "/files",
        )
        if not has_checks:
            note(
                "tests",
                "likely" if complete else "question",
                "No substantive new assertion detected. Confirm regression coverage.",
                url + "/files",
            )
        if "CHANGELOG.md" not in paths:
            note(
                "documentation",
                "suggestion",
                "Check whether the change needs a changelog entry.",
                url + "/files",
            )
    for n in linked(pr.get("body") or ""):
        issue = next((i for i in issues if i["number"] == n), None)
        if issue:
            for item in criteria(issue.get("body") or ""):
                note("correctness", "question", item[:200], link("issues", n))
    if not result["correctness"]:
        note("correctness", "question", "Confirm expected behaviour against the issue.")
    verdicts = [
        {
            "state": r["state"],
            "source": url + "#pullrequestreview-" + str(positive(r["id"])),
            "stale": r.get("commit_id") != head,
        }
        for r in reviews.rows
    ]
    if not reviews.complete:
        note("maintainer", "question", "Review history incomplete.")
    if {"APPROVED", "CHANGES_REQUESTED"} <= {r["state"] for r in verdicts}:
        note(
            "maintainer",
            "question",
            "Reviewers recorded different decisions. Check the latest positions.",
        )
    if previous_sha and previous_sha != head:
        note(
            "maintainer",
            "verified",
            "Previous findings refer to an older commit. Review this revision.",
        )
    note(
        "maintainer",
        "verified" if gate != "unknown" else "question",
        "ci-ok observation only: " + gate,
        url + "/checks",
    )
    # The Workbench file currently uses a single wildcard. Fail closed on new grammar.
    rules = [
        s.split()
        for s in owners.splitlines()
        if s.strip() and not s.lstrip().startswith("#")
    ]
    owner = rules[0][1:] if len(rules) == 1 and rules[0][:1] == ["*"] else []
    return {
        "draft": True,
        "head": head,
        "base": base,
        "target": pr["base"]["ref"],
        "comparison": f"{ROOT}/compare/{base}...{head}",
        "coverage": "complete patches" if complete else "partial",
        "finding_baseline": "unknown",
        "files": mapping,
        "owners": owner or ["unknown"],
        "owner_source": f"{ROOT}/blob/{base}/.github/CODEOWNERS",
        "reviews": verdicts,
        "perspectives": result,
        "revision_key": digest(base, head),
    }
