"""Optional post-command events. No payload or exception text crosses this boundary."""

import json
import os
import stat
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import UUID4, BaseModel, ConfigDict, Field

type Count = Annotated[int, Field(ge=0, le=2**53 - 1)]
LIMIT = 128
AGE = 7 * 86400


class Event(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )
    repository: Literal["abhinavtie2008/airsign-workbench"] = (
        "abhinavtie2008/airsign-workbench"
    )
    issue: Annotated[int, Field(gt=0, le=999999999)] | None = None
    trace: UUID4 = Field(default_factory=uuid4)
    run: UUID4 = Field(default_factory=uuid4)
    parent: UUID4 | None = None
    provider: Literal["local", "claude", "codex", "gemini", "other"] = "local"
    model: Literal["fixture-a", "fixture-b"] | None = None
    template: Literal["cli-v1", "fixture-v1", "fixture-v2"] = "cli-v1"
    duration_ms: Count
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    failure: Literal["unavailable", "usage", "denied"] | None = None

    def child(self, duration_ms: int) -> "Event":
        return Event(
            trace=self.trace,
            parent=self.run,
            issue=self.issue,
            provider=self.provider,
            model=self.model,
            template=self.template,
            duration_ms=duration_ms,
        )


class Destination(Protocol):
    def write(self, event: Event) -> None: ...


@dataclass
class Recorder:
    destination: Destination | None = None
    dropped: int = 0

    def emit(self, value: object) -> None:
        if self.destination is None:
            return
        try:
            self.destination.write(Event.model_validate(value))
        except Exception:
            self.dropped += 1


def private_dir() -> Path:
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    if not root.is_absolute():
        raise ValueError
    directory = root / "airsign-bot"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or (
        os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)
    ):
        raise ValueError
    return directory


def files() -> list[Path]:
    result = []
    for path in private_dir().glob("trace-*.jsonl"):
        if len(path.stem) != 42:
            continue
        try:
            key = UUID(path.stem[6:])
        except ValueError:
            continue
        if key.version == 4 and path.stem == f"trace-{key}":
            result.append(path)
    return result


def require_private_file(path: Path) -> None:
    check_private(path.lstat())


def check_private(info: os.stat_result) -> None:
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))
    ):
        raise ValueError("private file required")


def rotate() -> tuple[list[Path], int]:
    candidates: list[tuple[int, Path]] = []
    skipped = 0
    cutoff = time.time_ns() - AGE * 10**9
    for path in files():
        try:
            require_private_file(path)
            info = path.lstat()
            candidates.append((info.st_mtime_ns, path))
        except (OSError, ValueError):
            skipped += 1
    kept: list[Path] = []
    for modified, path in sorted(candidates, reverse=True):
        try:
            if modified < cutoff or len(kept) >= LIMIT:
                path.unlink(missing_ok=True)
            else:
                kept.append(path)
        except OSError:
            skipped += 1
    return kept, skipped


def read_event(path: Path) -> str:
    require_private_file(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        check_private(os.fstat(stream.fileno()))
        data = stream.read(2049)
    if len(data) > 2048:
        raise ValueError
    return Event.model_validate_json(data).model_dump_json()


class Local:
    def write(self, event: Event) -> None:
        line = Event.model_validate(event).model_dump_json() + "\n"
        path = private_dir() / f"trace-{uuid4()}.jsonl"
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "w",
            encoding="utf-8",
        ) as stream:
            stream.write(line)
        rotate()


def manage(args: list[str], env: Mapping[str, str]) -> int:
    if (
        env.get("CI")
        or env.get("GITHUB_ACTIONS")
        or args not in (["export"], ["delete", "--confirm"])
    ):
        return 2
    try:
        if args[0] == "delete":
            for path in files():
                path.unlink(missing_ok=True)
        else:
            paths, skipped = rotate()
            exported = 0
            for path in reversed(paths):
                try:
                    line = read_event(path)
                except (OSError, ValueError):
                    skipped += 1
                    continue
                print(line)
                exported += 1
            if skipped:
                print(json.dumps({"skipped": skipped}), file=sys.stderr)
                if not exported:
                    return 1
        return 0
    except (OSError, ValueError):
        print("Local traces unavailable or invalid.", file=sys.stderr)
        return 1


@dataclass
class Outcome:
    denied: bool = False


def completed(
    mode: str, code: int, start: float, ci: bool, args: Sequence[str], outcome: Outcome
) -> None:
    if mode == "counts":
        counts = {"ok": int(code == 0), "failed": int(code != 0)}
        print(json.dumps(counts), file=sys.stderr)
    elif mode == "local" and not ci:
        recorder = Recorder(Local())
        scope: dict[str, object] = {}
        if (
            code == 0
            and args[0] == "agent"
            and len(args) == 3
            and args[1]
            in {
                "status",
                "connect",
                "disconnect",
                "cancel",
            }
        ):
            scope["trace"] = UUID(args[2])
        if code == 0 and args[0] == "issue" and "--number" in args:
            scope["issue"] = int(args[args.index("--number") + 1])
        recorder.emit(
            {
                **scope,
                "duration_ms": int((time.monotonic() - start) * 1000),
                "failure": None
                if code == 0
                else "denied"
                if outcome.denied
                else "usage"
                if code == 2
                else "unavailable",
            }
        )
        if recorder.dropped:
            print(json.dumps({"dropped": recorder.dropped}), file=sys.stderr)
