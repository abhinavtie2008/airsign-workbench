import json
import socket
import sys
from typing import Never

import pytest

from airsign_bot.cli import IDENTITY, LOG, TARGET, main, run

MARKER = "synthetic-private-value"


def test_entry_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*args: object, **kwargs: object) -> Never:
        pytest.fail("unexpected network access")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    for key in (TARGET, IDENTITY, LOG):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", MARKER)
    monkeypatch.setattr(sys, "argv", ["airsign-bot", "doctor", "--json"])
    assert main() == 0
    out, err = capsys.readouterr()
    assert not err
    assert json.loads(out) == {
        "status": "ok",
        "mode": "offline",
        "repository": "abhinavtie2008/airsign-workbench",
        "repository_id": "1518064886",
        "repository_configured": False,
        "repository_id_configured": False,
        "log_configured": False,
        "log_mode": "off",
    }


def test_opt_in(capsys: pytest.CaptureFixture[str]) -> None:
    env = {
        TARGET: "abhinavtie2008/airsign-workbench",
        IDENTITY: "1518064886",
        LOG: "json",
        "GH_TOKEN": MARKER,
    }
    assert run(["doctor"], env) == 0
    out, err = capsys.readouterr()
    assert MARKER not in out
    assert "repository_configured: True" in out
    assert json.loads(err) == {"event": "doctor", "status": "ok"}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (TARGET, "fork/repo"),
        (IDENTITY, "123"),
        (LOG, ""),
        (TARGET, MARKER),
        (IDENTITY, MARKER),
        (LOG, MARKER),
    ],
)
def test_invalid_settings(
    key: str, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["doctor", "--json"], {LOG: "json", key: value}) == 1
    out, err = capsys.readouterr()
    assert not out
    assert err == "Invalid configuration. Check the target and log mode.\n"


@pytest.mark.parametrize(
    "args", [[], [MARKER], ["doctor", MARKER], ["doctor", "--json", "--json"]]
)
def test_bad_args(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert run(args, {}) == 2
    out, err = capsys.readouterr()
    assert not out
    assert MARKER not in err


def test_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--help"], {}) == 0
    assert "doctor" in capsys.readouterr().out
