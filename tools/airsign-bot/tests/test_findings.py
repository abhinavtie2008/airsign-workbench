import json
from unittest.mock import patch

import pytest

from airsign_bot.domain import REPO
from airsign_bot.findings import LIMIT, run, summarize

ROOT = "uv.lock"
BOT = "tools/airsign-bot/uv.lock"
ITEM = {
    "provider": "OSV",
    "advisory": "TEST-1",
    "package": "example_pkg",
    "version": "1",
    "path": ROOT,
}
OSV = {"path": ROOT, "count": 1, "findings": [ITEM]}
PIP = {
    "dependencies": [
        {
            "name": "Example-Pkg",
            "version": "1",
            "vulns": [{"id": "TEST-1", "description": "private marker"}],
        }
    ]
}
DATA = {
    "repository": REPO,
    "commit": "a" * 40,
    "osv": [OSV, {"path": BOT, "count": 0, "findings": []}],
    "pip_audit": {ROOT: PIP, BOT: PIP},
}


def test_groups() -> None:
    result = summarize(json.dumps(DATA).encode())
    assert not result["partial"] and "private marker" not in str(result)
    groups = result["groups"]
    assert isinstance(groups, list) and len(groups) == 2
    assert next(g for g in groups if g["path"] == ROOT)["providers"] == [
        "OSV",
        "pip-audit",
    ]
    changes: list[dict[str, object]] = [
        {"osv": []},
        {"osv": [{**OSV, "count": 53}]},
        {"pip_audit": {ROOT: {"dependencies": []}, BOT: PIP}},
    ]
    for change in changes:
        assert summarize(json.dumps({**DATA, **change}).encode())["partial"]


def test_bad_input(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ValueError):
        summarize(b" " * (LIMIT + 1))
    with (
        patch("sys.argv", ["findings"]),
        patch("sys.stdin") as stdin,
        patch("socket.socket", side_effect=AssertionError),
    ):
        assert run({"CI": "1"}) == 2
        changes: list[dict[str, object]] = [
            {"repository": "other/repo"},
            {"osv": [OSV, OSV]},
            {"osv": [{**OSV, "path": BOT}]},
            {"commit": "private marker"},
        ]
        for change in changes:
            stdin.buffer.read.return_value = json.dumps({**DATA, **change}).encode()
            assert run({}) == 1
        assert "private marker" not in str(capsys.readouterr())
        stdin.buffer.read.return_value = json.dumps(DATA).encode()
        assert run({}) == 0


def test_ambiguous_evidence_cannot_hide_findings() -> None:
    text = json.dumps(DATA)
    for raw in (
        text.replace('"pip_audit":', '"pip_audit": {}, "pip_audit":'),
        text.replace('"vulns":', '"vulns": [], "vulns":'),
        text.replace('"vulns":', '"skip_reason": "skip", "vulns":'),
        text.replace('"description":', '"ignored": NaN, "description":'),
        "[" * 3000 + "]" * 3000,
    ):
        with pytest.raises(ValueError):
            summarize(raw.encode())


def test_aliases_and_unsupported_versions() -> None:
    package = {
        "name": "Example-Pkg",
        "version": "1",
        "vulns": [
            {"id": "PYSEC-1", "aliases": ["GHSA-1"]},
            {"id": "GHSA-1", "aliases": ["TEST-1"]},
        ],
    }
    root = {"dependencies": [package, {**package, "version": "1!2.0"}]}
    data = {**DATA, "pip_audit": {ROOT: root, BOT: PIP}}
    result = summarize(json.dumps(data).encode())
    groups = result["groups"]
    assert result["partial"] and isinstance(groups, list) and len(groups) == 2
    match = next(g for g in groups if g["path"] == ROOT)
    assert match["providers"] == ["OSV", "pip-audit"]
    assert {match["advisory"], *match["aliases"]} == {"PYSEC-1", "GHSA-1", "TEST-1"}
    assert next(g for g in groups if g["path"] == BOT)["aliases"] == []


def test_help_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    from airsign_bot.cli import run as cli

    assert cli(["findings", "--help"], {}) == 0
    assert "bundle.json" in capsys.readouterr().out
    with patch("sys.stdin") as stdin:
        assert cli(["findings"], {"CI": "true"}) == 2
        assert "local use only" in capsys.readouterr().err
        assert cli(["findings", "raw-marker"], {}) == 2
        assert "raw-marker" not in capsys.readouterr().err
        stdin.buffer.read.assert_not_called()
        stdin.buffer.read.return_value = json.dumps(DATA).encode()
        assert cli(["findings"], {}) == 0
        assert json.loads(capsys.readouterr().out)["verified"] is False
