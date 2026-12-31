"""Linux-only fixed test. No paths, commands or project contents from callers."""

import re
import subprocess
from pathlib import Path
from tempfile import TemporaryFile
from typing import Literal

from .contracts import Record
from .linux_sandbox import PYTHON, python_mounts, socket_filter

Case = Literal["baseline", "fixed"]


class Outcome(Record):
    case: Case
    status: Literal["passed", "failed", "interrupted", "timeout", "unavailable"]
    child_exit: int | None = None


def _command(case: Case, fd: int) -> list[str]:
    if case not in ("baseline", "fixed"):
        raise ValueError("Unknown fixture")
    return [
        *python_mounts(),
        "--ro-bind",
        str(Path(__file__).resolve().with_name("fixture_worker.py")),
        "/worker.py",
        "--remount-ro",
        "/",
        "--chdir",
        "/",
        "--seccomp",
        str(fd),
        "--",
        PYTHON,
        "-IBS",
        "/worker.py",
        case,
    ]


def run_case(case: Case) -> Outcome:
    try:
        with TemporaryFile() as rules:
            socket_filter(rules)
            fd = rules.fileno()
            result = subprocess.run(  # noqa: S603 - fixed argv and absolute executable
                _command(case, fd),
                env={},
                cwd="/",
                stdin=subprocess.DEVNULL,
                pass_fds=(fd,),
                capture_output=True,
                timeout=15,
                check=False,
            )
    except subprocess.TimeoutExpired:
        return Outcome(case=case, status="timeout")
    except (OSError, RuntimeError, AttributeError):
        return Outcome(case=case, status="unavailable")
    if result.returncode or result.stderr:
        return Outcome(case=case, status="unavailable")
    match = re.fullmatch(rb"(baseline|fixed) (0|1|-[1-9][0-9]?)\n", result.stdout)
    if match is None or match[1] != case.encode():
        return Outcome(case=case, status="unavailable")
    code = int(match[2])
    if code < -64:
        return Outcome(case=case, status="unavailable")
    if code < 0:
        return Outcome(case=case, status="interrupted", child_exit=code)
    return Outcome(case=case, status="failed" if code else "passed", child_exit=code)
