import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from airsign_bot.cli import run
from airsign_bot.domain import REPO, REPO_ID
from airsign_bot.github import Page, Reader, ReadFailure, Response, Row
from airsign_bot.maintainer import Desk, annotations
from airsign_bot.storage import open_cache

SHA = "b" * 40
USER = {"login": "person", "type": "User"}
ISSUE: Row = {
    "number": 1,
    "title": "documentation search",
    "body": "- [ ] document setup",
    "state": "open",
    "assignees": [],
    "comments": 1,
    "labels": [],
    "created_at": "2026-01-01",
    "updated_at": "2026-01-02",
}
PR: Row = {
    "number": 2,
    "body": "Closes #1",
    "user": USER,
    "state": "open",
    "draft": False,
    "base": {"ref": "main", "sha": "a" * 40},
    "head": {"sha": SHA},
    "changed_files": 1,
    "created_at": "2026-01-04",
}
CHECK: Row = {
    "output": {"annotations_count": 1},
    "name": "ci-ok",
    "id": 4,
    "app": {"slug": "github-actions"},
    "head_sha": SHA,
    "status": "completed",
    "conclusion": "failure",
}
FILE = {
    "filename": "runtime/t.py",
    "patch": "@@ -0,0 +1 @@\n+example",
    "additions": 1,
    "deletions": 0,
}


class Fixture:
    def __init__(self) -> None:
        self.unavailable = False
        self.partial = False

    def __call__(self, path: str, query: Row | None) -> Response:
        p = path.split("?")[0]
        if query:
            if self.unavailable:
                return Response(403, None)
            discussion = {
                "number": 1,
                "id": "d",
                "title": "Workflow ideas",
                "body": "untrusted",
                "updatedAt": "2026-01-01T00:00:00Z",
                "category": {"name": "Architecture", "isAnswerable": False},
                "answer": None,
                "comments": {"totalCount": 0},
            }
            comments = {"nodes": [], "pageInfo": {"hasNextPage": False}}
            repo = {
                "nameWithOwner": REPO,
                "databaseId": REPO_ID,
                "discussions": {**comments, "nodes": [discussion]},
                "discussion": {"comments": comments},
            }
            return Response(200, {"data": {"repository": repo}})
        if p.endswith("/check-runs"):
            return Response(
                200,
                {
                    "check_runs": [CHECK]
                    if SHA in p
                    else [{**CHECK, "output": {"annotations_count": 0}}]
                },
            )
        if self.partial and p in {"/issues/1/comments", "/releases"}:
            return Response(403, None)
        data: Row = {
            "": {
                "full_name": REPO,
                "id": REPO_ID,
                "default_branch": "main",
                "private": False,
            },
            "/issues": [
                ISSUE,
                {
                    **ISSUE,
                    "number": 5,
                    "comments": 0,
                    "labels": [{"name": "status:blocked"}],
                },
                {**ISSUE, "number": 6, "labels": [{"name": "ci-failure"}]},
            ],
            "/pulls": [PR],
            "/pulls/2": PR,
            "/pulls/2/files": [FILE],
            "/pulls/2/reviews": [],
            "/issues/1/comments": [
                {
                    "id": 17,
                    "user": USER,
                    "body": "claiming scope docs/",
                    "created_at": "2026-01-02",
                }
            ],
            "/issues/6/comments": [],
            "/issues/1/events": [],
            "/actions/runs": {
                "workflow_runs": [
                    {
                        "name": "CI",
                        "head_branch": "main",
                        "run_number": 1,
                        "id": 14,
                        "run_attempt": 2,
                        "head_sha": SHA,
                        "event": "push",
                        "status": "completed",
                        "conclusion": "failure",
                    }
                ]
            },
            "/contents/.github/CODEOWNERS": {
                "type": "file",
                "path": ".github/CODEOWNERS",
                "content": base64.b64encode(b"* @owner").decode(),
            },
            "/check-runs/4/annotations": [
                {"path": "runtime/t.py", "start_line": 1, "message": "test"}
            ],
            "/releases": [],
        }
        return Response(200, data[p])


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


