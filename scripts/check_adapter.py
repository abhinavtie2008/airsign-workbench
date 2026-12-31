"""Run a session-bound file projection outside the checkout with only the wheel."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from airsign.contracts import Limits, Mandate, Scope
from airsign.receipts import Completion, Proposal, replay
from airsign.registry import registry
from airsign.scratch import project_files


def check(root: Path) -> None:
    database = root / "registry.sqlite3"
    workspace = root / "workspace"
    workspace.mkdir()
    target = workspace / "example.txt"
    target.write_bytes(b"disposable")
    (workspace / "excluded.txt").write_bytes(b"excluded")
    other = workspace / "src" / "second.txt"
    other.parent.mkdir()
    other.write_bytes(b"second")
    paths = (target.name, "src/second.txt")
    owner = f"uid:{os.getuid()}"
    mandate = Mandate(
        objective="Read the sample once",
        scope=Scope(read=paths, exclude=("excluded.txt",)),
        limits=Limits(max_actions=2, max_seconds=60),
        success_criteria=("Sample unchanged",),
    )
    with registry(database, workspace, owner, register=True) as store:
        session = store.start("local", "wheel", mandate)
    with project_files(session, database, workspace, paths) as scratch:
        copy = scratch.directory / target.name
        if (
            set(scratch.directory.rglob("*"))
            != {copy, scratch.directory / "src", scratch.directory / paths[1]}
            or (scratch.directory / paths[1]).read_bytes() != b"second"
            or copy.read_bytes() != b"disposable"
        ):
            raise ValueError("Unexpected projection")
        copy.write_bytes(b"scratch only")
        (scratch.directory / paths[1]).unlink()
        scratch.verify_current()
        if target.read_bytes() != b"disposable" or other.read_bytes() != b"second":
            raise ValueError("Original changed")
    with registry(database, workspace, owner) as store:
        events = replay(store, session.binding.session_id)
    if scratch.directory.exists() or len(events) != 4 or len(scratch.files) != 2:
        raise ValueError("Unexpected cleanup or receipt count")
    for i, item in enumerate(scratch.files):
        first, last = events[2 * i : 2 * i + 2]
        if (
            not isinstance(first, Proposal)
            or first.outcome != "allow"
            or first.action_id != item.action_id
            or not isinstance(last, Completion)
            or last.action_id != item.action_id
            or last.result != "succeeded"
        ):
            raise ValueError("Unexpected receipt history")
    print("Both originals unchanged, scratch removed and results replayed.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        check(Path(directory))
