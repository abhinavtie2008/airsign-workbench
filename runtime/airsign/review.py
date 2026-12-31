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


def _baseline(item: Scratch) -> tuple[bytes, tuple[int, ...]]:
    with (
        _source(item.directory, item.relative) as handle,
        open(f"/proc/self/fd/{handle}", "rb") as stream,
    ):
        version = _version(handle)
        data = stream.read(LIMIT + 1)
    if sha256(data).hexdigest() != item.original_sha256:
        raise ValueError("Invalid baseline")
    return data, version


def _fingerprint(
    decision: Proposal, item: Scratch, replacement: bytes, apply_scratch: bool
) -> str:
    identity = json.dumps(
        [
            decision.model_dump(mode="json"),
            item.relative,
            item.original_sha256,
            sha256(replacement).hexdigest(),
            "scratch" if apply_scratch else "simulation",
        ],
        sort_keys=True,
    )
    return sha256(identity.encode()).hexdigest()


def _write_copy(handle: int, replacement: bytes) -> None:
    # Reopen only the checked scratch inode. Never truncate a supplied pathname.
    with open(f"/proc/self/fd/{handle}", "r+b") as stream:
        if stream.write(replacement) != len(replacement):
            raise OSError("Incomplete scratch write")
        stream.truncate()


def _verify_copy(item: Scratch, handle: int, replacement: bytes) -> None:
    with (
        _source(item.directory, item.relative) as current,
        open(f"/proc/self/fd/{current}", "rb") as stream,
    ):
        if (
            _version(current) != _version(handle)
            or stream.read(LIMIT + 1) != replacement
        ):
            raise ValueError("Scratch verification failed")


def _finish(
    session: Session,
    database: Path,
    root: Path,
    item: Scratch,
    decision: Proposal,
    choice: Review | None,
    replacement: bytes,
    version: tuple[int, ...],
    apply_scratch: bool,
) -> Review | None:
    sid = session.binding.session_id
    with registry(database, root, f"uid:{os.getuid()}") as store:
        if store.require_current(sid, session.binding) != session or replay(store, sid)[
            -1:
        ] != [decision]:
            raise ValueError("Stale review")
        with _source(root, item.relative) as handle:
            if _version(handle) != item.source_version:
                raise ValueError("Source changed")
        started = store.get(sid, 1).recorded_at
        require_active(session, started)
        if choice and choice.fingerprint != _fingerprint(
            decision, item, replacement, apply_scratch
        ):
            raise ValueError("Review mismatch")
        if apply_scratch and choice and choice.choice == "approved":
            if decision.operation != "edit" or decision.outcome != "review":
                raise ValueError("No reviewable edit")
            with _source(item.directory, item.relative) as handle:
                if _version(handle) != version or _baseline(item)[1] != version:
                    raise ValueError("Scratch changed")
                require_active(session, started)
                try:
                    _write_copy(handle, replacement)
                    _verify_copy(item, handle, replacement)
                    with _source(root, item.relative) as original:
                        if _version(original) != item.source_version:
                            raise ValueError("Source changed during edit")
                    require_active(session, started)
                except (ValueError, OSError):
                    choice = choice.model_copy(update={"scratch": "unverified"})
                else:
                    choice = choice.model_copy(update={"scratch": "verified"})
        complete(store, sid, decision.action_id, "skipped", review=choice)
    if choice and choice.scratch == "unverified":
        raise ValueError("Scratch effect unverified")
    return choice


def review_patch(
    session: Session,
    database: Path,
    root: Path,
    path: str,
    replacement: bytes,
    display: Callable[[str], None],
    prompt: Callable[[str], str] | None = None,
    *,
    apply_scratch: bool = False,
) -> Review | None:
    """Review one immutable replacement. No lock is held while awaiting input."""
    if apply_scratch and prompt is None:
        raise ValueError("Scratch edits require a terminal decision")
    replacement = bytes(replacement)
    after = _lines(replacement)
    sid = session.binding.session_id
    with project_files(session, database, root, (path,)) as batch:
        item = batch.files[0]
        baseline, version = _baseline(item)
        before = _lines(baseline)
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
        fingerprint = _fingerprint(decision, item, replacement, apply_scratch)
        header = (
            f"Session {sid} revision {session.binding.revision}\n"
            f"File {json.dumps(path)}\nReview {fingerprint}\n"
        )
        choice = None
        if prompt is None:
            display(header + diff)
        else:
            challenge = "approve " + fingerprint[:12]
            mode = "Edit disposable copy only" if apply_scratch else "Simulation only"
            answer = prompt(f"{header}{diff}\n{mode}. Type {challenge} or reject: ")
            choice = Review(
                choice="approved" if answer == challenge else "rejected",
                fingerprint=fingerprint,
            )
        return _finish(
            session,
            database,
            root,
            item,
            decision,
            choice,
            replacement,
            version,
            apply_scratch,
        )
