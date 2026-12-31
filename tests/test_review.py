import os
from pathlib import Path
from unittest.mock import patch

import pytest
from airsign.cli import app
from airsign.contracts import Limits, Mandate, Scope, Session
from airsign.receipts import Completion, complete, replay
from airsign.registry import registry
from airsign.review import LIMIT, review_patch
from airsign.workspace_cli import database_path
from typer.testing import CliRunner

OWNER = f"uid:{os.getuid()}"
NAME = "file.txt"
OLD = b"old\n"


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Session:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tmp_path / "project"
    root.mkdir()
    (root / NAME).write_bytes(OLD)
    (root / "read-only").write_bytes(OLD)
    mandate = Mandate(
        objective="Review",
        scope=Scope(read=(NAME, "read-only"), edit_with_review=(NAME,)),
        limits=Limits(max_actions=2, max_seconds=60),
        success_criteria=("unchanged",),
    )
    with registry(database_path(), root, OWNER, register=True) as store:
        return store.start("fixture", "test", mandate)


def args(root: Path, session: Session) -> list[str]:
    return [
        "session",
        "review",
        str(session.binding.session_id),
        NAME,
        "--root",
        str(root),
        "--expected-revision",
        "1",
    ]


def test_preview(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    result = CliRunner().invoke(app, args(root, session), input=b"old\nnew\x1b[31m")
    assert result.exit_code == 0, result.output
    assert '+"new\\u001b[31m"' in result.stdout and "\x1b" not in result.stdout
    assert (root / NAME).read_bytes() == OLD
    with registry(database_path(), root, OWNER) as store:
        last = replay(store, session.binding.session_id)[-1]
        assert (
            isinstance(last, Completion)
            and last.result == "skipped"
            and last.review is None
        )


@pytest.mark.parametrize("answer", ["match", "reject", "approve 000000000000", ""])
def test_one_use(tmp_path: Path, session: Session, answer: str) -> None:
    root = tmp_path / "project"
    sid = session.binding.session_id

    def respond(message: str) -> str:
        assert '-"old\\n"' in message and '+"old"' in message
        return (
            message.split("Type ")[-1].split(" or reject")[0]
            if answer == "match"
            else answer
        )

    with patch("airsign.workspace_cli._terminal", side_effect=respond) as prompt:
        command = [*args(root, session), "--decide"]
        result = CliRunner().invoke(app, command, input=b"old")
        assert result.exit_code == (0 if answer == "match" else 1), result.output
        assert CliRunner().invoke(app, command, input=b"other").exit_code != 0
        prompt.assert_called_once()
    with registry(database_path(), root, OWNER) as store:
        events = replay(store, sid)
        last = events[-1]
        assert len(events) == 4 and isinstance(last, Completion) and last.review
        assert last.review.choice == ("approved" if answer == "match" else "rejected")
        assert b"old" not in last.model_dump_json().encode()
        with pytest.raises(ValueError):
            complete(store, sid, last.action_id, "skipped", review=last.review)
    assert (root / NAME).read_bytes() == OLD


@pytest.mark.parametrize("failure", ["source", "revision", "terminal", "intervening"])
def test_invalidated_review(tmp_path: Path, session: Session, failure: str) -> None:
    root = tmp_path / "project"
    sid = session.binding.session_id

    def interrupt(message: str) -> str:
        if failure == "source":
            (root / NAME).write_bytes(b"other")
        elif failure == "terminal":
            raise OSError("offline")
        else:
            with registry(database_path(), root, OWNER) as store:
                if failure == "revision":
                    store.revise(sid, session.binding, session.mandate)
                else:
                    complete(store, sid, replay(store, sid)[-1].action_id, "skipped")
        return message.split("Type ")[-1].split(" or reject")[0]

    with pytest.raises((ValueError, OSError)):
        review_patch(
            session, database_path(), root, NAME, b"new", pytest.fail, interrupt
        )
    with registry(database_path(), root, OWNER) as store:
        assert all(
            not e.review for e in replay(store, sid) if isinstance(e, Completion)
        )
    assert not list(database_path().parent.glob("airsign-copy-*"))


@pytest.mark.parametrize(
    "data", [OLD, b"\x00", b"\xff", b"x" * (LIMIT + 1), b"\n" * 2001]
)
def test_invalid_input(tmp_path: Path, session: Session, data: bytes) -> None:
    with pytest.raises(ValueError):
        review_patch(
            session, database_path(), tmp_path / "project", NAME, data, pytest.fail
        )


def test_no_edit_grant(tmp_path: Path, session: Session) -> None:
    with pytest.raises(PermissionError):
        review_patch(
            session,
            database_path(),
            tmp_path / "project",
            "read-only",
            b"new",
            pytest.fail,
        )
