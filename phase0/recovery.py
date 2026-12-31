"""Inspect only the fixed fixture target. Never execute, restore or retry an edit."""

import fcntl
import hashlib
import os
import stat
import time
from contextlib import ExitStack, contextmanager

from .fixture import NEW, OLD, SOURCE


class ControllerBusy(ValueError):
    """Another process holds the review store in the opposite mode."""


@contextmanager
def controller_lock(directory, *, recovery=False, deadline=None):
    # Cover the gap between the approval commit and the final SQLite transaction.
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        mode = fcntl.LOCK_EX if recovery else fcntl.LOCK_SH
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if deadline is None or time.monotonic() >= deadline:
                    raise ControllerBusy(
                        "Review controller busy. Try again after it exits."
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _target(root):
    # Bound reads and reject links, FIFOs and substitutions. The fixture writes
    # in-place, so both the directory and target identities should survive.
    identities = []
    with ExitStack() as stack:
        parent = None
        parts = (root, *SOURCE.split("/"))
        for index, name in enumerate(parts):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if index < len(parts) - 1:
                flags |= os.O_DIRECTORY
            fd = os.open(name, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            identities.append(f"{info.st_dev}:{info.st_ino}")
            parent = fd
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Unsafe recovery target")
        data = os.read(fd, max(len(OLD.encode()), len(NEW.encode())) + 1)
        if (
            len(data)
            != min(info.st_size, max(len(OLD.encode()), len(NEW.encode())) + 1)
            or os.fstat(fd).st_ctime_ns != info.st_ctime_ns
        ):
            raise ValueError("Unstable recovery target")
    return "/".join(identities), hashlib.sha256(data).hexdigest()


def prepare(db, review, original):
    root = str(original.absolute())
    identity, before = _target(root)
    if before != hashlib.sha256(OLD.encode()).hexdigest():
        raise ValueError("Fixture changed before approval")
    evidence = {
        "root": root,
        "identity": identity,
        "before_hash": before,
        "after_hash": hashlib.sha256(NEW.encode()).hexdigest(),
    }
    db.execute(
        """INSERT INTO review_recovery
        (workspace,request_id,proposal_sha256,root,identity,before_hash,after_hash)
        VALUES(?,?,?,?,?,?,?)""",
        (
            review.grant.workspace,
            review.request_id,
            review.proposal_sha256,
            *evidence.values(),
        ),
    )
    return evidence


def observe(row):
    try:
        identity, digest = _target(row["root"])
    except (ValueError, OSError):
        return "observed_unavailable"
    if identity != row["identity"]:
        return "observed_unavailable"
    if digest == row["before_hash"]:
        return "observed_before"
    if digest == row["after_hash"]:
        return "observed_after"
    return "observed_conflict"
