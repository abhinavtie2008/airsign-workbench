"""Disposable controller checks. No provider credentials or real repositories."""

import os
from contextlib import AbstractContextManager
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pytest
from airsign import scratch
from airsign.contracts import Limits, Mandate, Scope, Session
from airsign.receipts import Completion, Proposal, replay
from airsign.registry import registry

OWNER = f"uid:{os.getuid()}"
NAME = "src/sample.txt"
DATA = b"synthetic working data"


@pytest.fixture
def session(tmp_path: Path) -> Session:
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / NAME).write_bytes(DATA)
    (root / "second").write_bytes(b"two")
    (root / "excluded").write_bytes(b"excluded")
    mandate = Mandate(
        objective="Exercise one read",
        scope=Scope(
            read=(NAME, "second", "third", ".env", ".git/config"),
            edit_with_review=("edit-only",),
            exclude=("excluded",),
        ),
        limits=Limits(max_actions=2, max_seconds=60),
        success_criteria=("unchanged",),
    )
    with registry(tmp_path / "db", root, OWNER, register=True) as store:
        return store.start("fixture", "controller", mandate)


def history(tmp_path: Path, session: Session) -> list[Proposal | Completion]:
    with registry(tmp_path / "db", tmp_path / "project", OWNER) as store:
        return replay(store, session.binding.session_id)


