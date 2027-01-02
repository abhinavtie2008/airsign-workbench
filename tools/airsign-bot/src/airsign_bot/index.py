"""Single-repository, atomic FTS5 snapshot of reviewed public paths."""

import base64
import re
import sqlite3
from fnmatch import fnmatchcase

from .domain import REPO, REPO_ID, now
from .events import SHA, positive
from .github import Reader, ReadFailure, Row, safe_path

type Edge = tuple[str, str, str]
ROOT_FILES = {"README.md", "SECURITY.md", "CONTRIBUTING.md"}
DENY = ("*secret*", "*credential*", "*private*", "*token*", "*.pem", "*.key", "*.env*")


def allowed(path: str, exclusions: tuple[str, ...], include_bot: bool = False) -> bool:
    if any(fnmatchcase(path.lower(), p.lower()) for p in DENY + exclusions):
        return False
    if any(part.startswith(".") for part in path.split("/")):
        return False
    return (
        path in ROOT_FILES
        or (
            include_bot
            and (
                (
                    path.startswith(
                        (
                            "tools/airsign-bot/src/airsign_bot/",
                            "tools/airsign-bot/tests/",
                        )
                    )
                    and path.endswith(".py")
                )
                or path
                in {
                    "tools/airsign-bot/" + name + ".md"
                    for name in (
                        "README",
                        "POLICY",
                        "CONNECTOR",
                        "EVENTS",
                        "READINESS",
                        "OPERATIONS",
                    )
                }
            )
        )
        or (path.startswith("docs/") and path.endswith(".md"))
        or (path.startswith(("runtime/", "tests/")) and path.endswith(".py"))
    )


def head(client: Reader) -> tuple[str, str]:
    branch = client.repo["default_branch"]
    sha = client.one("branch", ref=branch)["commit"]["sha"]
    if not SHA.fullmatch(sha):
        raise ReadFailure("invalid")
    return branch, sha


def graph(client: Reader, previous: dict[int, str]) -> tuple[set[Edge], bool]:
    edges: set[Edge] = set()
    for kind in ("issues", "pulls"):
        page = client.rest(kind)
        if not page.complete:
            raise ReadFailure("partial")
        for row in page.rows:
            if kind == "issues" and "pull_request" in row:
                continue
            origin = ("issue:" if kind == "issues" else "pr:") + str(
                positive(row["number"])
            )
            if row.get("user"):
                edges.add(
                    (
                        origin,
                        "contributor:" + str(positive(row["user"]["id"])),
                        "author",
                    )
                )
            for user in row["assignees"]:
                edges.add(
                    (origin, "contributor:" + str(positive(user["id"])), "assigned")
                )
            if kind == "issues":
                continue
            sha = row["head"]["sha"]
            if row.get("merge_commit_sha") and row.get("merged_at"):
                merged = row["merge_commit_sha"]
                if not SHA.fullmatch(merged):
                    raise ReadFailure("invalid")
                edges.add((origin, "commit:" + merged, "merged"))
            if not SHA.fullmatch(sha):
                raise ReadFailure("invalid")
            edges.add((origin, "commit:" + sha, "head"))
    page = client.rest("runs", until=max(previous, default=None))
    if not page.complete and not page.windowed:
        raise ReadFailure("partial")
    history = previous.copy() if page.windowed else {}
    for run in page.rows:
        number = positive(run["id"])
        if not SHA.fullmatch(run["head_sha"]):
            raise ReadFailure("invalid")
        history[number] = run["head_sha"]
    for number in sorted(history, reverse=True)[:500]:
        edges.add((f"workflow:{number}", "commit:" + history[number], "head"))
    return edges, page.windowed or len(history) > 500


