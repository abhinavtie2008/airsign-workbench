"""Local coordination contracts. They cannot authorize work in the runtime."""

import json
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from .domain import REPO_ID, now, utc
from .events import digest
from .github import Row

type Role = Literal["implementer", "tester", "reviewer"]
type Provider = Literal["local", "claude", "codex", "gemini", "copilot", "other"]
type Operation = Literal[
    "submit_plan",
    "report_progress",
    "attach_evidence_reference",
    "request_review",
    "request_action",
    "submit_handoff",
]
type Test = Literal["pytest", "unittest", "ruff", "mypy", "docs", "manual"]
type SHA = Annotated[str, Field(pattern="^[a-f0-9]{40}$")]
type Paths = Annotated[tuple[str, ...], Field(max_length=32)]
type Numbers = Annotated[tuple[PositiveInt, ...], Field(max_length=12)]
RESTRICTED = (
    ".github/",
    ".airsign",
    "security.md",
    "docs/security.md",
    ".git/",
    "codeowners",
)
# Refused at any depth, not only at the repository root.
PRIVATE_NAMES = frozenset(
    {"planning", "secrets", "credentials", "security.md", "codeowners"}
)
ACTIVE = ("invited", "running", "awaiting_input")


def path_key(path: str) -> str:
    parts = path.split("/")
    if (
        len(path) > 200
        or path.casefold().startswith(RESTRICTED)
        or any(
            not re.fullmatch("[A-Za-z0-9_-][A-Za-z0-9_.-]*", p)
            or p.endswith(".")
            or p.lower() in PRIVATE_NAMES
            for p in parts
        )
        or path.lower().endswith((".pem", ".key", ".env", ".p12"))
    ):
        raise ValueError("restricted path")
    return path.casefold()


def overlaps(a: str, b: str) -> bool:
    """True when two path keys are equal or one is inside the other."""
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class Profile(Contract):
    provider: Provider
    version: str = Field(pattern=r"^\d{1,5}\.\d{1,5}(\.\d{1,5})?$")
    adapter: Literal["mcp-stdio"]
    capabilities: tuple[Role, ...] = Field(min_length=1, max_length=3)
    consent: Literal[True]


class Brief(Contract):
    schema_version: Literal[1]
    repository: Literal["abhinavtie2008/airsign-workbench"]
    agent: UUID
    issue: PositiveInt
    role: Role
    paths: Paths = Field(min_length=1)
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=6)
    checks: tuple[Test, ...] = Field(min_length=1, max_length=6)
    acceptance: Numbers = Field(min_length=1)
    dependencies: Numbers = ()
    pull: PositiveInt | None = None
    discussion: PositiveInt | None = None
    expires_at: datetime

    @model_validator(mode="after")
    def bounded(self) -> Self:
        utc(self.expires_at)
        if (
            len({path_key(p) for p in self.paths}) != len(self.paths)
            or self.issue in self.dependencies
            or "submit_handoff" not in self.operations
            or (self.role != "implementer" and "request_action" in self.operations)
        ):
            raise ValueError("invalid scope")
        return self


@dataclass(frozen=True)
class Connection:
    run: str
    session: str


