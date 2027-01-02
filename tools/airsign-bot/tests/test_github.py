from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from airsign_bot.domain import REPO, REPO_ID
from airsign_bot.github import GitHub, Reader, ReadFailure, Response

META = {"full_name": REPO, "id": REPO_ID, "default_branch": "main"}
ROOT = Response(200, META)


def reader(*pages: Response, limit: int = 5) -> Reader:
    seq = iter([ROOT, *pages])
    return Reader(lambda path, query: next(seq), limit)


def test_fixed_host() -> None:
    reply = MagicMock(status=200)
    reply.read.return_value = b'{"id":1}'
    with patch("http.client.HTTPSConnection") as client:
        conn = client.return_value
        conn.getresponse.return_value = reply
        assert GitHub()("", None).data == {"id": 1}
        client.assert_called_once_with("api.github.com", timeout=12)
        with pytest.raises(ReadFailure):
            GitHub()("", {})
        with pytest.raises(ReadFailure):
            GitHub("synthetic")("", {"query": "mutation{}"})
        reply.read.return_value = b"broken"
        with pytest.raises(ReadFailure, match="unavailable"):
            GitHub()("", None)
        with (
            patch("shutil.which", return_value=None),
            pytest.raises(ReadFailure, match="access"),
        ):
            GitHub.local()


def test_isolation() -> None:
    with pytest.raises(ReadFailure):
        Reader(lambda p, q: Response(200, {**META, "id": 1}))
    for bad in ("../foo", "https://example.org", "/etc", ".../a?x"):
        with pytest.raises(ReadFailure):
            reader().rest("content", path=bad, ref="main")
    with pytest.raises(ReadFailure):
        reader().rest("pull", n=-1)
    with pytest.raises(ReadFailure):
        reader().rest("unknown")
    with pytest.raises(ReadFailure):
        reader().one("tree", ref="bad")


def test_pages() -> None:
    paths = []

    def send(p: str, q: dict[str, Any] | None) -> Response:
        paths.append(p)
        if not p:
            return ROOT
        if "page=2" in p:
            return Response(200, [{"id": 2}])
        return Response(
            200, [{"id": 1}], {"link": '<https://other.invalid>; rel="next"'}
        )

    pages = Reader(send).rest("issues")
    assert pages.complete and len(pages.rows) == 2 and paths[-1].startswith("/issues?")
    assert not Reader(send, 1).rest("issues").complete
    assert (
        reader(Response(503, None), Response(200, {"check_runs": []}))
        .rest("checks", ref="a" * 40)
        .complete
    )
    assert reader(Response(200, [])).rest("content", ref="main", path="docs").complete
    with pytest.raises(ReadFailure):
        reader(Response(200, {"truncated": True})).one("tree", ref="a" * 40)
    with pytest.raises(ReadFailure):
        reader(Response(200, {})).rest("comments", n=1)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (401, "access"),
        (403, "access"),
        (404, "missing"),
        (429, "throttled"),
        (302, "unavailable"),
    ],
)
def test_failures(code: int, status: str) -> None:
    with pytest.raises(ReadFailure, match=status) as exc:
        reader(Response(code, {"token": "synthetic"})).one("pull", n=3)
    assert "synthetic" not in str(exc.value)


def graph(cursor: str | None = None) -> Response:
    connection = {
        "nodes": [{"id": "abc", "replies": {"totalCount": 0}}],
        "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor},
    }
    return Response(
        200,
        {
            "data": {
                "repository": {
                    "databaseId": REPO_ID,
                    "nameWithOwner": REPO,
                    "discussionCategories": connection,
                    "discussion": {"comments": connection},
                    "discussions": connection,
                }
            }
        },
    )


def test_graphql() -> None:
    assert reader(graph()).discussions("categories").complete
    assert reader(graph()).discussions("comments", 1).complete
    assert len(reader(graph("c"), graph()).discussions("discussions").rows) == 2
    assert not reader(graph("c"), limit=1).discussions("discussions").complete
    with pytest.raises(ReadFailure):
        reader(Response(200, {"errors": [{}]})).discussions("comments", 1)
    with pytest.raises(ReadFailure):
        reader(graph()).discussions("comments")
    with pytest.raises(ReadFailure):
        reader(Response(200, {})).discussions("categories")


def test_graphql_transport() -> None:
    with (
        patch("shutil.which", return_value="/usr/bin/gh"),
        patch("subprocess.run") as auth,
        patch("http.client.HTTPSConnection") as client,
    ):
        auth.return_value.returncode = 0
        auth.return_value.stdout = b"synthetic"
        transport = GitHub.local()
        response = client.return_value.getresponse.return_value
        response.status = 200
        import json

        response.read.side_effect = [
            json.dumps(META).encode(),
            json.dumps(graph().data).encode(),
        ]
        assert Reader(transport).discussions("categories").complete
        assert client.return_value.request.call_args.args[:2] == ("POST", "/graphql")
        with pytest.raises(ReadFailure):
            transport("/../../user", None)
    assert (
        not reader(Response(200, {"workflow_runs": [], "total_count": 4}))
        .rest("runs")
        .complete
    )