def test_independent_file_and_cleanup(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    with scratch.project_file(session, tmp_path / "db", root, NAME) as copy:
        target = copy.directory / NAME
        assert copy.binding == session.binding
        assert copy.original_sha256 == sha256(DATA).hexdigest()
        assert set(copy.directory.rglob("*")) == {target, target.parent}
        assert copy.directory.stat().st_mode & 0o077 == 0
        assert target.read_bytes() == DATA
        assert not target.samefile(root / NAME)
        target.write_bytes(b"changed")
        assert (root / NAME).read_bytes() == DATA
        first, last = history(tmp_path, session)
        assert isinstance(first, Proposal) and first.outcome == "allow"
        assert isinstance(last, Completion) and last.result == "succeeded"
        assert first.action_id == last.action_id == copy.action_id
        # The mandate stores its scope. Only the receipt rows omit paths.
        with registry(tmp_path / "db", root, OWNER) as store:
            rows = store.db.execute("SELECT record FROM receipts").fetchall()
            assert len(rows) == 2 and all(NAME not in row[0] for row in rows)
        assert DATA not in (tmp_path / "db").read_bytes()
    assert not copy.directory.exists()
    with (
        pytest.raises(OSError),
        scratch.project_file(session, tmp_path / "db", root, NAME),
    ):
        pytest.fail("replayed a used session")


@pytest.mark.parametrize(
    "path",
    [
        "excluded",
        "unlisted",
        "edit-only",
        "../outside",
        "/absolute",
        ".git/config",
        ".env",
    ],
)
def test_policy_refusal_before_source_access(
    tmp_path: Path, session: Session, path: str
) -> None:
    root = tmp_path / "project"
    with (
        patch.object(scratch, "_source", side_effect=AssertionError),
        pytest.raises(PermissionError),
        scratch.project_file(session, tmp_path / "db", root, path),
    ):
        pytest.fail("denied file exposed")
    first, last = history(tmp_path, session)
    assert isinstance(first, Proposal) and first.outcome == "deny"
    assert isinstance(last, Completion) and last.result == "skipped"
    assert not list(tmp_path.glob("airsign-copy-*"))


@pytest.mark.parametrize(
    "kind", ["leaf", "parent", "hardlink", "fifo", "directory", "large", "missing"]
)
def test_unsafe_nodes_fail_closed(tmp_path: Path, session: Session, kind: str) -> None:
    root = tmp_path / "project"
    source = root / NAME
    outside = tmp_path / "sample.txt"
    outside.write_bytes(b"untouched")
    source.unlink()
    if kind == "leaf":
        source.symlink_to(outside)
    elif kind == "parent":
        source.parent.rmdir()
        source.parent.symlink_to(tmp_path, target_is_directory=True)
    elif kind == "hardlink":
        source.hardlink_to(outside)
    elif kind == "fifo":
        os.mkfifo(source)
    elif kind == "directory":
        source.mkdir()
    elif kind == "large":
        source.write_bytes(b"x" * (scratch.MAX_BYTES + 1))
    with (
        pytest.raises(ValueError, match="safely projected"),
        scratch.project_file(session, tmp_path / "db", root, NAME),
    ):
        pytest.fail("unsafe source exposed")
    assert outside.read_bytes() == b"untouched"
    assert not list(tmp_path.glob("airsign-copy-*"))
    last = history(tmp_path, session)[-1]
    assert isinstance(last, Completion) and last.result == "failed"


def test_replaced_source_during_copy(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    original = scratch._source

    swapped = False

    def swap(base: Path, relative: str) -> AbstractContextManager[int]:
        nonlocal swapped
        if swapped:
            (root / NAME).rename(root / "moved")
            (root / NAME).write_bytes(b"replacement")
        swapped = True
        return original(base, relative)

    with (
        patch.object(scratch, "_source", side_effect=swap),
        pytest.raises(ValueError),
        scratch.project_file(session, tmp_path / "db", root, NAME),
    ):
        pytest.fail("changed source exposed")
    assert (root / "moved").read_bytes() == DATA
    assert (root / NAME).read_bytes() == b"replacement"
    assert not list(tmp_path.glob("airsign-copy-*"))


def test_stale_session_and_workspace_alias(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    with (
        pytest.raises(ValueError),
        scratch.project_file(session, tmp_path / "db", alias, NAME),
    ):
        pytest.fail("workspace alias accepted")
    with registry(tmp_path / "db", root, OWNER) as store:
        store.revise(session.binding.session_id, session.binding, session.mandate)
    with (
        pytest.raises(OSError),
        scratch.project_file(session, tmp_path / "db", root, NAME),
    ):
        pytest.fail("stale mandate accepted")
    assert history(tmp_path, session) == []


def test_controller_error_discards_copy(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    with (
        pytest.raises(RuntimeError, match="abort"),
        scratch.project_file(session, tmp_path / "db", root, NAME) as copy,
    ):
        (copy.directory / NAME).write_bytes(b"scratch only")
        raise RuntimeError("abort")
    assert not copy.directory.exists()
    assert (root / NAME).read_bytes() == DATA


def test_state_inside_workspace_is_refused(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    with (
        pytest.raises(ValueError),
        scratch.project_file(session, root / NAME, root, NAME),
    ):
        pytest.fail("project file opened as state")
    assert (root / NAME).read_bytes() == DATA
    assert not list(root.glob("airsign-copy-*"))


def test_disconnect_before_read_never_exposes_copy(
    tmp_path: Path, session: Session
) -> None:
    root = tmp_path / "project"
    with (
        patch("airsign.daemon.Client.record", side_effect=ConnectionError),
        patch.object(scratch, "_copy", side_effect=AssertionError),
        pytest.raises(ConnectionError),
        scratch.project_file(session, tmp_path / "db", root, NAME),
    ):
        pytest.fail("released without acknowledgment")
    events = history(tmp_path, session)
    assert len(events) == 1 and isinstance(events[0], Proposal)
    assert not list(tmp_path.glob("airsign-copy-*"))


def test_batch_is_independent_and_ordered(tmp_path: Path, session: Session) -> None:
    root = tmp_path / "project"
    paths = (NAME, "second")
    with scratch.project_files(session, tmp_path / "db", root, paths) as batch:
        events = history(tmp_path, session)
        assert len(events) == 4
        assert {
            str(p.relative_to(batch.directory))
            for p in batch.directory.rglob("*")
            if p.is_file()
        } == set(paths)
        assert len({item.action_id for item in batch.files}) == 2
        for i, item in enumerate(batch.files):
            assert item.relative == paths[i]
            decision, result = events[2 * i : 2 * i + 2]
            assert isinstance(decision, Proposal) and decision.outcome == "allow"
            assert isinstance(result, Completion) and result.result == "succeeded"
            assert decision.action_id == result.action_id == item.action_id
            assert decision.usage.actions_used == i
            (batch.directory / item.relative).write_bytes(b"edited")
        batch.verify_current()
    assert not batch.directory.exists()
    assert (root / NAME).read_bytes() == DATA and (
        root / "second"
    ).read_bytes() == b"two"


@pytest.mark.parametrize("paths", [(), (NAME, NAME), tuple(str(i) for i in range(33))])
def test_invalid_batch_has_no_decisions(
    tmp_path: Path, session: Session, paths: tuple[str, ...]
) -> None:
    with (
        pytest.raises(ValueError),
        scratch.project_files(session, tmp_path / "db", tmp_path / "project", paths),
    ):
        pytest.fail("invalid set exposed")
    assert not history(tmp_path, session)


@pytest.mark.parametrize(
    "paths,expected",
    [
        ((NAME, "excluded"), "skipped"),
        ((NAME, "third"), "failed"),
        ((NAME, "second", "third"), "skipped"),
    ],
)
def test_batch_never_exposes_partial_results(
    tmp_path: Path, session: Session, paths: tuple[str, ...], expected: str
) -> None:
    root = tmp_path / "project"
    with (
        pytest.raises(PermissionError if expected == "skipped" else ValueError),
        scratch.project_files(session, tmp_path / "db", root, paths),
    ):
        pytest.fail("partial batch exposed")
    assert [
        e.result for e in history(tmp_path, session) if isinstance(e, Completion)
    ] == ["succeeded"] * (len(paths) - 1) + [expected]
    assert not list(tmp_path.glob("airsign-copy-*"))
    assert (root / NAME).read_bytes() == DATA


@pytest.mark.parametrize("change", ["edit", "replace", "revision", "missing"])
def test_batch_rechecks_originals(
    tmp_path: Path, session: Session, change: str
) -> None:
    root = tmp_path / "project"
    with scratch.project_files(
        session, tmp_path / "db", root, (NAME, "second")
    ) as batch:
        if change == "revision":
            with registry(tmp_path / "db", root, OWNER) as store:
                store.revise(
                    session.binding.session_id, session.binding, session.mandate
                )
        elif change == "replace":
            (root / "new").write_bytes(DATA)
            (root / "new").replace(root / NAME)
        elif change == "missing":
            (root / "second").unlink()
        else:
            (root / NAME).write_bytes(b"x" * len(DATA))
        with pytest.raises((OSError, ValueError)):
            batch.verify_current()


def test_first_source_changes_during_second_read(
    tmp_path: Path, session: Session
) -> None:
    root = tmp_path / "project"
    copy = scratch._copy

    def change(
        base: Path, relative: str, directory: Path
    ) -> tuple[str, tuple[int, ...]]:
        if relative == "second":
            (base / NAME).write_bytes(b"external change")
        return copy(base, relative, directory)

    with (
        patch.object(scratch, "_copy", side_effect=change),
        pytest.raises(ValueError, match="Source changed"),
        scratch.project_files(session, tmp_path / "db", root, (NAME, "second")),
    ):
        pytest.fail("stale set exposed")
    assert not list(tmp_path.glob("airsign-copy-*"))
    assert (root / NAME).read_bytes() == b"external change"
