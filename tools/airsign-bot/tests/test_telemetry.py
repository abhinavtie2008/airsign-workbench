import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from airsign_bot.cli import run
from airsign_bot.telemetry import Event, Local, Recorder, files


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


def test_default_and_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch("socket.socket", side_effect=AssertionError),
        patch("airsign_bot.telemetry.Local.write") as write,
    ):
        assert run(["doctor"], {}) == 0
        assert run(["doctor"], {"CI": "true", "AIRSIGN_BOT_TRACE": "local"}) == 0
        assert (
            run(["doctor"], {"GITHUB_ACTIONS": "true", "AIRSIGN_BOT_TRACE": "counts"})
            == 0
        )
        assert json.loads(capsys.readouterr().err) == {"ok": 1, "failed": 0}
        assert run(["traces", "export"], {"CI": "true"}) == 2
        write.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_boundary(capsys: pytest.CaptureFixture[str]) -> None:
    marker = "marker-marker-unsafe"
    rec = Recorder(Local())
    for key in [
        "prompt",
        "credential",
        "repository",
        "source",
        "diff",
        "payload",
        "model",
        "trace",
        "failure",
        "duration_ms",
        "provider",
        "conversation",
    ]:
        rec.emit({"duration_ms": 1, key: marker})
    assert rec.dropped == 12 and not files()
    assert run(["doctor"], {"AIRSIGN_BOT_TRACE": "local", "GITHUB_TOKEN": marker}) == 0
    capsys.readouterr()
    assert run(["traces", "export"], {}) == 0
    raw = capsys.readouterr().out
    assert marker not in raw
    assert Event.model_validate_json(raw).input_tokens is None
    files()[0].write_text(json.dumps({"source": marker}))
    assert run(["traces", "export"], {}) == 1
    assert marker not in str(capsys.readouterr())
    assert run(["traces", "delete"], {}) == 2
    assert run(["traces", "delete", "--confirm"], {}) == 0
    assert not files()


def test_template_comparison() -> None:
    first = Event(duration_ms=25, template="fixture-v1", model="fixture-a")
    second = Event(duration_ms=18, template="fixture-v2", model="fixture-b")
    child = first.child(5)
    assert (
        child.trace == first.trace
        and child.parent == first.run
        and first.run != child.run
    )
    fixture = [(first, "review", 3), (second, "deny", 5)]
    matches = [
        (event.template, score, event.duration_ms)
        for event, decision, score in fixture
        if decision == "deny"
    ]
    assert matches == [("fixture-v2", 5, 18)]


def test_retention_and_failure(capsys: pytest.CaptureFixture[str]) -> None:
    sink = Local()
    event = Event(duration_ms=24)
    sink.write(event)
    old = files()[0]
    os.utime(old, (1, 1))
    with patch("airsign_bot.telemetry.LIMIT", 1):
        sink.write(event)
        sink.write(event)
    assert not old.exists() and len(files()) == 1
    with patch.object(Local, "write", side_effect=OSError("marker-marker")) as write:
        assert run(["doctor"], {"AIRSIGN_BOT_TRACE": "local"}) == 0
        write.assert_called_once()
        assert json.loads(capsys.readouterr().err) == {"dropped": 1}
    target = files()[0]
    real = target.rename(target.with_suffix(".bak"))
    target.symlink_to(real)
    assert run(["traces", "export"], {}) == 1
    assert run(["traces", "delete", "--confirm"], {}) == 0 and real.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_export_refuses_exposed_trace(capsys: pytest.CaptureFixture[str]) -> None:
    Local().write(Event(duration_ms=1))
    files()[0].chmod(0o644)
    assert run(["traces", "export"], {}) == 1
    assert not capsys.readouterr().out


def test_reject_unknown_trace_mode(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("airsign_bot.cli.dispatch") as dispatch:
        for mode in ("Local", "", "secret-marker"):
            assert run(["doctor"], {"AIRSIGN_BOT_TRACE": mode}) == 1
        dispatch.assert_not_called()
    assert "secret-marker" not in capsys.readouterr().err


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_broken_traces_do_not_block_retention_or_valid_exports(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rec = Recorder(Local())
    rec.emit(Event(duration_ms=123))
    exposed = files()[0]
    exposed.chmod(0o644)
    future = exposed.stat().st_mtime + 300
    os.utime(exposed, (future, future))
    with patch("airsign_bot.telemetry.LIMIT", 3):
        for n in range(10):
            rec.emit(Event(duration_ms=n))
        assert rec.dropped == 0 and len(files()) == 4
        valid = [p for p in files() if p != exposed]
        valid[0].write_bytes(b"")
        valid[1].write_bytes(b"corrupt-marker")
        assert run(["traces", "export"], {}) == 0
        captured = capsys.readouterr()
        assert json.loads(captured.err) == {"skipped": 3}
        assert Event.model_validate_json(captured.out).duration_ms < 10
        assert "corrupt-marker" not in str(captured)


def test_refusals_and_service_failures_are_distinct() -> None:
    from airsign_bot.github import ReadFailure

    for failure, expected in [
        (ReadFailure("access"), "denied"),
        (ReadFailure("throttled"), "unavailable"),
        (ValueError("scope"), "denied"),
    ]:
        with patch("airsign_bot.connector.identity", side_effect=failure):
            assert run(["agent", "register"], {"AIRSIGN_BOT_TRACE": "local"}) == 1
        (path,) = files()
        assert Event.model_validate_json(path.read_bytes()).failure == expected
        path.unlink()
