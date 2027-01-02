from airsign_bot.github import Page, Row
from airsign_bot.review import group_annotations, review

PR: Row = {
    "number": 4,
    "body": "Refs #3",
    "base": {"ref": "main", "sha": "a" * 40},
    "head": {"sha": "b" * 40},
    "changed_files": 1,
}
FILE: Row = {
    "filename": "runtime/demo.py",
    "patch": "@@ -1 +1 @@\n-a\n+subprocess.run([])",
    "additions": 1,
    "deletions": 1,
}


def test_review() -> None:
    reviews = Page(
        (
            {"id": 4, "state": "APPROVED"},
            {"id": 5, "state": "CHANGES_REQUESTED", "commit_id": "b" * 40},
        )
    )
    report = review(
        PR,
        Page((FILE,)),
        reviews,
        [{"number": 3, "body": "- [ ] Make a test pass"}],
        "success",
        "* @owner",
        "a" * 40,
    )
    assert report["owners"] == ["@owner"]
    findings = report["perspectives"]
    assert (
        len(findings) == 7
        and findings["security"]
        and findings["tests"]
        and findings["documentation"]
    )
    assert len(findings["maintainer"]) == 3
    assert findings["correctness"][0]["source"].endswith("issues/3")
    assert report["reviews"][0]["stale"] and not report["reviews"][1]["stale"]
    partial = review(
        PR, Page(({**FILE, "patch": None},)), Page((), False), [], "unknown", ""
    )
    assert partial["coverage"] == "partial" and partial["owners"] == ["unknown"]
    safe = review(
        PR,
        Page(({**FILE, "filename": "docs/guide.md", "patch": "@@\n-a\n+hello"},)),
        Page(()),
        [],
        "success",
        "",
    )
    assert not safe["perspectives"]["security"]
    workflow = review(
        PR,
        Page(({**FILE, "filename": ".github/workflows/ci.yml"},)),
        Page(()),
        [],
        "failure",
        "* @owner",
    )
    assert workflow["perspectives"]["workflow"]


def test_annotations() -> None:
    row: Row = {"fingerprint": "f", "source": "s", "path": "x", "added": True}
    for prior, expected in (
        (None, "unknown"),
        ({"f"}, "inherited"),
        (set(), "added line"),
    ):
        assert group_annotations([row, {**row, "source": "q"}], prior, {"x": True}) == [
            {"group": expected, "evidence": ["s", "q"]}
        ]
