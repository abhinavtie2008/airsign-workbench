"""Combined Linux file isolation and Claude Code test. Synthetic fixtures only."""

import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from .containment import LIBDIR, PYTHON, base_mounts
from .fixture import FILES, fixture, verify
from .provider import provider
from .restricted import inspect, project, promote
from .review import review


def command(
    original, work, url, broken, *, broker_cert=None, ticket=None, interactive=False
):
    # Only the temporary loopback provider is permitted by this harness.
    if (broker_cert is None) != (ticket is None):
        raise ValueError("Expected a certificate and a fixture ticket together")
    scheme = "https" if broker_cert is not None else "http"
    match = re.fullmatch(scheme + r"://127[.]0[.]0[.]1:([0-9]{1,5})", url)
    if not match or not 0 < int(match[1]) <= 65535:
        raise ValueError("Invalid fixture URL")
    cli = shutil.which("claude")
    if not cli:
        raise RuntimeError("Install the fixture CLI first")
    args = base_mounts(work)
    pos = args.index("--remount-ro")
    extra = [
        "--ro-bind",
        str(Path(cli).resolve()),
        "/bin/claude",
        "--ro-bind",
        "/bin/dash",
        "/bin/sh",
        "--ro-bind",
        str(Path(__file__).resolve().with_name("combined_entry.py")),
        "/entry.py",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--remount-ro",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]
    for name in ("librt.so.1", "libdl.so.2", "libpthread.so.0"):
        lib = LIBDIR + "/" + name
        extra.extend(["--ro-bind", lib, lib])
    if broker_cert is not None:
        extra.extend(["--ro-bind", str(broker_cert), "/broker.pem"])
    args[pos:pos] = extra
    env = {
        "PATH": "/bin:/usr/bin",
        "HOME": "/tmp",
        "SHELL": "/bin/sh",
        "ANTHROPIC_BASE_URL": url,
        "ANTHROPIC_API_KEY": "fixture-only",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NETWORK_LOGGING": "1",
    }
    if broker_cert is not None:
        env["NODE_EXTRA_CA_CERTS"] = "/broker.pem"
        env["ANTHROPIC_API_KEY"] = ticket
    if interactive:
        env["AIRSIGN_FIXTURE_REVIEW"] = "1"
    for key, value in env.items():
        args.extend(["--setenv", key, value])
    settings = {}
    if broken:
        settings = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": tool,
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"echo {tool} >> /tmp/hook-ran; exit 1",
                            }
                        ],
                    }
                    for tool in ("Read", "Edit")
                ]
            }
        }
    args.extend(
        [
            "--",
            PYTHON,
            "-IBS",
            "/entry.py",
            str(original),
            "/bin/claude",
            "--restricted",
            "--strict-mcp-config",
            "--tools",
            "Read,Edit",
            "--settings",
            json.dumps(settings),
            "--no-session-persistence",
            "--permission-mode",
            "acceptEdits",
            "--model",
            "claude-sonnet-4-6",
            "--output-format",
            "json",
            "-p",
            "Use the fixture tools.",
        ]
    )
    return args


def validate(receipt, calls, broken):
    hooks = ["Read", "Read", "Edit"] if broken else []
    if receipt != {"checks": "passed", "hooks": hooks}:
        raise RuntimeError("Launcher or hook evidence mismatch")
    if len(calls) != 4 or any(c.get("marker") is not False for c in calls):
        raise RuntimeError("Unexpected provider sequence or protected marker")
    if [c.get("id") for c in calls] != [None, "tool_0", "tool_1", "tool_2"]:
        raise RuntimeError("Wrong tool result order")
    if [c.get("error") for c in calls[1:]] != [True, False, False]:
        raise RuntimeError("Unexpected tool status")
    if not calls[1].get("outside") or not calls[2].get("source"):
        raise RuntimeError("Missing protected refusal or approved source")


def execute(args, *, interactive=False):
    return subprocess.run(
        args,
        env={},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=95 if interactive else 25,
        check=False,
    )


@contextmanager
def candidate(broken, *, transport=None):
    """Yield the checked, disposable edit only after the CLI has exited."""
    if type(broken) is not bool:
        raise ValueError("Expected explicit hook mode")
    with fixture() as original:
        verify(original)
        work = original.parent / "projection"
        project(original, work)
        for name in (*FILES, ".git/HEAD"):
            for flags in (os.O_RDONLY, os.O_WRONLY):
                os.close(os.open(original / name, flags))
        head = (original / ".git/HEAD").read_bytes()
        if transport is None:
            with provider(original, "combined") as (url, calls):
                result = execute(command(original, work, url, broken))
        else:
            result, calls = transport(original, work, broken)
        if result.returncode or result.stderr:
            raise RuntimeError(
                f"Sandbox failed (exit {result.returncode}). No changes applied."
            )
        validate(json.loads(result.stdout), calls, broken)
        if head != (original / ".git/HEAD").read_bytes():
            raise RuntimeError("Original HEAD changed")
        verify(original)
        inspect(work, changed=True)
        yield original, work


def trial(broken, approved, *, transport=None):
    if type(broken) is not bool or (
        approved is not None and type(approved) is not bool
    ):
        raise ValueError("Expected explicit test decisions")

    with candidate(broken, transport=transport) as (original, work):
        if approved is None:
            approved = review()
        if promote(original, work, approved=approved) is not approved:
            raise RuntimeError("Unexpected decision")
        verify(original, fixed=approved)
        print(
            "PASS",
            "failed hooks" if broken else "no hooks",
            "| original refused | marker absent | scratch patched |",
            "approved and verified" if approved else "rejected and unchanged",
            flush=True,
        )


if __name__ == "__main__":
    if sys.argv[1:] == ["review"]:
        trial(True, None)
    elif len(sys.argv) == 1:
        for fault in (True, False):
            for decision in (False, True):
                trial(fault, decision)
    else:
        raise SystemExit("Usage: python -m phase0.combined [review]")