def test_reports() -> None:
    fixture = Fixture()
    api = Reader(fixture)
    with open_cache() as cache:
        desk = Desk(api, cache._db, True)
        for op in ("inspect", "summarize", "draft-answer", "draft-issue"):
            assert desk.execute(["discussion", op, "--number", "1"])["thread_complete"]
        assert "active" in desk.execute(["discussion", "community-report"])
        pr = desk.execute(["pr", "review", "--number", "2"])
        assert pr["claim_checks"] and pr["owners"] == ["@owner"]
        assert pr["annotations"]["groups"][0]["group"] == "added line"
        assert desk.execute(["issue", "triage", "--number", "1"])["claim_check"][
            "claims"
        ]
        assert "confirm_claims_first" in desk.execute(["issue", "starter", "docs"])
        inbox = desk.execute(["inbox"])
        assert inbox["complete"] and "assignment requested" in {
            i["reason"] for i in inbox["items"]
        }
        assert not desk.execute(["inbox", "--changes"])["items"]
        fixture.unavailable = True
        fixture.partial = True
        report = desk.execute(["inbox"])
        assert not report["complete"] and report["discussion_access"] == "unknown"
        assert report["release_notes"]["status"] == "unknown"
        with pytest.raises(ReadFailure):
            desk.execute(["discussion", "inspect", "--number", "1"])
        assert (
            annotations(api, Page((), False), Page(()), "a" * 40)["coverage"]
            == "partial"
        )


def test_output_boundary(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("airsign_bot.cli.GitHub") as factory:
        for args in (
            ["discussion", "publish", "--number", "1"],
            ["pr", "merge", "--number", "2"],
            ["issue", "triage", "--number", "0"],
        ):
            assert run(args, {}) == 2
        assert run(["inbox"], {"GITHUB_ACTIONS": "true"}) == 2
        factory.assert_not_called()
        factory.local.assert_not_called()
        factory.local.return_value = Fixture()
        assert run(["inbox", "--gh"], {}) == 0
        output = capsys.readouterr().out
        assert json.loads(output)["items"] and "untrusted" not in output
        factory.local.side_effect = ReadFailure("access")
        assert run(["discussion", "community-report"], {}) == 1
        assert "access" in capsys.readouterr().err


def test_review_freshness() -> None:
    from airsign_bot.maintainer import review_reason

    old = {
        "id": 3,
        "user": USER,
        "state": "APPROVED",
        "submitted_at": "2026-01-01T00:00:00Z",
        "commit_id": "d" * 40,
    }
    assert review_reason(Page((old,)), SHA, {"person"}) == "stale approval"
    current = {**old, "id": 5, "submitted_at": "2026-01-02T00:00:00Z", "commit_id": SHA}
    assert review_reason(Page((current, old)), SHA, {"person"}) is None
    for change in (
        {"submitted_at": None},
        {"user": None},
        {"submitted_at": current["submitted_at"]},
    ):
        assert (
            review_reason(Page((current, {**old, **change})), SHA, {"person"})
            == "review history unknown"
        )
    assert (
        review_reason(Page((current,), False), SHA, {"person"})
        == "review history unknown"
    )
    assert (
        review_reason(
            Page(
                (
                    current,
                    {
                        **old,
                        "id": 1,
                        "submitted_at": "2026-01-03T00:00:00Z",
                        "state": "CHANGES_REQUESTED",
                    },
                )
            ),
            SHA,
            {"person"},
        )
        == "changes requested"
    )


def test_independent_owner_required() -> None:
    from airsign_bot.maintainer import independent_owners, review_reason

    api = Reader(Fixture())
    owners = independent_owners(api, PR)
    assert owners == {"owner"}
    assert not independent_owners(api, {**PR, "user": {"login": "Owner"}})

    def reason(login: str, kind: str = "User") -> str | None:
        return review_reason(
            Page(
                (
                    {
                        "id": 3,
                        "state": "APPROVED",
                        "submitted_at": "2026-01-01T00:00:00Z",
                        "commit_id": SHA,
                        "user": {"type": kind, "login": login},
                    },
                )
            ),
            SHA,
            owners,
        )

    assert reason("Owner") is None
    assert reason("outside") and reason("person") and reason("owner", "Bot")
