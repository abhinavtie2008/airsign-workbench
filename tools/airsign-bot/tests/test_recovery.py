import sqlite3
from pathlib import Path

import pytest

from airsign_bot.recovery import NAME, run
from airsign_bot.storage import open_cache


@pytest.fixture(autouse=True)
def private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("CI", raising=False)


def test_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from airsign_bot.domain import REPO_ID

    backup = tmp_path / "backup"
    staging = tmp_path / "recovered"
    with open_cache() as cache:
        db = cache._db
        with db:
            db.execute(
                "INSERT INTO advisory_state VALUES(?,?,?,?)",
                (REPO_ID, "scope", "1", "sample"),
            )
            db.execute(
                "INSERT INTO agents VALUES('agent',1,'active','{}',?)", (REPO_ID,)
            )
            db.execute(
                "INSERT INTO assignments VALUES('run','agent','{}','{}','running',1,'opaque-ticket-marker',2,'opaque-session-marker')"
            )
            db.execute("INSERT INTO reservations VALUES('file','run')")
            db.execute("INSERT INTO passages VALUES('README.md',1,'searchable')")
        assert run(["backup", str(backup)]) == 0
        assert db.execute("SELECT status FROM assignments").fetchone() == ("running",)
    data = (backup / "airsign-bot" / NAME).read_bytes()
    assert b"opaque-ticket-marker" not in data and b"opaque-session-marker" not in data
    assert run(["backup", str(backup)]) == 1
    assert run(["restore", str(backup), str(staging)]) == 0
    monkeypatch.setenv("XDG_STATE_HOME", str(staging))
    with open_cache() as restored:
        db = restored._db
        assert db.execute("SELECT fingerprint FROM advisory_state").fetchone() == (
            "sample",
        )
        assert db.execute("SELECT consent FROM agents").fetchone() == ("disabled",)
        assert db.execute(
            "SELECT status,ticket,deadline,session FROM assignments"
        ).fetchone() == ("cancelled", None, None, None)
        assert not db.execute("SELECT * FROM reservations").fetchall()
        assert db.execute(
            "SELECT line FROM passages WHERE passages MATCH 'searchable'"
        ).fetchone() == (1,)


def test_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    destination = tmp_path / "new"
    args = ["backup", str(destination)]
    assert run([]) == 2
    assert run(args) == 1
    with open_cache() as cache:
        cache._db.execute("PRAGMA user_version=6")
    assert run(args) == 1
    path = tmp_path / "airsign-bot" / NAME
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=5")
        db.execute("DELETE FROM repositories")
    assert run(args) == 1
    real = path.rename(path.with_suffix(".old"))
    path.symlink_to(real)
    assert run(args) == 1
    assert run(["backup", "relative"]) == 1
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert run(args) == 2 and not destination.exists()


@pytest.mark.parametrize(
    "statement",
    [
        "DROP TABLE advisory_state",
        "CREATE TRIGGER keep_access BEFORE UPDATE ON agents BEGIN SELECT RAISE(IGNORE); END",
    ],
)
def test_schema_drift_before_output(tmp_path: Path, statement: str) -> None:
    with open_cache() as cache:
        cache._db.execute(statement)
    target = tmp_path / "backup"
    assert run(["backup", str(target)]) == 1
    assert not target.exists()


@pytest.mark.parametrize("status", ["validation_failed", "evidence_unverified"])
def test_recovery_preserves_terminal_handoff(tmp_path: Path, status: str) -> None:
    from airsign_bot.domain import REPO_ID

    with open_cache() as cache, cache._db as db:
        db.execute("INSERT INTO agents VALUES('agent',1,'active','{}',?)", (REPO_ID,))
        db.execute(
            "INSERT INTO assignments VALUES('run','agent','{}','{}',?,1,NULL,NULL,NULL)",
            (status,),
        )
    target = tmp_path / "backup"
    assert run(["backup", str(target)]) == 0
    with sqlite3.connect(target / "airsign-bot" / NAME) as saved:
        assert saved.execute("SELECT status FROM assignments").fetchone() == (status,)
