from pathlib import Path

import pytest

from airsign_bot.community import link
from airsign_bot.github import Page, Row
from airsign_bot.signals import (
    changes,
    checks,
    dependencies,
    findings,
    releases,
    status,
    watchers,
    workflow_signals,
)
from airsign_bot.storage import open_cache

SHA = "b" * 40
RUN: Row = {
    "id": 1,
    "status": "completed",
    "name": "CI",
    "event": "push",
    "head_sha": SHA,
    "head_branch": "main",
    "run_number": 3,
    "run_attempt": 1,
    "conclusion": "success",
}


def test_gate() -> None:
    check = {**RUN, "name": "ci-ok", "app": {"slug": "github-actions"}}
    assert checks(Page((check,)), SHA)["ci-ok"] == "success"
    for page in (
        Page((check,), False),
        Page((check, check)),
        Page(({**check, "app": {}},)),
    ):
        assert checks(page, SHA)["ci-ok"] == "unknown"
    assert checks(Page((check,)), "a" * 40)["ci-ok"] == "unknown"
    assert status({}) == "unknown"
    for state in ("cancelled", "skipped", "timed_out", "failure"):
        assert status({**RUN, "conclusion": state}) == state


def test_late_watcher_and_signals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    issue: Row = {"number": 4, "labels": [{"name": "ci-failure"}], "state": "open"}
    retry = {**RUN, "run_attempt": 2, "conclusion": "failure"}
    page = Page((retry, RUN, {**RUN, "name": "OSV lockfile scan"}))
    before = workflow_signals(page, "main", {})
    assert before[0]["status"] == "failure" and "text" in before[1]["provider"]
    comment = {
        "body": link("actions/runs", 1) + " (`bbbbbbb`)",
        "user": {"login": "github-actions[bot]"},
    }
    refs = watchers([issue], {4: Page((comment,))})
    after = workflow_signals(page, "main", refs)
    assert after[0]["watcher"] == link("issues", 4)
    with open_cache() as c:
        first = {"reason": "CI", **before[0]}
        late = {"reason": "CI", **after[0]}
        assert changes(c._db, "main", [first, first], True) == [first]
        assert changes(c._db, "main", [], False) == []
        assert not changes(c._db, "main", [first], True)
        assert changes(c._db, "main", [late], True) == [late]
        changes(c._db, "main", [], True)
        assert changes(c._db, "main", [late], True) == [late]


def test_optional() -> None:
    row = {
        "provider": "osv",
        "advisory": "1",
        "source": "log",
        "package": "x",
        "version": "1",
        "path": "a",
    }
    assert (
        len(findings([row, row, {**row, "provider": "pip-audit"}])[0]["sources"]) == 2
    )
    assert not releases([], None)["merged"]
    pr = {
        "number": 2,
        "merged_at": "2026-01-02",
        "state": "open",
        "user": {"login": "renovate[bot]"},
        "head": {"ref": "demo"},
    }
    assert releases([pr], "2026-01-01")["merged"]
    assert dependencies([pr]) == {"demo": [link("pull", 2)]}
