"""Disposable, per-user projection. Never a source of GitHub authority."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar
from uuid import UUID

from . import domain as d

MIGRATIONS = (
    """
    CREATE TABLE repositories(id INTEGER PRIMARY KEY CHECK(id=1518064886));
    INSERT INTO repositories VALUES (1518064886);
    CREATE TABLE records(
      repo INTEGER NOT NULL REFERENCES repositories(id),
      id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
      PRIMARY KEY(repo,id)
    );
    CREATE TABLE links(
      repo INTEGER NOT NULL, child TEXT NOT NULL, parent TEXT NOT NULL,
      PRIMARY KEY(repo,child,parent),
      FOREIGN KEY(repo,child) REFERENCES records(repo,id),
      FOREIGN KEY(repo,parent) REFERENCES records(repo,id)
    );
    CREATE TABLE snapshots(
      repo INTEGER NOT NULL, kind TEXT NOT NULL, github_id TEXT NOT NULL,
      revision INTEGER NOT NULL, record_id TEXT NOT NULL, url TEXT NOT NULL,
      PRIMARY KEY(repo,kind,github_id,revision),
      FOREIGN KEY(repo,record_id) REFERENCES records(repo,id)
    );
    """,
    """
    CREATE TABLE receipts(
      repo INTEGER NOT NULL, event_id TEXT NOT NULL, proposal_id TEXT NOT NULL,
      PRIMARY KEY(repo,event_id), UNIQUE(repo,proposal_id),
      FOREIGN KEY(repo,proposal_id) REFERENCES records(repo,id)
    );
    """,
    """
    CREATE TABLE index_head(
        repo INTEGER PRIMARY KEY REFERENCES repositories(id),
        branch TEXT NOT NULL, sha TEXT NOT NULL, indexed_at TEXT NOT NULL
    );
    CREATE TABLE indexed_files(
        path TEXT PRIMARY KEY, blob TEXT NOT NULL,
        repo INTEGER NOT NULL REFERENCES index_head(repo)
    );
    CREATE VIRTUAL TABLE passages USING fts5(path UNINDEXED, line UNINDEXED, text);
    CREATE TABLE edges(
        repo INTEGER NOT NULL REFERENCES index_head(repo),
        origin TEXT NOT NULL, target TEXT NOT NULL, relation TEXT NOT NULL,
        PRIMARY KEY(repo,origin,target,relation)
    );
    """,
    """
    CREATE TABLE advisory_state(
        repo INTEGER NOT NULL REFERENCES repositories(id),
        scope TEXT NOT NULL, key TEXT NOT NULL, fingerprint TEXT NOT NULL,
        PRIMARY KEY(repo, scope, key)
    );
    """,
    """
    CREATE TABLE agents(
        agent TEXT PRIMARY KEY, owner INTEGER NOT NULL, consent TEXT NOT NULL,
        profile TEXT NOT NULL, repo INTEGER NOT NULL REFERENCES repositories(id)
    );
    CREATE TABLE assignments(
        run TEXT PRIMARY KEY, agent TEXT NOT NULL REFERENCES agents(agent) ON DELETE CASCADE,
        brief TEXT NOT NULL, context TEXT NOT NULL, status TEXT NOT NULL,
        expires INTEGER NOT NULL, ticket TEXT UNIQUE, deadline INTEGER, session TEXT
    );
    CREATE TABLE reservations(
        path TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES assignments(run) ON DELETE CASCADE
    );
    CREATE TABLE reports(
        run TEXT NOT NULL REFERENCES assignments(run) ON DELETE CASCADE,
        kind TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(run,kind,payload)
    );
    """,
)

# Only closed schemas can cross the persistence boundary.
LINKS: dict[type[d.Record], dict[str, type[d.Record]]] = {
    d.Source: {},
    d.Contributor: {},
    d.AgentIdentity: {},
    d.Task: {"source_id": d.Source, "assignee_id": d.Contributor},
    d.TaskBrief: {"task_id": d.Task},
    d.AgentRun: {"agent_id": d.AgentIdentity, "task_id": d.Task},
    d.Handoff: {
        "run_id": d.AgentRun,
        "recipient_id": d.AgentIdentity,
        "brief_id": d.TaskBrief,
    },
    d.ArtifactReference: {"source_id": d.Source},
    d.Evidence: {"artifact_id": d.ArtifactReference, "observer_id": d.AgentIdentity},
    d.Finding: {"evidence_id": d.Evidence},
    d.ExternalFinding: {"evidence_id": d.Evidence},
    d.WorkflowResult: {"source_id": d.Source},
}
T = TypeVar("T", bound=d.Record)


def migrate(db: sqlite3.Connection) -> None:
    # Serialize version checks with upgrades, including concurrent first opens.
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= len(MIGRATIONS):
            raise ValueError("unsupported cache version")
        for migration in MIGRATIONS[version:]:
            for statement in migration.split(";"):
                if statement.strip():
                    db.execute(statement)
        db.execute(f"PRAGMA user_version={len(MIGRATIONS)}")


@contextmanager
def open_cache() -> Iterator["Cache"]:
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    if not root.is_absolute():
        raise ValueError("absolute state directory required")
    directory = root / "airsign-bot"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "workbench.sqlite3"
    if directory.is_symlink() or path.is_symlink():
        raise ValueError("linked cache refused")
    if os.name == "posix" and (
        directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077
    ):
        raise ValueError("private cache directory required")
    path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise RuntimeError("WAL unavailable")
        migrate(db)
        yield Cache(db)
    finally:
        db.close()


class Cache:
    def __init__(self, db: sqlite3.Connection):
        self._db = db

    def get(self, model: type[T], key: UUID) -> T:
        row = self._db.execute(
            "SELECT data FROM records WHERE repo=? AND id=? AND kind=?",
            (d.REPO_ID, str(key), model.__name__),
        ).fetchone()
        if row is None:
            raise KeyError("missing record or incorrect type")
        result = model.model_validate_json(row[0])
        if result.id != key:
            raise ValueError("record identity mismatch")
        return result

    def _insert(self, record: d.Record, parents: list[UUID]) -> None:
        repo = d.REPO_ID
        self._db.execute(
            "INSERT INTO records VALUES(?,?,?,?)",
            (repo, str(record.id), type(record).__name__, record.model_dump_json()),
        )
        for parent in set(parents):
            self._db.execute(
                "INSERT INTO links VALUES(?,?,?)", (repo, str(record.id), str(parent))
            )

    def save(self, record: d.Record) -> None:
        model = type(record)
        if model not in LINKS:
            raise ValueError("unsupported cache record")
        clean = model.model_validate_json(record.model_dump_json())
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            parents = []
            for field, expected in LINKS[model].items():
                key = getattr(clean, field)
                if key is not None:
                    parents.append(self.get(expected, key).id)
            if isinstance(clean, d.Source):
                latest = self.latest(clean.kind, clean.github_id)
                if latest and (
                    clean.revision <= latest.revision or clean.url != latest.url
                ):
                    raise ValueError("stale or conflicting snapshot")
            self._insert(clean, parents)
            if isinstance(clean, d.Source):
                self._db.execute(
                    "INSERT INTO snapshots VALUES(?,?,?,?,?,?)",
                    (
                        d.REPO_ID,
                        clean.kind,
                        str(clean.github_id),
                        clean.revision,
                        str(clean.id),
                        clean.url,
                    ),
                )

    def latest(self, kind: str, github_id: int) -> d.Source | None:
        row = self._db.execute(
            "SELECT record_id FROM snapshots WHERE repo=? AND kind=? AND github_id=? ORDER BY revision DESC LIMIT 1",
            (d.REPO_ID, kind, str(github_id)),
        ).fetchone()
        return self.get(d.Source, UUID(row[0])) if row else None

    def propose(self, event_id: UUID, proposal: d.ActionProposal) -> d.ActionProposal:
        """Commit one local draft with its receipt. Replays return the original."""
        draft = d.ActionProposal.model_validate_json(proposal.model_dump_json())
        if draft.state != "draft" or draft.approval is not None:
            raise ValueError("only local drafts can be cached")
        key = (d.REPO_ID, str(event_id))
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                "SELECT proposal_id FROM receipts WHERE repo=? AND event_id=?", key
            ).fetchone()
            if row:
                saved = self.get(d.ActionProposal, UUID(row[0]))
                if saved.payload_hash != draft.payload_hash:
                    raise ValueError("conflicting event replay")
                return saved
            if self.latest(draft.target.kind, draft.target.github_id) != draft.target:
                raise ValueError("current cached target required")
            self._insert(draft, [draft.target.id])
            self._db.execute(
                "INSERT INTO receipts VALUES(?,?,?)", (*key, str(draft.id))
            )
            return draft
