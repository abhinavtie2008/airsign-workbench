"""Offline schema-5 recovery into a new private state root. Trusted inputs only."""

import os
import sqlite3
import stat
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from .domain import REPO_ID
from .storage import migrate
from .telemetry import private_dir

NAME = "workbench.sqlite3"


def validate(db: sqlite3.Connection) -> None:
    # A version number alone cannot detect missing tables or unexpected triggers.
    schema = """SELECT type,name,sql FROM sqlite_schema
                WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"""
    with closing(sqlite3.connect(":memory:")) as reference:
        migrate(reference)
        if db.execute(schema).fetchall() != reference.execute(schema).fetchall():
            raise ValueError("cache schema mismatch")
    if (
        db.execute("PRAGMA user_version").fetchone() != (5,)
        or db.execute("SELECT id FROM repositories").fetchall() != [(REPO_ID,)]
        or db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
    ):
        raise ValueError("invalid cache")


def snapshot(source: Path, target: Path) -> None:
    if not source.is_absolute() or not target.is_absolute():
        raise ValueError("absolute paths required")
    for path in (source.parent, source):
        info = path.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or (
                path == source
                and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)
            )
            or (
                os.name == "posix"
                and (info.st_uid != os.getuid() or info.st_mode & 0o077)
            )
        ):
            raise ValueError("private source required")
    with closing(sqlite3.connect(":memory:")) as clean:
        with closing(
            sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
        ) as original:
            original.backup(clean)
        clean.execute("PRAGMA trusted_schema=OFF")
        clean.execute("PRAGMA secure_delete=ON")
        clean.execute("PRAGMA temp_store=MEMORY")
        validate(clean)
        with clean:
            clean.execute("UPDATE agents SET consent='disabled' WHERE consent='active'")
            clean.execute("""UPDATE assignments SET ticket=NULL,deadline=NULL,session=NULL,
                status=CASE WHEN status IN ('validation_failed','evidence_unverified','completed','cancelled','timed_out')
                THEN status ELSE 'cancelled' END""")
            clean.execute("DELETE FROM reservations")
        clean.execute("VACUUM")
        # No live credentials are copied to the output. Never replace an existing root.
        target.mkdir(mode=0o700)
        directory = target / "airsign-bot"
        directory.mkdir(mode=0o700)
        out = directory / NAME
        out.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(out)) as result:
            clean.backup(result)
            result.execute("PRAGMA journal_mode=DELETE")
            validate(result)
            if (
                result.execute(
                    "SELECT 1 FROM agents WHERE consent NOT IN ('disabled','revoked')"
                ).fetchone()
                or result.execute("""SELECT 1 FROM assignments WHERE ticket IS NOT NULL
                    OR deadline IS NOT NULL OR session IS NOT NULL
                    OR status NOT IN ('validation_failed','evidence_unverified','completed','cancelled','timed_out')""").fetchone()
                or result.execute("SELECT 1 FROM reservations").fetchone()
            ):
                raise ValueError("incomplete recovery")


def run(args: Sequence[str]) -> int:
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI"):
        return 2
    try:
        match args:
            case ["backup", destination]:
                source = private_dir() / NAME
            case ["restore", root, destination]:
                source = Path(root) / "airsign-bot" / NAME
            case _:
                print(
                    "Usage: recovery backup NEW_ROOT | restore BACKUP_ROOT NEW_ROOT",
                    file=sys.stderr,
                )
                return 2
        snapshot(source, Path(destination))
    except (ValueError, OSError, sqlite3.Error, MemoryError):
        print(
            "Recovery failed. Check private paths, schema and available memory. Discard incomplete output.",
            file=sys.stderr,
        )
        return 1
    print(
        "Copy verified. All agent connections disabled. Use the new state root explicitly."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
