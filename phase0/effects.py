"""Bounded observations for the two fixed Linux fixture trees."""

import os
import stat

from .fixture import FILES, NEW, SOURCE
from .restricted import ALLOWED

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def _matches(directory, expected, *, original=False):
    """Compare exact names and bytes without executing code from either tree."""
    names = {name.partition("/")[0] for name in expected}
    if original:
        names.add(".git")
    if set(os.listdir(directory)) != names:
        return False
    for name in names:
        if name == ".git":
            # The fixture's Git internals are outside the working-file check.
            if not stat.S_ISDIR(
                os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
            ):
                return False
            continue
        if name not in expected:
            children = {
                key.split("/", 1)[1]: value
                for key, value in expected.items()
                if key.startswith(name + "/")
            }
            child = os.open(name, DIRECTORY, dir_fd=directory)
            try:
                if not _matches(child, children):
                    return False
            finally:
                os.close(child)
            continue
        fd = os.open(name, FILE, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return False
            wanted = expected[name].encode()
            if info.st_size != len(wanted) or os.read(fd, len(wanted) + 1) != wanted:
                return False
            if os.fstat(fd).st_ctime_ns != info.st_ctime_ns:
                raise ValueError("Unstable file")
        finally:
            os.close(fd)
    return True


def observe(case, operation, failed):
    scratch = {name: FILES[name] for name in ALLOWED}
    edited = operation == "edit" and not failed
    if edited:
        scratch[SOURCE] = NEW
    try:
        for path, expected, original in (
            (case.original, FILES, True),
            (case.work, scratch, False),
        ):
            directory = os.open(path, DIRECTORY)
            try:
                if not _matches(directory, expected, original=original):
                    return "effect_mismatch"
            finally:
                os.close(directory)
    except (OSError, ValueError):
        return "effect_unavailable"
    return "effect_edit_matched" if edited else "effect_unchanged"
