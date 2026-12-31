"""Single-use Linux fixture prompt. Read from a dedicated terminal or pipe."""

import difflib
import os
import select
import sys
import time

from .fixture import FILES, NEW, SOURCE

TIMEOUT = 60


def read_decision(fd, timeout, *, confirmation=b"APPLY\n", distinguish_invalid=False):
    deadline = time.monotonic() + timeout
    for index, expected in enumerate(confirmation):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return "timeout"
        byte = os.read(fd, 1)
        if time.monotonic() >= deadline:
            return "timeout"
        if not byte:
            return "disconnected"
        if byte[0] != expected:
            if distinguish_invalid and (index or byte != b"\n"):
                return "invalid"
            return "rejected"
    return "approved"


def review():
    print("CLI exited. The original is unchanged.")
    print(
        "".join(
            difflib.unified_diff(
                FILES[SOURCE].splitlines(True),
                NEW.splitlines(True),
                fromfile="original/" + SOURCE,
                tofile="proposed/" + SOURCE,
            )
        )
    )
    print(f"Type APPLY and press Enter within {TIMEOUT} seconds to accept.", flush=True)
    try:
        decision = read_decision(sys.stdin.fileno(), TIMEOUT)
    except (AttributeError, OSError, ValueError, KeyboardInterrupt):
        decision = "unavailable"
    print("Review", decision, flush=True)
    return decision == "approved"
