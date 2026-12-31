"""One session-bound, disposable Linux file copy. No execution or promotion."""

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
from .daemon import Observation, Step, delivery_guard, service
from .receipts import Proposal, Result, complete, replay
from .registry import registry

MAX_BYTES = 1024 * 1024
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


@dataclass(frozen=True)
class Scratch:
    binding: Binding
    action_id: UUID
    directory: Path
    relative: str
    original_sha256: str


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


def _copy(root: Path, relative: str, directory: Path) -> str:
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
        return sha256(data).hexdigest()


@dataclass(frozen=True)
class _Journal:
    database: Path
    root: Path

    def decision(self, proposal: Proposal, digest: str) -> None:
        with registry(self.database, self.root, f"uid:{os.getuid()}") as store:
            if replay(store, proposal.binding.session_id) != [proposal]:
                raise ValueError("Missing committed decision")

    def finish(self, proposal: Proposal, result: Result) -> None:
        with registry(self.database, self.root, f"uid:{os.getuid()}") as store:
            if replay(store, proposal.binding.session_id) != [proposal]:
                raise ValueError("Unexpected receipt sequence")
            complete(store, proposal.binding.session_id, proposal.action_id, result)

    def observe(self, proposal: Proposal, digest: str, item: Observation) -> None:
        # Authorization and delivery are acknowledged under the broker's lock.
        # Only terminal events outside that lock can reopen the registry.
        if item.event == "gate_blocked":
            self.finish(proposal, "skipped")
        elif item.event == "effect_unchanged":
            self.finish(proposal, "succeeded")


@contextmanager
def project_file(
    session: Session, database: Path, root: Path, relative: str
) -> Iterator[Scratch]:
    """Project a single authorized read for a trusted controller on a fresh session."""
    if (
        root.resolve(strict=True) != root
        or database.resolve(strict=True) != database
        or database.is_relative_to(root)
    ):
        raise ValueError("Expected canonical workspace separate from state and scratch")
    step = Step(
        operation="read",
        path=relative,
        digest=sha256(b"read:" + relative.encode()).hexdigest(),
    )
    journal = _Journal(database, root)
    with TemporaryDirectory(prefix="airsign-copy-", dir=database.parent) as tmp:
        directory = Path(tmp)
        with service(session, database, root, (step,), journal) as client:
            decision = client.propose(step.digest)
            action = decision.action_id
            if decision.outcome != "allow":
                client.record(
                    Observation(
                        action_id=action, event="gate_blocked", reason="policy_denied"
                    )
                )
                raise PermissionError("Read denied by session policy")
            with delivery_guard(session, database, root, decision):
                client.record(Observation(action_id=action, event="gate_authorized"))
                try:
                    digest = _copy(root, relative, directory)
                except (ValueError, OSError):
                    digest = None
                if digest is not None:
                    client.record(Observation(action_id=action, event="gate_delivered"))
            if digest is None:
                journal.finish(decision, "failed")
                raise ValueError("File could not be safely projected")
            client.record(Observation(action_id=action, event="tool_reported_success"))
            client.record(Observation(action_id=action, event="effect_unchanged"))
        if client.interrupted:
            raise ConnectionError("Projection interrupted")
        yield Scratch(session.binding, action, directory, relative, digest)
