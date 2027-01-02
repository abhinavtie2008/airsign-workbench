"""Bounded GitHub reads. Only fixed queries and repository-relative routes."""

import http.client
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import quote, urlencode

from .domain import REPO, REPO_ID
from .events import SHA, identity

type Row = dict[str, Any]
type Status = Literal[
    "access", "missing", "throttled", "unavailable", "invalid", "partial"
]


class ReadFailure(Exception):
    def __init__(self, status: Status, reset: str | None = None):
        super().__init__(status)
        self.status = status
        self.reset = reset if reset and reset.isdecimal() else None


@dataclass(frozen=True)
class Response:
    code: int
    data: Any = field(repr=False)
    headers: dict[str, str] = field(default_factory=dict, repr=False)


class Transport(Protocol):
    def __call__(self, path: str, query: Row | None, /) -> Response: ...


class GitHub:
    """Construct only from trusted operator settings, never an event or agent."""

    def __init__(self, token: str | None = None):
        self._token = token

    @classmethod
    def local(cls) -> "GitHub":
        gh = shutil.which("gh")
        if gh:
            try:
                result = subprocess.run(  # noqa: S603 - fixed gh auth command, no payload input
                    [gh, "auth", "token", "--hostname", "github.com"],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return cls(result.stdout.decode("ascii").strip())
            except (OSError, UnicodeError, subprocess.TimeoutExpired):
                pass
        raise ReadFailure("access")

    def __call__(self, path: str, query: Row | None, /) -> Response:
        if query is not None and not self._token:
            raise ReadFailure("access")
        conn = http.client.HTTPSConnection("api.github.com", timeout=12)
        headers = {
            "User-Agent": "AirSign-Workbench",
            "Accept": "application/vnd.github+json",
        }
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        try:
            if query is None:
                if path and (
                    not path.startswith("/")
                    or "//" in path
                    or any(
                        part in {".", ".."} for part in path.split("?")[0].split("/")
                    )
                    or "%" in path.split("?")[0]
                ):
                    raise ReadFailure("invalid")
                conn.request("GET", "/repos/" + REPO + path, headers=headers)
            else:
                if query.get("query") not in QUERIES.values():
                    raise ReadFailure("invalid")
                headers["Content-Type"] = "application/json"
                conn.request("POST", "/graphql", json.dumps(query), headers)
            reply = conn.getresponse()
            raw = reply.read(4194305)
            if len(raw) > 4194304:
                raise ReadFailure("partial")
            return Response(
                reply.status,
                json.loads(raw) if reply.status == 200 else None,
                {k.lower(): v for k, v in reply.getheaders()},
            )
        except (http.client.HTTPException, OSError, ValueError):
            raise ReadFailure("unavailable") from None
        finally:
            conn.close()


# Each route declares whether it returns a single object or a paged list.
SINGLE = {
    "repo": "",
    "branch": "/branches/{ref}",
    "commit": "/commits/{ref}",
    "tree": "/git/trees/{sha}",
    "content": "/contents/{path}",
    "issue": "/issues/{n}",
    "pull": "/pulls/{n}",
    "run": "/actions/runs/{n}",
    "comment": "/issues/comments/{n}",
    "review_comment": "/pulls/comments/{n}",
}
MANY = {
    "releases": "/releases",
    "annotations": "/check-runs/{n}/annotations",
    "events": "/issues/{n}/events",
    "issues": "/issues",
    "pulls": "/pulls",
    "labels": "/labels",
    "assignees": "/assignees",
    "comments": "/issues/{n}/comments",
    "files": "/pulls/{n}/files",
    "commits": "/pulls/{n}/commits",
    "reviews": "/pulls/{n}/reviews",
    "review_comments": "/pulls/{n}/comments",
    "checks": "/commits/{sha}/check-runs",
    "statuses": "/commits/{sha}/statuses",
    "runs": "/actions/runs",
    "jobs": "/actions/runs/{n}/jobs",
}
WRAPPER = {"checks": "check_runs", "runs": "workflow_runs", "jobs": "jobs"}
PARTS = {
    "categories": "discussionCategories(first:50,after:$cursor){nodes{id name slug}",
    "discussions": "discussions(first:50,after:$cursor){nodes{id databaseId number title url body updatedAt category{id name isAnswerable} answer{id url} author{login __typename} comments{totalCount}}",
    "comments": "discussion(number:$number){comments(first:50,after:$cursor){nodes{id databaseId url body updatedAt author{login __typename} replies{totalCount}}",
}


def _query(kind: str, part: str) -> str:
    args = "$cursor:String" + (",$number:Int!" if kind == "comments" else "")
    return (
        "query("
        + args
        + '){repository(owner:"abhinavtie2008",name:"airsign-workbench"){databaseId nameWithOwner '
        + part
        + " pageInfo{hasNextPage endCursor}}"
        + ("}" if kind == "comments" else "")
        + "}}"
    )


QUERIES = {k: _query(k, v) for k, v in PARTS.items()}


@dataclass(frozen=True)
class Page:
    rows: tuple[Row, ...] = field(repr=False)
    complete: bool = True
    windowed: bool = False


def safe_path(value: str) -> str:
    if (
        not value
        or len(value) > 512
        or any(
            not re.fullmatch(r"[a-zA-Z0-9_.-]+", s) or s in {".", ".."}
            for s in value.split("/")
        )
    ):
        raise ReadFailure("invalid")
    return quote(value)


class Reader:
    def __init__(self, transport: Transport, limit: int = 5):
        if not 1 <= limit <= 20:
            raise ReadFailure("invalid")
        self._send = transport
        self.limit = limit
        self.repo = self.one("repo")

    def _fetch(self, path: str, query: Row | None = None) -> Response:
        response = self._send(path, query)
        if response.code in {502, 503, 504}:
            response = self._send(path, query)
        h = response.headers
        if response.code == 429 or (
            response.code == 403
            and (h.get("x-ratelimit-remaining") == "0" or "retry-after" in h)
        ):
            raise ReadFailure("throttled", h.get("x-ratelimit-reset"))
        if response.code in {401, 403}:
            raise ReadFailure("access")
        if response.code == 404:
            raise ReadFailure("missing")
        if response.code != 200:
            raise ReadFailure("unavailable")
        return response

    def rest(
        self,
        kind: str,
        *,
        n: int = 0,
        ref: str = "",
        path: str = "",
        until: int | None = None,
    ) -> Page:
        template = (SINGLE | MANY).get(kind)
        if (
            template is None
            or ("{n}" in template and (type(n) is not int or n <= 0))
            or ("{sha}" in template and not SHA.fullmatch(ref))
        ):
            raise ReadFailure("invalid")
        route = template.format(
            n=n,
            ref=safe_path(ref) if "{ref}" in template else "",
            sha=ref,
            path=safe_path(path) if "{path}" in template else "",
        )
        params = {}
        if kind == "content":
            params["ref"] = safe_path(ref)
        if kind == "tree":
            params["recursive"] = "1"
        if kind in {"issues", "pulls"}:
            params["state"] = "all"
        rows: list[Row] = []
        for page in range(1, self.limit + 1):
            if kind in MANY:
                params.update(per_page="100", page=str(page))
            response = self._fetch(route + ("?" + urlencode(params) if params else ""))
            data = response.data
            if kind in WRAPPER:
                data = data.get(WRAPPER[kind]) if isinstance(data, dict) else None
            if kind in SINGLE and isinstance(data, dict):
                if kind == "repo":
                    try:
                        identity(data)
                        safe_path(data["default_branch"])
                    except (KeyError, TypeError, ValueError, AttributeError):
                        raise ReadFailure("invalid") from None
                return Page((data,), not data.get("truncated", False))
            if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
                raise ReadFailure("invalid")
            rows.extend(data)
            if (
                kind == "runs"
                and until
                and any(r.get("id") == until for r in data)
                and 'rel="next"' in response.headers.get("link", "")
            ):
                return Page(tuple(rows), False, True)
            if (
                kind in WRAPPER
                and "total_count" in response.data
                and 'rel="next"' not in response.headers.get("link", "")
                and len(rows) < response.data["total_count"]
            ):
                return Page(tuple(rows), False)
            if kind == "content":
                return Page(tuple(rows), len(rows) < 1000)
            if 'rel="next"' not in response.headers.get("link", ""):
                capped = (kind == "commits" and len(rows) >= 250) or (
                    kind == "files" and len(rows) >= 3000
                )
                return Page(tuple(rows), not capped)
        return Page(
            tuple(rows), False, kind == "runs" and len(rows) == self.limit * 100
        )

    def one(self, kind: str, **kwargs: Any) -> Row:
        result = self.rest(kind, **kwargs)
        if not result.complete or len(result.rows) != 1:
            raise ReadFailure("partial")
        return result.rows[0]

    def discussions(self, kind: str, number: int = 0) -> Page:
        if kind not in QUERIES:
            raise ReadFailure("invalid")
        variables: Row = {"cursor": None}
        if kind == "comments":
            if type(number) is not int or number <= 0:
                raise ReadFailure("invalid")
            variables["number"] = number
        rows: list[Row] = []
        nested = False
        for _ in range(self.limit):
            data = self._fetch(
                "", {"query": QUERIES[kind], "variables": variables.copy()}
            ).data
            try:
                if data.get("errors"):
                    raise ReadFailure("access" if not data.get("data") else "partial")
                repo = data["data"]["repository"]
                if repo["databaseId"] != REPO_ID or repo["nameWithOwner"] != REPO:
                    raise ReadFailure("invalid")
                if kind == "comments":
                    connection = repo["discussion"]["comments"]
                else:
                    connection = repo[
                        "discussionCategories"
                        if kind == "categories"
                        else "discussions"
                    ]
                for row in connection["nodes"]:
                    if not isinstance(row, dict) or not row.get("id"):
                        raise ReadFailure("invalid")
                    rows.append(row)
                    if kind == "comments" and row["replies"]["totalCount"]:
                        nested = True
                info = connection["pageInfo"]
                if info["hasNextPage"] is False:
                    return Page(tuple(rows), not nested)
                if not info["endCursor"] or info["endCursor"] == variables["cursor"]:
                    raise ReadFailure("partial")
                variables["cursor"] = info["endCursor"]
            except (KeyError, AttributeError, TypeError):
                raise ReadFailure("invalid") from None
        return Page(tuple(rows), False)
