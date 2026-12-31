"""Single-use, local patch review. Never writes to the workspace."""

import json
import os
from collections.abc import Callable
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path

from .contracts import Session
from .daemon import require_active
from .policy import Request
from .receipts import Proposal, Review, complete, propose, replay
from .registry import registry
from .scratch import Scratch, _source, _version, project_files

LIMIT = 64 * 1024


def _lines(data: bytes) -> list[str]:
    if len(data) > LIMIT or b"\0" in data or len(data.splitlines()) > 2000:
        raise ValueError("Expected small UTF-8 text")
    # Quote every line, including its terminator. Never emit raw terminal controls.
    return [json.dumps(line.decode("utf-8")) for line in data.splitlines(keepends=True)]


def _baseline(item: Scratch) -> bytes:
    with (
        _source(item.directory, item.relative) as handle,
        open(f"/proc/self/fd/{handle}", "rb") as stream,
    ):
        data = stream.read(LIMIT + 1)
    if sha256(data).hexdigest() != item.original_sha256:
        raise ValueError("Invalid baseline")
    return data


def _finish(
    session: Session,
    database: Path,
    root: Path,
    item: Scratch,
    decision: Proposal,
    choice: Review | None,
) -> None:
    sid = session.binding.session_id
    with registry(database, root, f"uid:{os.getuid()}") as store:
        if store.require_current(sid, session.binding) != session or replay(store, sid)[
            -1:
        ] != [decision]:
            raise ValueError("Stale review")
        with _source(root, item.relative) as handle:
            if _version(handle) != item.source_version:
                raise ValueError("Source changed")
        require_active(session, store.get(sid, 1).recorded_at)
        complete(store, sid, decision.action_id, "skipped", review=choice)


def review_patch(
    session: Session,
    database: Path,
    root: Path,
    path: str,
    replacement: bytes,
    display: Callable[[str], None],
    prompt: Callable[[str], str] | None = None,
) -> Review | None:
    """Review one immutable replacement. No lock is held while awaiting input."""
    after = _lines(replacement)
    sid = session.binding.session_id
    with project_files(session, database, root, (path,)) as batch:
        item = batch.files[0]
        before = _lines(_baseline(item))
        if before == after:
            raise ValueError("No change")
        diff = "\n".join(
            unified_diff(before, after, "original", "proposed", lineterm="")
        )
        batch.verify_current()
        with registry(database, root, f"uid:{os.getuid()}") as store:
            if len(replay(store, sid)) != 2:
                raise ValueError("Unexpected activity")
            decision = propose(
                store,
                Request(
                    binding=session.binding,
                    agent_instance_id=session.agent.instance_id,
                    operation="edit",
                    path=path,
                ),
            )
            if decision.outcome != "review":
                complete(store, sid, decision.action_id, "skipped")
        if decision.outcome != "review":
            raise PermissionError("Edit denied")
        identity = json.dumps(
            [
                decision.model_dump(mode="json"),
                path,
                item.original_sha256,
                sha256(replacement).hexdigest(),
            ],
            sort_keys=True,
        )
        fingerprint = sha256(identity.encode()).hexdigest()
        header = (
            f"Session {sid} revision {session.binding.revision}\n"
            f"File {json.dumps(path)}\nReview {fingerprint}\n"
        )
        choice = None
        if prompt is None:
            display(header + diff)
        else:
            challenge = "approve " + fingerprint[:12]
            answer = prompt(
                f"{header}{diff}\nSimulation only. Type {challenge} or reject: "
            )
            choice = Review(
                choice="approved" if answer == challenge else "rejected",
                fingerprint=fingerprint,
            )
        _finish(session, database, root, item, decision, choice)
        return choice
