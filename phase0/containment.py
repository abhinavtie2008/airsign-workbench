"""AW-020. Only run a fixed worker on a disposable fixture, never user input."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

from airsign.linux_sandbox import BWRAP, PYTHON, python_mounts, socket_filter
from airsign.linux_sandbox import LIBDIR as LIBDIR

from .fixture import FILES, SOURCE, fixture, verify
from .restricted import inspect, project, promote

PROBE = Path(__file__).resolve().with_name("worker_probe.py")
EXPECTED = {"protocol": 1, "worker": "passed", "child": "passed", "scratch": "edited"}


def base_mounts(work):
    args = python_mounts(BWRAP)
    args.extend(
        [
            "--ro-bind",
            str(PROBE),
            "/probe.py",
            "--ro-bind",
            str(work / "test_normalize.py"),
            "/work/test_normalize.py",
            "--bind",
            str(work / SOURCE),
            "/work/" + SOURCE,
            "--remount-ro",
            "/",
            "--chdir",
            "/work",
        ]
    )
    return args


def command(original, work, fd):
    args = base_mounts(work)
    args.extend(
        [
            "--seccomp",
            str(fd),
            "--",
            PYTHON,
            "-IBS",
            "/probe.py",
            str(original),
        ]
    )
    return args


def execute(original, work):
    inspect(work)
    with tempfile.TemporaryFile() as rules:
        socket_filter(rules)
        fd = rules.fileno()
        result = subprocess.run(
            command(original, work, fd),
            pass_fds=(fd,),
            env={},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
    if json.loads(result.stdout) != EXPECTED or result.stderr:
        raise RuntimeError("Invalid worker evidence")
    inspect(work, changed=True)
    verify(original)


def run(approved=False):
    if type(approved) is not bool:
        raise ValueError("Expected a boolean review decision")
    with fixture() as original:
        verify(original)
        work = original.parent / "projection"
        project(original, work)
        # Positive control. The same account can open each target for read and
        # write outside the worker. No flags create, truncate or modify it.
        for name in (*FILES, ".git/HEAD"):
            for flags in (os.O_RDONLY, os.O_WRONLY):
                os.close(os.open(original / name, flags))
        git_head = (original / ".git/HEAD").read_bytes()
        execute(original, work)
        if git_head != (original / ".git/HEAD").read_bytes():
            raise RuntimeError("Git HEAD changed")
        if promote(original, work, approved=approved) is not approved:
            raise RuntimeError("Unexpected decision")
        verify(original, fixed=approved)
        print(
            "PASS worker + child | original access denied | scratch edited |",
            "approved and verified" if approved else "rejected and unchanged",
        )


if __name__ == "__main__":
    for decision in (False, True):
        run(decision)
