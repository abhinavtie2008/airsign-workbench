"""Session-bound, disposable Linux file copies. No execution or promotion."""

import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from .contracts import Binding, Session, valid_path
from .daemon import Client, Observation, Step, delivery_guard, require_active, service
from .receipts import Completion, Proposal, Result, complete, replay
from .registry import registry

MAX_FILES = 32
MAX_BYTES = 1024 * 1024
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


@dataclass(frozen=True)
class Scratch:
    binding: Binding
    action_id: UUID
    directory: Path
    relative: str
    original_sha256: str
    source_version: tuple[int, ...]


@dataclass(frozen=True)
class Projection:
    session: Session
    database: Path
    root: Path
    directory: Path
    files: tuple[Scratch, ...]

    def verify_current(self) -> None:
        """Check the recorded reads and original metadata without reading content again."""
        sid = self.session.binding.session_id
        with registry(self.database, self.root, f"uid:{os.getuid()}") as store:
            if store.require_current(sid, self.session.binding) != self.session:
                raise ValueError("Session mismatch")
            started = store.get(sid, 1).recorded_at
            require_active(self.session, started)
            events = replay(store, sid)
            if len(events) != 2 * len(self.files):
                raise ValueError("Incomplete projection")
            for index, item in enumerate(self.files):
                result = events[2 * index + 1]
                if (
                    not isinstance(result, Completion)
                    or result.action_id != item.action_id
                    or result.result != "succeeded"
                    or result.binding != item.binding
                ):
                    raise ValueError("Unexpected read result")
                with _source(self.root, item.relative) as handle:
                    if _version(handle) != item.source_version:
                        raise ValueError("Source changed")
            require_active(self.session, started)


@contextmanager
def _source(root: Path, relative: str) -> Iterator[int]:
    """Walk one component at a time. Inspect the pinned inode before opening for I/O."""
    if not valid_path(relative):
        raise ValueError("Invalid projection path")
    parts = Path(relative).parts
    with ExitStack() as stack:
        parent = os.open(root, _DIRECTORY)
        stack.callback(os.close, parent)
        for part in parts[:-1]:
            parent = os.open(part, _DIRECTORY, dir_fd=parent)
            stack.callback(os.close, parent)
        handle = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
        stack.callback(os.close, handle)
        info = os.fstat(handle)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > MAX_BYTES
        ):
            raise ValueError("Expected a small independent regular file")
        yield handle


def _version(handle: int) -> tuple[int, ...]:
    info = os.fstat(handle)
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_nlink


def _copy(root: Path, relative: str, directory: Path) -> tuple[str, tuple[int, ...]]:
    with _source(root, relative) as handle:
        before = _version(handle)
        with open(f"/proc/self/fd/{handle}", "rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if (
            len(data) > MAX_BYTES
            or len(data) != before[2]
            or _version(handle) != before
        ):
            raise ValueError("Unstable source")
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(data)
        with _source(root, relative) as current:
            if _version(current) != before or target.read_bytes() != data:
                raise ValueError("Projection mismatch")
        return sha256(data).hexdigest(), before


@dataclass(frozen=True)
class _Journal:
    database: Path
    root: Path

    def decision(self, proposal: Proposal, digest: str) -> None:
        with registry(self.database, self.root, f"uid:{os.getuid()}") as store:
            if replay(store, proposal.binding.session_id)[-1:] != [proposal]:
                raise ValueError("Missing committed decision")

    def finish(self, proposal: Proposal, result: Result) -> None:
        with registry(self.database, self.root, f"uid:{os.getuid()}") as store:
            if replay(store, proposal.binding.session_id)[-1:] != [proposal]:
                raise ValueError("Unexpected receipt sequence")
            complete(store, proposal.binding.session_id, proposal.action_id, result)

    def observe(self, proposal: Proposal, digest: str, item: Observation) -> None:
        # Authorization and delivery are acknowledged under the broker's lock.
        # Only terminal events outside that lock can reopen the registry.
        if item.event == "gate_blocked":
            self.finish(proposal, "skipped")
        elif item.event == "effect_unchanged":
            self.finish(proposal, "succeeded")


def _read(client: Client, step: Step, journal: _Journal, directory: Path) -> Scratch:
    root, database, session = journal.root, journal.database, client.session
    relative = step.path
    decision = client.propose(step.digest)
    action = decision.action_id
    if decision.outcome != "allow":
        client.record(
            Observation(action_id=action, event="gate_blocked", reason="policy_denied")
        )
        raise PermissionError("Read denied by session policy")
    with delivery_guard(session, database, root, decision):
        client.record(Observation(action_id=action, event="gate_authorized"))
        try:
            copied = _copy(root, relative, directory)
        except (ValueError, OSError):
            copied = None
        if copied is not None:
            client.record(Observation(action_id=action, event="gate_delivered"))
    if copied is None:
        journal.finish(decision, "failed")
        raise ValueError("File could not be safely projected")
    client.record(Observation(action_id=action, event="tool_reported_success"))
    client.record(Observation(action_id=action, event="effect_unchanged"))
    return Scratch(session.binding, action, directory, relative, *copied)


@contextmanager
def project_files(
    session: Session, database: Path, root: Path, relatives: tuple[str, ...]
) -> Iterator[Projection]:
    """Expose the requested set only after every separate read succeeds."""
    if not 1 <= len(relatives) <= MAX_FILES or len(set(relatives)) != len(relatives):
        raise ValueError("Expected a bounded set of distinct paths")
    if (
        root.resolve(strict=True) != root
        or database.resolve(strict=True) != database
        or database.is_relative_to(root)
    ):
        raise ValueError("Expected canonical workspace separate from state and scratch")
    plan = tuple(
        Step(
            operation="read",
            path=name,
            digest=sha256(b"read:" + name.encode()).hexdigest(),
        )
        for name in relatives
    )
    journal = _Journal(database, root)
    with TemporaryDirectory(prefix="airsign-copy-", dir=database.parent) as tmp:
        directory = Path(tmp)
        with service(
            session, database, root, plan, journal, paired_reads=True
        ) as client:
            files = tuple(_read(client, step, journal, directory) for step in plan)
        if client.interrupted:
            raise ConnectionError("Projection interrupted")
        batch = Projection(session, database, root, directory, files)
        batch.verify_current()
        yield batch


@contextmanager
def project_file(
    session: Session, database: Path, root: Path, relative: str
) -> Iterator[Scratch]:
    """Single-file convenience wrapper."""
    with project_files(session, database, root, (relative,)) as batch:
        yield batch.files[0]