@dataclass
class Coordinator:
    db: sqlite3.Connection
    owner: int

    def register(self, profile: Profile) -> str:
        if type(self.owner) is not int or self.owner < 1:
            raise ValueError("identity required")
        agent = str(uuid4())
        with self.db:
            self.db.execute(
                "INSERT INTO agents VALUES(?,?,?,?,?)",
                (agent, self.owner, "active", profile.model_dump_json(), REPO_ID),
            )
        return agent

    def profile(self, agent: str) -> Profile:
        row = self.db.execute(
            "SELECT profile FROM agents WHERE agent=? AND owner=? AND consent='active' AND repo=?",
            (agent, self.owner, REPO_ID),
        ).fetchone()
        if not row:
            raise ValueError("agent unavailable")
        return Profile.model_validate_json(row[0])

    def finish(self, run: str, state: str) -> None:
        self.db.execute(
            "UPDATE assignments SET status=?, ticket=NULL, session=NULL WHERE run=? AND agent IN (SELECT agent FROM agents WHERE owner=?)",
            (state, run, self.owner),
        )
        self.db.execute(
            "DELETE FROM reservations WHERE run IN (SELECT run FROM assignments WHERE status IN ('cancelled','completed','timed_out','validation_failed','evidence_unverified'))"
        )

    def manage(self, agent: str, op: str) -> Row:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.expire()
            row = self.db.execute(
                "SELECT consent,profile FROM agents WHERE agent=? AND owner=?",
                (agent, self.owner),
            ).fetchone()
            if not row:
                raise ValueError("unknown owner")
            if op == "export":
                runs = [
                    {
                        "run": r,
                        "brief": json.loads(b),
                        "context": json.loads(c),
                        "status": "evidence_unverified" if s == "completed" else s,
                        "reports": [
                            [k, json.loads(v)]
                            for k, v in self.db.execute(
                                "SELECT kind,payload FROM reports WHERE run=? ORDER BY rowid",
                                (r,),
                            )
                        ],
                    }
                    for r, b, c, s in self.db.execute(
                        "SELECT run,brief,context,status FROM assignments WHERE agent=?",
                        (agent,),
                    )
                ]
                return {
                    "agent": agent,
                    "owner": self.owner,
                    "consent": row[0],
                    "profile": json.loads(row[1]),
                    "runs": runs,
                }
            if op == "delete":
                self.db.execute("DELETE FROM agents WHERE agent=?", (agent,))
            elif op in {"disable", "revoke"}:
                if row[0] == "revoked":
                    raise ValueError("already revoked")
                for r, s in self.db.execute(
                    "SELECT run,status FROM assignments WHERE agent=?", (agent,)
                ).fetchall():
                    if s in ACTIVE:
                        self.finish(r, "cancelled")
                self.db.execute(
                    "UPDATE agents SET consent=? WHERE agent=?",
                    ("revoked" if op == "revoke" else "disabled", agent),
                )
            else:
                raise ValueError("unsupported operation")
            return {"result": op}

    def expire(self) -> None:
        self.db.execute(
            "UPDATE assignments SET status='awaiting_input',session=NULL WHERE status='running' AND deadline<=?",
            (int(now().timestamp()),),
        )
        self.db.execute(
            "UPDATE assignments SET status='timed_out',session=NULL,ticket=NULL WHERE expires<=? AND status IN ('running','awaiting_input','invited')",
            (int(now().timestamp()),),
        )
        self.db.execute(
            "DELETE FROM reservations WHERE run IN (SELECT run FROM assignments WHERE status='timed_out')"
        )

    def assign(self, brief: Brief, context: Row) -> Row:
        run = str(uuid4())
        deadline = int(brief.expires_at.timestamp())
        remaining = deadline - int(now().timestamp())
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.expire()
            if (
                not 0 < remaining <= 86400
                or brief.role not in self.profile(str(brief.agent)).capabilities
            ):
                raise ValueError("invalid lease")
            for (raw,) in self.db.execute(
                "SELECT brief FROM assignments WHERE status IN ('running','awaiting_input','invited')"
            ):
                other = Brief.model_validate_json(raw)
                if other.issue == brief.issue and (
                    other.agent == brief.agent
                    or other.role == brief.role == "implementer"
                ):
                    raise ValueError("active assignment")
            wanted = (
                [path_key(p) for p in brief.paths]
                if brief.role == "implementer"
                else []
            )
            if any(
                overlaps(path, held)
                for (held,) in self.db.execute("SELECT path FROM reservations")
                for path in wanted
            ):
                raise ValueError("reserved path")
            self.db.execute(
                "INSERT INTO assignments(run,agent,brief,context,status,expires) VALUES(?,?,?,?,'invited',?)",
                (
                    run,
                    str(brief.agent),
                    brief.model_dump_json(),
                    json.dumps(context),
                    deadline,
                ),
            )
            self.db.executemany(
                "INSERT INTO reservations VALUES(?,?)",
                [(path, run) for path in wanted],
            )
        return {
            "run": run,
            "branch": f"feat/{brief.issue}-{run}",
            "worktree": f"work-{run}",
        }

    def status(self, run: str) -> Row:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.expire()
            target = self.db.execute(
                "SELECT brief FROM assignments JOIN agents USING(agent) WHERE owner=? AND run=? AND repo=?",
                (self.owner, run, REPO_ID),
            ).fetchone()
            if not target:
                raise ValueError("unknown task")
            issue = Brief.model_validate_json(target[0]).issue
            tasks: list[Row] = []
            assessments: dict[str, set[str]] = {}
            for key, raw, state, context, payload in self.db.execute(
                """SELECT run,brief,status,context,payload FROM assignments JOIN agents USING(agent)
                LEFT JOIN (SELECT run,payload FROM reports WHERE kind='submit_handoff') USING(run)
                WHERE owner=? AND repo=? AND json_extract(brief,'$.issue')=?
                ORDER BY run""",
                (self.owner, REPO_ID, issue),
            ):
                b = Brief.model_validate_json(raw)
                task: Row = {
                    "run": key,
                    "role": b.role,
                    "status": "evidence_unverified" if state == "completed" else state,
                    "dependencies": b.dependencies,
                    "observed": json.loads(context).get("observed"),
                }
                if payload:
                    handoff = json.loads(payload)
                    sha = handoff["commit"]
                    assessments.setdefault(sha, set()).add(handoff["assessment"])
                    task.update(commit=sha, assessment=handoff["assessment"])
                tasks.append(task)
            return {
                "issue": issue,
                "tasks": tasks,
                "disagreements": sorted(
                    k for k, v in assessments.items() if len(v) > 1
                ),
                "requires_human_review": True,
            }

    def control(self, run: str, op: str) -> Row:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.expire()
            row = self.db.execute(
                "SELECT agent,status FROM assignments WHERE run=?", (run,)
            ).fetchone()
            if not row or row[1] not in ACTIVE:
                raise ValueError("inactive task")
            self.profile(row[0])
            if op == "cancel":
                self.finish(run, "cancelled")
            elif op == "disconnect":
                self.db.execute(
                    "UPDATE assignments SET ticket=NULL,session=NULL,status='awaiting_input' WHERE run=?",
                    (run,),
                )
            elif op == "connect":
                ticket = secrets.token_urlsafe(32)
                self.db.execute(
                    "UPDATE assignments SET ticket=?,deadline=?,session=NULL,status='invited' WHERE run=?",
                    (digest(ticket), int(now().timestamp()) + 300, run),
                )
                return {"ticket": ticket}
            else:
                raise ValueError("unknown control")
            return {"result": op}


