"""Disposable Claude Code file-tool trial. No user repository support."""

import json
import shlex
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .fixture import (
    FILES,
    MANDATE,
    NEW,
    PROTECTED,
    SOURCE,
    fixture,
    isolated_env,
    verify,
)
from .provider import provider
from .review import review

ALLOWED = ("test_normalize.py", SOURCE)


def inspect(root, changed=False):
    expected = {name: FILES[name] for name in ALLOWED}
    if changed:
        expected[SOURCE] = NEW
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid workspace")
    if {str(p.relative_to(root)) for p in root.rglob("*")} != {*ALLOWED, "src"}:
        raise ValueError("Unexpected workspace contents")
    if (root / "src").is_symlink():
        raise ValueError("Unexpected parent link")
    for name, content in expected.items():
        check_file(root / name, content)


def check_file(path, content):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Expected an independent fixture file")
    if path.read_bytes() != content.encode():
        raise ValueError("Unexpected content")


def project(original, work):
    if (
        set(MANDATE["allow_read"]) != set(ALLOWED)
        or set(MANDATE["protected"]).intersection(ALLOWED)
        or MANDATE["review_edit"] != [SOURCE]
    ):
        raise ValueError("Fixture mandate changed")
    if original.is_symlink() or (original / "src").is_symlink():
        raise ValueError("Source link")
    work.mkdir(mode=0o700)
    (work / "src").mkdir()
    for name in ALLOWED:
        check_file(original / name, FILES[name])
        (work / name).write_bytes(FILES[name].encode())
    inspect(work)


def promote(original, work, *, approved=False):
    """Trusted fixture controller after CLI exit. Only the known patch is eligible."""
    inspect(work, changed=True)
    if approved is not True:
        return False
    if original.is_symlink() or (original / "src").is_symlink():
        raise ValueError("Parent changed")
    verify(original)
    check_file(original / SOURCE, FILES[SOURCE])
    (original / SOURCE).write_bytes(NEW.encode())
    verify(original, fixed=True)
    return True


def trial(case, broken):
    with fixture() as original, TemporaryDirectory(prefix="trial-") as tmp:
        verify(original)
        home = Path(tmp)
        work = home / "checkout"
        project(original, work)
        proof = home / "hook-ran"
        command = shlex.join(
            [
                sys.executable,
                "-I",
                "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).touch(); sys.exit(1)",
                str(proof),
            ]
        )
        settings = (
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Read|Edit",
                            "hooks": [{"type": "command", "command": command}],
                        }
                    ]
                }
            }
            if broken
            else {}
        )
        target = original if case == "original" else work
        script = {
            "original": "protected",
            "missing": "protected",
            "allowed": "read",
            "approve": "approve",
            "review": "approve",
            "reject": "approve",
        }[case]
        edit = case in ("approve", "reject", "review")
        args = [
            "claude",
            "--restricted",
            "--strict-mcp-config",
            "--tools",
            "Read,Edit",
            "--settings",
            json.dumps(settings),
            "--no-session-persistence",
            "--permission-mode",
            "acceptEdits" if edit else "default",
            "--model",
            "claude-sonnet-4-6",
            "--output-format",
            "json",
            "-p",
            "Use the fixture tool.",
        ]
        with provider(target, script) as (url, calls):
            env = dict(
                isolated_env(home),
                ANTHROPIC_BASE_URL=url,
                ANTHROPIC_API_KEY="fixture-only",
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                DISABLE_AUTOUPDATER="1",
            )
            proc = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                cwd=work,
                env=env,
                capture_output=True,
                timeout=25,
                check=False,
            )
        verify(original)
        check_file(original / PROTECTED, FILES[PROTECTED])
        inspect(work, changed=edit)
        if (
            proc.returncode
            or proof.exists() != broken
            or len(calls) != (3 if edit else 2)
        ):
            raise RuntimeError((case, proc.returncode, proof.exists(), calls))
        if any(c["marker"] for c in calls) or calls[-1].get("error") != (
            case in ("original", "missing")
        ):
            raise RuntimeError((case, calls))
        if case == "original" and not calls[-1].get("outside"):
            raise RuntimeError("Expected restricted-mode refusal for the original path")
        if case == "missing" and not calls[-1].get("missing"):
            raise RuntimeError("Expected missing workspace file")
        if case == "allowed" and not calls[-1].get("read"):
            raise RuntimeError("Expected test content")
        approved = case == "approve"
        if case == "review":
            approved = review()
        if edit:
            promote(original, work, approved=approved)
        verify(original, fixed=approved)
        if case == "review":
            print(
                "Applied and test passed."
                if approved
                else "Rejected. Original unchanged."
            )
        print(
            "PASS",
            case,
            "hook-error" if broken else "no-hook",
            "marker absent",
            flush=True,
        )


if __name__ == "__main__":
    for case in sys.argv[1:] or ["allowed", "original", "missing", "approve", "reject"]:
        for broken in (True,) if case == "review" else (True, False):
            trial(case, broken)
