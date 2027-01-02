import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from airsign_bot.app_setup import inspect, main
from airsign_bot.github import Row


def sample() -> Row:
    return {
        "installation": {
            "id": 22,
            "app_id": 11,
            "app_slug": "airsign-bot",
            "account": {"id": 245568536, "login": "abhinavtie2008", "type": "User"},
            "repository_selection": "selected",
            "permissions": {"issues": "read", "metadata": "read"},
            "suspended_at": None,
            "events": [],
        },
        "owner_only": True,
        "webhooks_enabled": False,
        "oauth_on_install": False,
        "total_count": 1,
        "repositories": [
            {
                "id": 1518064886,
                "full_name": "abhinavtie2008/airsign-workbench",
                "private": False,
                "fork": False,
            }
        ],
    }


def test_registration(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch("sys.argv", ["setup", "registration"]),
        patch("socket.socket", side_effect=AssertionError),
    ):
        assert main() == 0
    url = urlsplit(capsys.readouterr().out.strip())
    assert (url.scheme, url.netloc, url.path) == (
        "https",
        "github.com",
        "/settings/apps/new",
    )
    assert parse_qs(url.query) == {
        "name": ["airsign-bot"],
        "public": ["false"],
        "webhook_active": ["false"],
        "request_oauth_on_install": ["false"],
        "issues": ["read"],
        "url": ["https://github.com/abhinavtie2008/airsign-workbench"],
    }


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        ("installation", "app_slug", "other"),
        ("installation", "app_id", 12),
        ("installation", "id", 77),
        ("installation", "permissions", {"metadata": "read", "issues": "write"}),
        (
            "installation",
            "permissions",
            {"metadata": "read", "issues": "read", "contents": "read"},
        ),
        ("installation", "repository_selection", "all"),
        ("installation", "events", ["issues"]),
        ("account", "id", 1),
        ("account", "type", "Organization"),
        ("account", "login", "other"),
        ("repo", "id", 2),
        ("repo", "fork", True),
        ("repo", "private", True),
        ("repo", "full_name", "other/repo"),
        ("root", "total_count", 2),
        ("root", "repositories", []),
        ("root", "webhooks_enabled", True),
        ("root", "oauth_on_install", True),
        ("root", "owner_only", False),
    ],
)
def test_drift(section: str, field: str, value: object) -> None:
    body = sample()
    target = {
        "root": body,
        "repo": body["repositories"][0],
        "account": body["installation"]["account"],
        "installation": body["installation"],
    }
    target[section][field] = value
    assert inspect(json.dumps(body).encode(), 11, 22) != "snapshot_matches"


def test_cli(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch("sys.argv", ["setup", "check", "11", "22"]),
        patch("sys.stdin") as stdin,
        patch("socket.socket", side_effect=AssertionError),
    ):
        stdin.buffer.read.return_value = json.dumps(sample()).encode()
        assert main() == 0
        assert json.loads(capsys.readouterr().out) == {
            "status": "snapshot_matches",
            "live_verified": False,
            "writes_enabled": False,
        }
        for bad in (
            b" " * 65537,
            b'{"a":1,"a":2}',
            b"{}",
            json.dumps({**sample(), "key": "fixture-marker"}).encode(),
        ):
            stdin.buffer.read.return_value = bad
            assert main() == 1
            assert "fixture-marker" not in str(capsys.readouterr())


@pytest.mark.parametrize(
    "identifier", ["1_1", "+11", "011", chr(0xFF11) * 2, "0", " 11", "9" * 21]
)
def test_require_canonical_ids(
    identifier: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        patch("sys.argv", ["setup", "check", identifier, "22"]),
        patch("sys.stdin") as stdin,
    ):
        assert main() == 2
        stdin.buffer.read.assert_not_called()
        assert identifier not in capsys.readouterr().err


def test_template_and_refusal_reasons() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "APP.md").read_text()
    template = text.split("```json")[1].split("```")[0]
    with pytest.raises(ValueError):
        inspect(template.encode(), 11, 22)
    data = sample()
    data["installation"]["suspended_at"] = "2026-12-30T00:00:00Z"
    assert inspect(json.dumps(data).encode(), 11, 22) == "installation_suspended"
    data = sample()
    data.update(total_count=0, repositories=[])
    assert inspect(json.dumps(data).encode(), 11, 22) == "selection_mismatch"
    del data["installation"]["suspended_at"]
    with pytest.raises(ValueError):
        inspect(json.dumps(data).encode(), 11, 22)
