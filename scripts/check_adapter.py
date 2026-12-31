"""Run a session-bound file projection outside the checkout with only the wheel."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from airsign.contracts import Limits, Mandate, Scope
from airsign.receipts import Completion, Proposal, replay
from airsign.registry import registry
from airsign.scratch import project_file


def check(root: Path) -> None:
    database = root / "registry.sqlite3"
    workspace = root / "workspace"
    workspace.mkdir()
    target = workspace / "example.txt"
    target.write_bytes(b"disposable")
    (workspace / "excluded.txt").write_bytes(b"excluded")
    owner = f"uid:{os.getuid()}"
    mandate = Mandate(
        objective="Read the sample once",
        scope=Scope(read=(target.name,), exclude=("excluded.txt",)),
        limits=Limits(max_actions=1, max_seconds=60),
        success_criteria=("Sample unchanged",),
    )
    with registry(database, workspace, owner, register=True) as store:
        session = store.start("local", "wheel", mandate)
    with project_file(session, database, workspace, target.name) as scratch:
        copy = scratch.directory / target.name
        if (
            list(scratch.directory.iterdir()) != [copy]
            or copy.read_bytes() != b"disposable"
        ):
            raise ValueError("Unexpected projection")
        copy.write_bytes(b"scratch only")
        if target.read_bytes() != b"disposable":
            raise ValueError("Original changed")
    with registry(database, workspace, owner) as store:
        first, last = replay(store, session.binding.session_id)
    if (
        scratch.directory.exists()
        or not isinstance(first, Proposal)
        or first.outcome != "allow"
        or first.action_id != scratch.action_id
        or not isinstance(last, Completion)
        or last.result != "succeeded"
    ):
        raise ValueError("Unexpected cleanup or receipt history")
    print(
        "Session copy verified. Original unchanged, scratch removed and result replayed."
    )


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        check(Path(directory))