class Index:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def status(self, current: tuple[str, str] | None = None) -> Row:
        row = self.db.execute(
            "SELECT branch,sha,indexed_at FROM index_head WHERE repo=?", (REPO_ID,)
        ).fetchone()
        if not row:
            return {"status": "empty"}
        return {
            "status": "unknown"
            if not current
            else "current"
            if row[:2] == current
            else "stale",
            "branch": row[0],
            "source_sha": row[1],
            "indexed_at": row[2],
        }

    def sync(
        self,
        client: Reader,
        exclusions: tuple[str, ...] = (),
        *,
        include_bot: bool = False,
    ) -> Row:
        if client.repo.get("private") is not False:
            raise ReadFailure("access")
        branch, sha = head(client)
        tree = client.one("tree", ref=sha)["tree"]
        before = self.status()
        old = dict(self.db.execute("SELECT path,blob FROM indexed_files"))
        files: dict[str, str] = {}
        changes: dict[str, list[str]] = {}
        for item in tree:
            path = item["path"]
            if item["mode"] not in {"100644", "100755"} or not allowed(
                path, exclusions, include_bot
            ):
                continue
            safe_path(path)
            blob = item["sha"]
            if (
                path in files
                or not SHA.fullmatch(blob)
                or item["size"] > 262144
                or len(files) >= 128
            ):
                raise ReadFailure("partial")
            files[path] = blob
            if old.get(path) == blob:
                continue
            obj = client.one("content", path=path, ref=sha)
            if (
                obj["sha"] != blob
                or obj["path"] != path
                or obj["type"] != "file"
                or obj["encoding"] != "base64"
            ):
                raise ReadFailure("invalid")
            raw = base64.b64decode(obj["content"].replace("\n", ""), validate=True)
            if len(raw) != item["size"] or b"\x00" in raw:
                raise ReadFailure("invalid")
            changes[path] = raw.decode().splitlines()
        previous = {
            int(source.split(":")[1]): target.split(":")[1]
            for source, target in self.db.execute(
                "SELECT origin,target FROM edges WHERE repo=? AND origin LIKE 'workflow:%' AND relation='head'",
                (REPO_ID,),
            )
        }
        edges, limited = graph(client, previous)
        edges.update(("commit:" + sha, "file:" + path, "contains") for path in files)
        if (
            head(client) != (branch, sha)
            or client.one("repo").get("default_branch") != branch
        ):
            raise ReadFailure("partial")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if before != self.status() or old != dict(
                self.db.execute("SELECT path,blob FROM indexed_files")
            ):
                raise ReadFailure("partial")
            self.db.execute(
                "INSERT INTO index_head VALUES(?,?,?,?) ON CONFLICT(repo) DO UPDATE SET branch=excluded.branch,sha=excluded.sha,indexed_at=excluded.indexed_at",
                (REPO_ID, branch, sha, now().isoformat()),
            )
            for path in old.keys() - files.keys() | changes.keys():
                self.db.execute("DELETE FROM passages WHERE path=?", (path,))
                self.db.execute("DELETE FROM indexed_files WHERE path=?", (path,))
            for path, lines in changes.items():
                self.db.execute(
                    "INSERT INTO indexed_files VALUES(?,?,?)",
                    (path, files[path], REPO_ID),
                )
                self.db.executemany(
                    "INSERT INTO passages VALUES(?,?,?)",
                    (
                        (path, i, line)
                        for i, line in enumerate(lines, 1)
                        if line.strip()
                    ),
                )
            self.db.execute("DELETE FROM edges WHERE repo=?", (REPO_ID,))
            self.db.executemany(
                "INSERT INTO edges VALUES(?,?,?,?)",
                ((REPO_ID, *edge) for edge in edges),
            )
        return {
            **self.status((branch, sha)),
            "files": len(files),
            "updated": len(changes),
            "edges": len(edges),
            "workflow_history": "recent_window" if limited else "complete",
        }

    def neighbors(self, node: str) -> list[Edge]:
        return self.db.execute(
            """
        WITH graph AS (
          SELECT origin,target,relation FROM edges WHERE repo=? UNION
          SELECT child,parent,'references' FROM links WHERE repo=? UNION
          SELECT record_id,CASE kind WHEN 'issues' THEN 'issue:' WHEN 'pull' THEN 'pr:'
            WHEN 'actions/runs' THEN 'workflow:' ELSE 'discussion:' END ||
            substr(url,length(rtrim(url,'0123456789'))+1),'source' FROM snapshots WHERE repo=? UNION
          SELECT id,'contributor:' || json_extract(data,'$.github_id'),'identity' FROM records
            WHERE repo=? AND kind='Contributor'
        )
        SELECT * FROM graph WHERE origin=? OR target=? ORDER BY 1,2,3 LIMIT 200
        """,
            (REPO_ID, REPO_ID, REPO_ID, REPO_ID, node, node),
        ).fetchall()

    def search(self, phrase: str, prefix: str = "") -> Row:
        if not re.search(r"\w", phrase) or len(phrase) > 160 or len(prefix) > 512:
            raise ValueError("invalid search")
        result = self.status()
        rows = self.db.execute(
            """
          SELECT path,line FROM passages WHERE passages MATCH ?
          AND substr(path,1,length(?))=? AND instr(text,?)>0
          ORDER BY path,CAST(line AS INTEGER) LIMIT 50
        """,
            ('"' + phrase.replace('"', '""') + '"', prefix, prefix, phrase),
        )
        result["hits"] = [
            {
                "path": path,
                "line": line,
                "evidence": "indexed_text",
                "url": f"https://github.com/{REPO}/blob/{result['source_sha']}/{path}#L{line}",
            }
            for path, line in rows
        ]
        return result