def emergency_stop(db: sqlite3.Connection) -> None:
    """OS-account emergency brake. No registration, readout or resume authority."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "UPDATE agents SET consent='revoked' WHERE repo=? AND consent='active'",
            (REPO_ID,),
        )
        db.execute(
            """UPDATE assignments SET ticket=NULL,deadline=NULL,session=NULL,
                   status=CASE WHEN status IN ('invited','running','awaiting_input') THEN 'cancelled' ELSE status END
                   WHERE agent IN (SELECT agent FROM agents WHERE repo=?)""",
            (REPO_ID,),
        )
        db.execute(
            "DELETE FROM reservations WHERE run IN (SELECT run FROM assignments WHERE status='cancelled')"
        )


def accept(db: sqlite3.Connection, ticket: str) -> Connection:
    with db:
        db.execute("BEGIN IMMEDIATE")
        stamp = int(now().timestamp())
        row = db.execute(
            "SELECT run FROM assignments JOIN agents USING(agent) WHERE ticket=? AND deadline>? AND expires>? AND consent='active' AND status='invited' AND repo=?",
            (digest(ticket), stamp, stamp, REPO_ID),
        ).fetchone()
        if not row:
            raise ValueError("invalid ticket")
        session = secrets.token_hex(32)
        db.execute(
            "UPDATE assignments SET session=?,ticket=NULL,status='running',deadline=min(expires,?) WHERE run=?",
            (session, stamp + 900, row[0]),
        )
        return Connection(row[0], session)
