"""Owner-managed, workspace-scoped public keys for the Linux fixture."""

import base64
import hashlib
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from . import recovery

REQUEST_ID = re.compile(
    r"[0-9a-f]{48}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
    re.ASCII | re.IGNORECASE,
)


def identity(public):
    fields = public.split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519" or len(public.splitlines()) != 1:
        raise ValueError("Expected one Ed25519 public key")
    blob = base64.b64decode(fields[1], validate=True)
    if len(blob) != 51 or not blob.startswith(
        b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
    ):
        raise ValueError("Invalid Ed25519 public key")
    fingerprint = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return "SHA256:" + fingerprint, " ".join(fields[:2])


@dataclass(frozen=True)
class Grant:
    workspace: str
    name: str
    fingerprint: str
    public: str
    enrollment: str


@dataclass(frozen=True)
class Review:
    grant: Grant
    request_id: str
    proposal_sha256: str


class EnrollmentChanged(ValueError):
    pass


class Roster:
    def __init__(self, root, directory, *, create=True):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir() or not directory.is_absolute():
            raise ValueError("Expected a workspace and absolute state directory")
        if directory.resolve().is_relative_to(self.root):
            raise ValueError("Keep reviewer state outside the workspace")
        self.directory = directory
        if create:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "reviewers.sqlite3"

    def _check_directory(self):
        info = self.directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("Reviewer directory must be private and owner-controlled")

    def _check_database(self):
        info = self.path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("Unsafe reviewer database")

    @contextmanager
    def _transaction(self):
        self._check_directory()
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        self._check_database()
        db = sqlite3.connect(self.path, timeout=3)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS reviewers(
                    workspace TEXT NOT NULL, name TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    public TEXT NOT NULL, enrollment TEXT NOT NULL,
                    PRIMARY KEY(workspace,name), UNIQUE(workspace,fingerprint))""")
                db.execute("""CREATE TABLE IF NOT EXISTS review_history(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    workspace TEXT NOT NULL, recorded_at TEXT NOT NULL,
                    event TEXT NOT NULL, reviewer TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, enrollment TEXT NOT NULL,
                    request_id TEXT, proposal_sha256 TEXT, action TEXT,
                    UNIQUE(workspace,request_id,event))""")
                columns = db.execute("PRAGMA table_info(review_history)")
                if "block_reason" not in {row[1] for row in columns}:
                    db.execute(
                        "ALTER TABLE review_history ADD COLUMN block_reason TEXT"
                    )
                db.execute("""CREATE TABLE IF NOT EXISTS review_recovery(
                    workspace TEXT NOT NULL, request_id TEXT NOT NULL,
                    proposal_sha256 TEXT NOT NULL, root TEXT NOT NULL, identity TEXT NOT NULL,
                    before_hash TEXT NOT NULL, after_hash TEXT NOT NULL,
                    PRIMARY KEY(workspace,request_id))""")
                yield db
        finally:
            db.close()

    def enroll(self, name, public):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name):
            raise ValueError("Expected a lowercase reviewer name")
        fingerprint, canonical = identity(public)
        grant = Grant(
            str(self.root), name, fingerprint, canonical, secrets.token_hex(24)
        )
        with self._transaction() as db:
            try:
                db.execute(
                    "INSERT INTO reviewers VALUES(?,?,?,?,?)",
                    (grant.workspace, name, fingerprint, canonical, grant.enrollment),
                )
            except sqlite3.IntegrityError:
                raise ValueError("Reviewer name or key already enrolled") from None
            self._append(db, "enrolled", grant)

    def revoke(self, name):
        with self._transaction() as db:
            row = db.execute(
                "DELETE FROM reviewers WHERE workspace=? AND name=? RETURNING *",
                (str(self.root), name),
            ).fetchone()
            if row is None:
                raise ValueError("Reviewer not enrolled in this workspace")
            self._append(db, "revoked", Grant(*row))

    def _append(self, db, event, grant, review=None):
        if grant.workspace != str(self.root):
            raise ValueError("Workspace mismatch")
        db.execute(
            """INSERT INTO review_history(
            workspace,recorded_at,event,reviewer,fingerprint,enrollment,
            request_id,proposal_sha256,action) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                grant.workspace,
                datetime.now(UTC).isoformat(),
                event,
                grant.name,
                grant.fingerprint,
                grant.enrollment,
                review.request_id if review else None,
                review.proposal_sha256 if review else None,
                "fixture.normalize_whitespace.v1" if review else None,
            ),
        )

    def gate_event(
        self, request_id, digest, operation, event, grant=None, *, block_reason=None
    ):
        """Append a closed set of fixture events without saving tool payloads."""
        if event == "gate_blocked":
            if block_reason not in {
                "unexpected_response",
                "policy_denied",
                "mixed_tools",
                "check_failed",
                "disconnected",
                "timeout",
                "rejected",
                "invalid",
                "unavailable",
                "invalid_authorization",
                "enrollment_changed",
                "session_expired",
            }:
                raise ValueError("Invalid block reason")
        elif block_reason is not None:
            raise ValueError("Unexpected block reason")
        if block_reason == "mixed_tools" and operation != "unsupported":
            raise ValueError("Invalid mixed response evidence")
        if operation == "unsupported" and event != "gate_blocked":
            raise ValueError("Unsupported tools cannot be released")
        if operation not in {
            "read",
            "edit",
            "unknown",
            "unsupported",
        } or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid gate evidence")
        allowed = {
            None: {"gate_blocked", "gate_authorized"},
            "gate_authorized": {"gate_delivered", "gate_delivery_unknown"},
            "gate_delivered": {"tool_reported_success", "tool_reported_error"},
            "tool_reported_success": {
                "effect_edit_matched" if operation == "edit" else "effect_unchanged",
                "effect_mismatch",
                "effect_unavailable",
            },
            "tool_reported_error": {
                "effect_unchanged",
                "effect_mismatch",
                "effect_unavailable",
            },
        }
        with self._transaction() as db:
            prior = db.execute(
                """SELECT event,proposal_sha256,action FROM review_history
                WHERE workspace=? AND request_id=? ORDER BY sequence DESC LIMIT 1""",
                (str(self.root), str(request_id)),
            ).fetchone()
            action = "fixture.gate." + operation
            if event not in allowed.get(prior[0] if prior else None, set()) or (
                prior and prior[1:] != (digest, action)
            ):
                raise ValueError("Invalid gate transition")
            db.execute(
                """INSERT INTO review_history(
                workspace,recorded_at,event,reviewer,fingerprint,enrollment,
                request_id,proposal_sha256,action,block_reason) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(self.root),
                    datetime.now(UTC).isoformat(),
                    event,
                    "fixture-reviewer" if grant else "controller",
                    grant.fingerprint if grant else "",
                    grant.enrollment if grant else "",
                    str(request_id),
                    digest,
                    action,
                    block_reason,
                ),
            )

    def save_decision(self, decision, digest):
        """Persist only a validated simulation receipt and the scripted frame digest."""
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS gate_decisions(
                workspace TEXT NOT NULL, session TEXT NOT NULL, step INTEGER NOT NULL,
                action_id TEXT NOT NULL, digest TEXT NOT NULL, receipt TEXT NOT NULL,
                PRIMARY KEY(workspace, session, step), UNIQUE(workspace, action_id))""")
            db.execute(
                "INSERT INTO gate_decisions VALUES(?,?,?,?,?,?)",
                (
                    str(self.root),
                    str(decision.binding.session_id),
                    decision.sequence,
                    str(decision.action_id),
                    digest,
                    decision.model_dump_json(),
                ),
            )

    def history(self, request_id=None):
        if request_id is None:
            with self._transaction() as db:
                return self._history_rows(db)
        if not REQUEST_ID.fullmatch(request_id):
            raise ValueError("Expected a full action UUID or signed request ID")
        return self._read_history(request_id=request_id.lower())

    def recent(self, limit, *, attention=False):
        if not 1 <= limit <= 50:
            raise ValueError("Expected a recent action count from 1 to 50")
        return self._read_history(limit=limit, attention=attention)

    def _read_history(self, *, request_id=None, limit=None, attention=False):
        try:
            self._check_directory()
            self._check_database()
        except FileNotFoundError:
            return []
        # Browsing actions must never initialize or migrate reviewer state.
        with closing(
            sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=3)
        ) as db:
            if limit is not None:
                return self._recent_rows(db, limit, attention)
            return self._history_rows(db, request_id)

    def _recent_rows(self, db, limit, attention):
        columns = {row[1] for row in db.execute("PRAGMA table_info(review_history)")}
        if not columns:
            return []
        # Filter complete action groups before limiting. A later file check
        # must not hide a tool error or push an older refusal off the list.
        query = """
            WITH latest AS (
                SELECT MAX(sequence) AS seq, MAX(event='tool_reported_error') AS tool_error
                FROM review_history
                WHERE workspace=? AND request_id IS NOT NULL
                GROUP BY request_id
            )
            SELECT h.request_id,h.recorded_at,h.action,h.event,latest.tool_error,"""
        query += (
            "h.block_reason" if "block_reason" in columns else "NULL AS block_reason"
        )
        query += """
            FROM latest JOIN review_history h ON h.sequence=latest.seq
            WHERE ? = 0 OR latest.tool_error OR
                  h.event NOT IN ('effect_edit_matched', 'effect_unchanged', 'applied')
            ORDER BY latest.seq DESC LIMIT ?"""
        db.row_factory = sqlite3.Row
        rows = [
            dict(row) for row in db.execute(query, (str(self.root), attention, limit))
        ]
        for row in rows:
            if not isinstance(row["request_id"], str) or not REQUEST_ID.fullmatch(
                row["request_id"]
            ):
                raise ValueError("Invalid recorded action ID")
            try:
                stamp = datetime.fromisoformat(row["recorded_at"])
                if stamp.tzinfo is None:
                    raise ValueError
                row["recorded_at"] = stamp.astimezone(UTC).strftime(
                    "%Y-%m-%d %H:%M:%S UTC"
                )
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Invalid recorded timestamp") from None
        return rows

    def _history_rows(self, db, request_id=None):
        columns = {row[1] for row in db.execute("PRAGMA table_info(review_history)")}
        if not columns:
            return []
        query = """SELECT sequence,recorded_at,event,reviewer,fingerprint,enrollment,
                   request_id,proposal_sha256,action,"""
        query += "block_reason" if "block_reason" in columns else "NULL AS block_reason"
        query += " FROM review_history WHERE workspace=?"
        params = [str(self.root)]
        if request_id is not None:
            query += " AND request_id=?"
            params.append(request_id)
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(query + " ORDER BY sequence", params)]

    def request(self, grant, request_id, message):
        review = Review(grant, request_id, hashlib.sha256(message).hexdigest())
        with self.authorize(grant) as db:
            self._append(db, "requested", grant, review)
        return review

    def record(self, review, event):
        with self._transaction() as db:
            self.transition(db, review, event)

    def transition(self, db, review, event):
        previous = db.execute(
            """SELECT event FROM review_history
            WHERE workspace=? AND request_id=? AND enrollment=? AND proposal_sha256=?
            ORDER BY sequence DESC LIMIT 1""",
            (
                str(self.root),
                review.request_id,
                review.grant.enrollment,
                review.proposal_sha256,
            ),
        ).fetchone()
        allowed = {
            "requested": {
                "approved",
                "expired",
                "invalid_signature",
                "unavailable",
                "changed",
                "rejected",
                "disconnected",
                "timeout",
                "enrollment_changed",
            },
            "approved": {
                "applied",
                "failed",
                "stopped",
                "observed_before",
                "observed_after",
                "observed_conflict",
                "observed_unavailable",
            },
        }
        if not previous or event not in allowed.get(previous[0], set()):
            raise ValueError("Invalid review transition")
        self._append(db, event, review.grant, review)

        if previous[0] == "approved":
            db.execute(
                "DELETE FROM review_recovery WHERE workspace=? AND request_id=?",
                (str(self.root), review.request_id),
            )

    def recover(self):
        results = []
        with (
            recovery.controller_lock(self.directory, recovery=True),
            self._transaction() as db,
        ):
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT r.*,h.reviewer,h.fingerprint,h.enrollment
                FROM review_recovery r JOIN review_history h
                USING (workspace,request_id,proposal_sha256)
                WHERE r.workspace=? AND h.event='approved'
                ORDER BY h.sequence""",
                (str(self.root),),
            ).fetchall()
            for row in rows:
                grant = Grant(
                    str(self.root),
                    row["reviewer"],
                    row["fingerprint"],
                    "",
                    row["enrollment"],
                )
                review = Review(grant, row["request_id"], row["proposal_sha256"])
                event = recovery.observe(row)
                self.transition(db, review, event)
                results.append({"request_id": review.request_id, "event": event})
        return results

    def active(self):
        with self._transaction() as db:
            rows = db.execute(
                "SELECT * FROM reviewers WHERE workspace=? ORDER BY name",
                (str(self.root),),
            ).fetchall()
        grants = [Grant(*row) for row in rows]
        for grant in grants:
            if identity(grant.public) != (grant.fingerprint, grant.public):
                raise ValueError("Inconsistent reviewer identity")
        return grants

    def lookup(self, name):
        for grant in self.active():
            if grant.name == name:
                return grant
        raise ValueError("Reviewer not enrolled in this workspace")

    @contextmanager
    def authorize(self, grant):
        # Serialize the final check and fixture write with revocation across processes.
        with self._transaction() as db:
            row = db.execute(
                "SELECT * FROM reviewers WHERE workspace=? AND name=?",
                (str(self.root), grant.name),
            ).fetchone()
            if row is None or Grant(*row) != grant:
                raise EnrollmentChanged("Reviewer enrollment changed")
            yield db
