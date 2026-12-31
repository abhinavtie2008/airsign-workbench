import json
import subprocess
from unittest.mock import patch

import pytest
from airsign import fixture_runner as runner
from airsign import fixture_worker as worker
from airsign.cli import app
from typer.testing import CliRunner


def test_fixed_launch() -> None:
    responses = [
        subprocess.CompletedProcess([], 0, b"baseline 1\n", b""),
        subprocess.CompletedProcess([], 0, b"fixed 0\n", b""),
    ]
    with (
        patch.object(runner, "socket_filter") as filters,
        patch.object(subprocess, "run", side_effect=responses) as start,
    ):
        result = CliRunner().invoke(app, ["test-fixture"])
    assert result.exit_code == 0
    assert [json.loads(line) for line in result.stdout.splitlines()] == [
        {"case": "baseline", "status": "failed", "child_exit": 1},
        {"case": "fixed", "status": "passed", "child_exit": 0},
    ]
    assert filters.call_count == start.call_count == 2
    for call in start.call_args_list:
        args = call.args[0]
        assert args[0] == "/usr/bin/bwrap"
        assert "--unshare-pid" in args and "--die-with-parent" in args
        assert "--bind" not in args and "--remount-ro" in args
        assert call.kwargs["pass_fds"] == (int(args[args.index("--seccomp") + 1]),)
        assert call.kwargs["env"] == {} and call.kwargs["cwd"] == "/"
        assert (
            call.kwargs["timeout"] == 15 and call.kwargs["stdin"] == subprocess.DEVNULL
        )


@pytest.mark.parametrize("extra", [["echo"], ["--command", "echo"], ["--root", "."]])
def test_no_external_command(extra: list[str]) -> None:
    with patch.object(subprocess, "run") as start:
        assert CliRunner().invoke(app, ["test-fixture", *extra]).exit_code == 2
        start.assert_not_called()


def test_filter_required() -> None:
    with (
        patch.object(runner, "socket_filter", side_effect=RuntimeError),
        patch.object(subprocess, "run") as start,
    ):
        assert runner.run_case("fixed").status == "unavailable"
        start.assert_not_called()


@pytest.mark.parametrize(
    "failure,status",
    [
        (FileNotFoundError(), "unavailable"),
        (subprocess.TimeoutExpired("private", 15), "timeout"),
    ],
)
def test_never_falls_back(failure: Exception, status: str) -> None:
    with (
        patch.object(runner, "socket_filter"),
        patch.object(subprocess, "run", side_effect=failure) as start,
    ):
        result = CliRunner().invoke(app, ["test-fixture"])
        assert result.exit_code == 1
        assert json.loads(result.stdout) == {
            "case": "baseline",
            "status": status,
            "child_exit": None,
        }
        start.assert_called_once()


@pytest.mark.parametrize(
    "code,out,err",
    [
        (1, b"fixed 0\n", b""),
        (0, b"fixed 0\n", b"private"),
        (0, b"baseline 0\n", b""),
        (0, b"fixed 0\nfixed 0\n", b""),
        (0, b"fixed -65\n", b""),
        (0, b"fixed 2\n", b""),
        (0, b"", b""),
    ],
)
def test_bad_report(code: int, out: bytes, err: bytes) -> None:
    with (
        patch.object(runner, "socket_filter"),
        patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], code, out, err),
        ),
    ):
        assert runner.run_case("fixed").status == "unavailable"


def test_signal() -> None:
    with (
        patch.object(runner, "socket_filter"),
        patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, b"fixed -9\n", b""),
        ),
    ):
        result = runner.run_case("fixed")
        assert result.status == "interrupted" and result.child_exit == -9


def test_child_distinguishes_assertion_from_setup() -> None:
    with patch.object(worker, "isolated", return_value=True):
        assert worker.check(False) == 1
        assert worker.check(True) == 0
    with (
        patch.object(worker, "isolated", return_value=False),
        patch("airsign.fixture_worker.os.fork") as fork,
        patch("airsign.fixture_worker.sys.argv", ["worker", "fixed"]),
    ):
        assert worker.check(True) == 2
        assert worker.main() == 2
        fork.assert_not_called()


def test_waits_for_own_child(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        patch.object(worker, "isolated", return_value=True),
        patch("airsign.fixture_worker.os.fork", return_value=8),
        patch("airsign.fixture_worker.os.waitpid", return_value=(8, 256)) as wait,
        patch("airsign.fixture_worker.sys.argv", ["worker", "baseline"]),
    ):
        assert worker.main() == 0
        wait.assert_called_once_with(8, 0)
        assert capsys.readouterr().out == "baseline 1\n"
