import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest

from airsign_bot import domain as d
from airsign_bot.storage import MIGRATIONS, migrate, open_cache


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return tmp_path / "airsign-bot" / "workbench.sqlite3"


def source(revision: int = 1) -> d.Source:
    return d.Source(
        kind="issues", number=1, github_id=42, revision=revision, state="open"
    )


def draft(target: d.Source) -> d.ActionProposal:
    return d.ActionProposal(target=target, operation="label", body_digest="a" * 64)


def test_migration(path: Path) -> None:
    path.parent.mkdir(mode=0o700)
    db = sqlite3.connect(path)
    s = source()
    try:
        db.executescript(MIGRATIONS[0])
        db.execute("PRAGMA user_version=1")
        db.execute(
            "INSERT INTO records VALUES(?,?,?,?)",
            (d.REPO_ID, str(s.id), "Source", s.model_dump_json()),
        )
        db.commit()
        with open_cache() as cache:
            assert cache.get(d.Source, s.id) == s
            assert cache._db.execute("PRAGMA foreign_keys").fetchone() == (1,)
            assert cache._db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert cache._db.execute("SELECT count(*) FROM receipts").fetchone() == (0,)
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
        db.execute("PRAGMA user_version=6")
        with pytest.raises(ValueError):
            migrate(db)
        assert db.execute("PRAGMA user_version").fetchone() == (6,)
    finally:
        db.close()


def test_records(path: Path) -> None:
    s = source()
    agent = d.AgentIdentity(adapter="local")
    user = d.Contributor(github_id=3)
    task = d.Task(source_id=s.id, assignee_id=user.id)
    brief = d.TaskBrief(task_id=task.id, scope_digest="f" * 64)
    run = d.AgentRun(
        task_id=task.id, agent_id=agent.id, adapter_state="synthetic-private-marker"
    )
    handoff = d.Handoff(run_id=run.id, recipient_id=agent.id, brief_id=brief.id)
    artifact = d.ArtifactReference(source_id=s.id, digest="b" * 64)
    evidence = d.Evidence(
        artifact_id=artifact.id,
        observer_id=agent.id,
        classification="observed",
        method="api",
    )
    with open_cache() as cache:
        with pytest.raises(KeyError):
            cache.save(task)
        for record in (
            s,
            agent,
            user,
            task,
            brief,
            run,
            handoff,
            artifact,
            evidence,
            d.Task(source_id=s.id),
        ):
            cache.save(record)
        with pytest.raises(KeyError):
            cache.save(d.Task(source_id=agent.id))
        with pytest.raises(ValueError):
            cache.save(draft(s))
        with pytest.raises(ValueError):
            cache.save(source().model_copy(update={"repository_id": 123}))
        with pytest.raises(sqlite3.IntegrityError):
            cache._db.execute("INSERT INTO records VALUES(123,'x','Task','{}')")
        cache._db.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            cache._db.execute(
                "INSERT INTO links VALUES(?,?,?)", (d.REPO_ID, str(agent.id), "missing")
            )
        cache._db.rollback()
    assert b"synthetic-private-marker" not in path.read_bytes()
    with open_cache() as cache:
        assert cache.get(d.AgentRun, run.id).adapter_state is None
        assert cache.get(d.Handoff, handoff.id) == handoff
        assert cache.get(d.Evidence, evidence.id) == evidence


def test_replay_and_rebuild(path: Path) -> None:
    s = source()
    p = draft(s)
    event = uuid4()
    with open_cache() as cache:
        with pytest.raises(ValueError):
            cache.propose(event, p)
        cache.save(s)
        assert cache.propose(event, p) == p
    with open_cache() as cache:
        assert cache.propose(event, draft(s)) == p
        with pytest.raises(ValueError):
            cache.propose(event, p.model_copy(update={"operation": "comment"}))
        with pytest.raises(ValueError):
            cache.propose(uuid4(), p.advance("selected"))
        with pytest.raises(sqlite3.IntegrityError):
            cache.propose(uuid4(), p)
        cache.save(source(2))
        with pytest.raises(ValueError):
            cache.save(source())
        with pytest.raises(ValueError):
            cache.propose(uuid4(), draft(s))
        assert cache.propose(event, draft(s)) == p
    path.unlink()
    with open_cache() as cache:
        assert cache.latest("issues", 42) is None
        cache.save(s)
        assert cache.latest("issues", 42) == s


def test_racing_receipts(path: Path) -> None:
    s = source()
    event = uuid4()
    with open_cache() as cache:
        cache.save(s)

    def submit(_: int) -> d.ActionProposal:
        with open_cache() as other:
            return other.propose(event, draft(s))

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(submit, range(6)))
    assert len({p.id for p in results}) == 1
    with open_cache() as cache:
        assert cache._db.execute("SELECT count(*) FROM receipts").fetchone() == (1,)


def test_relative_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", "relative")
    with pytest.raises(ValueError), open_cache():
        pytest.fail("opened relative path")


def test_upgrade_from_ledger(path: Path) -> None:
    path.parent.mkdir(mode=0o700)
    db = sqlite3.connect(path)
    try:
        db.executescript(MIGRATIONS[0] + MIGRATIONS[1])
        db.execute("PRAGMA user_version=2")
        db.execute(
            "INSERT INTO records VALUES(?,?,?,?)",
            (d.REPO_ID, "draft", "ActionProposal", "{}"),
        )
        db.execute("INSERT INTO receipts VALUES(?,?,?)", (d.REPO_ID, "event", "draft"))
        db.commit()
        migrate(db)
        assert db.execute("SELECT proposal_id FROM receipts").fetchone() == ("draft",)
        assert db.execute("SELECT count(*) FROM passages").fetchone() == (0,)
    finally:
        db.close()
