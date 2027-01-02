import ctypes
import json
import platform
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from airsign import linux_sandbox
from airsign.cli import app
from typer.testing import CliRunner

runner = CliRunner()

SANDBOX = {
    "bwrap": True,
    "python3.13": False,
    "libseccomp": True,
    "x86_64_library_paths": True,
    "user_namespaces": False,
}


def test_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "doctor" in result.stdout


def test_installed_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"AirSign Workbench {version('airsign-workbench')}"


def test_diagnostics() -> None:
    with (
        patch("airsign.cli.shutil.which", return_value="/usr/bin/git"),
        patch("airsign.cli.sandbox_prerequisites", return_value=SANDBOX),
    ):
        result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "version": version("airsign-workbench"),
        "python": platform.python_version(),
        "git_on_path": True,
        "sandbox_prerequisites": SANDBOX,
        "protected_mode": False,
    }


def test_doctor_text_reports_each_sandbox_prerequisite() -> None:
    with (
        patch("airsign.cli.shutil.which", return_value="/usr/bin/git"),
        patch("airsign.cli.sandbox_prerequisites", return_value=SANDBOX),
    ):
        result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "/usr/bin/bwrap: present" in result.stdout
    assert "/usr/bin/python3.13: missing" in result.stdout
    assert "libseccomp.so.2: present" in result.stdout
    assert "x86-64 library paths: present" in result.stdout
    assert "user namespaces: missing" in result.stdout


def test_missing_sandbox_item_does_not_change_exit_status() -> None:
    missing = dict.fromkeys(SANDBOX, False)
    with (
        patch("airsign.cli.shutil.which", return_value="/usr/bin/git"),
        patch("airsign.cli.sandbox_prerequisites", return_value=missing),
    ):
        result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["sandbox_prerequisites"] == missing


def test_missing_sandbox_test_covers_missing_file(tmp_path: Path) -> None:
    assert linux_sandbox._executable(str(tmp_path / "absent")) is False
    with patch.object(Path, "exists", return_value=False):
        assert linux_sandbox._library_paths_available() is False


def test_sandbox_prerequisite_mapping() -> None:
    with (
        patch.object(linux_sandbox, "_executable", side_effect=lambda p: p == "/a"),
        patch.object(linux_sandbox, "_libseccomp_available", return_value=False),
        patch.object(linux_sandbox, "_library_paths_available", return_value=False),
        patch.object(linux_sandbox, "_user_namespaces_available", return_value=True),
    ):
        assert linux_sandbox.sandbox_prerequisites() == {
            "bwrap": False,
            "python3.13": False,
            "libseccomp": False,
            "x86_64_library_paths": False,
            "user_namespaces": True,
        }


def test_doctor_launches_no_agent_or_process(tmp_path: Path) -> None:
    with (
        patch("airsign.cli.shutil.which", return_value="/usr/bin/git"),
        patch("airsign.cli.sandbox_prerequisites", return_value=SANDBOX),
        patch("subprocess.run") as run,
        patch("subprocess.Popen") as popen,
    ):
        result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0
    run.assert_not_called()
    popen.assert_not_called()


def test_missing_git() -> None:
    with (
        patch("airsign.cli.shutil.which", return_value=None),
        patch("airsign.cli.sandbox_prerequisites", return_value=SANDBOX),
    ):
        result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["git_on_path"] is False


def test_module_outside_repo(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-m", "airsign", "doctor"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Protected mode is disabled" in result.stdout
    assert not list(tmp_path.iterdir())


def test_no_agent_commands() -> None:
    assert runner.invoke(app, ["run"]).exit_code == 2


def test_executable_requires_regular_executable_file(tmp_path: Path) -> None:
    script = tmp_path / "run"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    assert linux_sandbox._executable(str(script)) is True
    script.chmod(0o644)
    assert linux_sandbox._executable(str(script)) is False


def test_libseccomp_available_reports_missing_and_present() -> None:
    with patch.object(ctypes, "CDLL", side_effect=OSError):
        assert linux_sandbox._libseccomp_available() is False
    with patch.object(ctypes, "CDLL"):
        assert linux_sandbox._libseccomp_available() is True


def test_library_paths_available_when_all_paths_exist() -> None:
    with patch.object(Path, "exists", return_value=True):
        assert linux_sandbox._library_paths_available() is True


def test_user_namespaces_available_checks_proc_entries() -> None:
    class FakePath:
        exists_map: ClassVar[dict[str, bool]] = {}
        text_map: ClassVar[dict[str, str]] = {}

        def __init__(self, path: str) -> None:
            self.path = path

        def exists(self) -> bool:
            if self.exists_map.get("__raise__"):
                raise OSError
            return self.exists_map.get(self.path, False)

        def read_text(self) -> str:
            if self.path not in self.text_map:
                raise ValueError
            return self.text_map[self.path]

    with patch.object(linux_sandbox, "Path", FakePath):
        assert linux_sandbox._user_namespaces_available() is False
        FakePath.exists_map = {"/proc/self/ns/user": True}
        FakePath.text_map = {"/proc/sys/user/max_user_namespaces": "0\n"}
        assert linux_sandbox._user_namespaces_available() is False
        FakePath.exists_map = {
            "/proc/self/ns/user": True,
            "/proc/sys/kernel/unprivileged_userns_clone": True,
        }
        FakePath.text_map = {
            "/proc/sys/user/max_user_namespaces": "100\n",
            "/proc/sys/kernel/unprivileged_userns_clone": "0\n",
        }
        assert linux_sandbox._user_namespaces_available() is False
        FakePath.exists_map = {"/proc/self/ns/user": True}
        FakePath.text_map = {"/proc/sys/user/max_user_namespaces": "100\n"}
        assert linux_sandbox._user_namespaces_available() is True
        FakePath.exists_map = {
            "/proc/self/ns/user": True,
            "/proc/sys/kernel/unprivileged_userns_clone": True,
        }
        FakePath.text_map = {
            "/proc/sys/user/max_user_namespaces": "100\n",
            "/proc/sys/kernel/unprivileged_userns_clone": "1\n",
        }
        assert linux_sandbox._user_namespaces_available() is True
        FakePath.exists_map = {"__raise__": True}
        assert linux_sandbox._user_namespaces_available() is False
        FakePath.exists_map = {"/proc/self/ns/user": True}
        FakePath.text_map = {}
        assert linux_sandbox._user_namespaces_available() is False
