"""AW-023. Reproduce the synthetic engineering evidence without granting release approval."""

import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".airsign" / "readiness"
PROFILES = {
    "claude": ("Native and hook controls", 11),
    "restricted": ("Restricted file tools", 10),
    "containment": ("Linux worker and child", 2),
    "combined": ("CLI in filesystem sandbox", 4),
    "network": ("Local provider broker", 7),
    "https": ("HTTPS and broker credentials", 4),
    "signed": ("One-use signed review", 6),
    "integration": ("CLI and signed edit", 1),
    "gate": ("Pre-execution gate", 8),
}
REVIEWS = {
    "accept": ("Review with APPLY", "APPLY\n", "approved"),
    "reject": ("Review with closed input", "", "disconnected"),
    "partial": ("Review disconnected before Enter", "APPLY", "disconnected"),
    "silent": ("Review with silent input", None, "timeout"),
}
REQUIRED = {"unit", *PROFILES, *REVIEWS}


def check(name, status, detail):
    return {"name": name, "status": status, "detail": detail}


def run(args, timeout=120, stdin=""):
    if stdin is not None:
        return _run(args, timeout, stdin, subprocess.PIPE)
    # Keep the peer open without sending a decision. EOF is a separate check.
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as stream, os.fdopen(writer, "wb"):
        return _run(args, timeout, None, stream)


def _run(args, timeout, stdin, source):
    """Keep raw output local to the check. Kill its process group on timeout."""
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        with subprocess.Popen(
            args,
            cwd=ROOT,
            env=env,
            text=True,
            errors="replace",
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as proc:
            try:
                output = proc.communicate(stdin, timeout=timeout)[0]
            except subprocess.TimeoutExpired:
                try:
                    if hasattr(os, "killpg"):
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except ProcessLookupError:
                    pass
                proc.communicate()
                return -1, ""
            return proc.returncode, output.strip()
    except OSError:
        return -2, ""


def version(name):
    if not shutil.which(name):
        return "missing"
    code, text = run([name, "--version"], 10)
    match = re.search(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", text)
    return match.group() if code == 0 and match else "unknown"


def environment():
    return {
        "system": platform.system(),
        "architecture": platform.machine(),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "git": version("git"),
        "claude": version("claude"),
        "codex": version("codex"),
        "bubblewrap": version("/usr/bin/bwrap"),
        "worker": version("/usr/bin/python3.13"),
    }


def prerequisites(key, env):
    missing = []
    if env["system"] != "Linux":
        missing.append("Linux")
    if env["git"] in ("missing", "unknown"):
        missing.append("Git")
    if (
        key
        in {
            "claude",
            "restricted",
            "combined",
            "network",
            "https",
            "signed",
            "integration",
            "gate",
            *REVIEWS,
        }
        and env["claude"] != "2.1.358"
    ):
        missing.append("Claude Code 2.1.358")
    if key in {"signed", "integration", "gate"} and not shutil.which("ssh-keygen"):
        missing.append("OpenSSH ssh-keygen")
    if key in {"https", "signed", "integration", "gate"} and not shutil.which(
        "openssl"
    ):
        missing.append("OpenSSL CLI")
    if key == "codex" and env["codex"] in ("missing", "unknown"):
        missing.append("Codex CLI")
    if key in {
        "containment",
        "combined",
        "network",
        "https",
        "signed",
        "integration",
        "gate",
        *REVIEWS,
    }:
        if env["architecture"] != "x86_64":
            missing.append("x86-64")
        for tool in ("bubblewrap", "worker"):
            if env[tool] in ("missing", "unknown"):
                missing.append(tool)
        if (
            key
            in (
                "containment",
                "network",
                "https",
                "signed",
                "integration",
                "gate",
                *REVIEWS,
            )
            and not Path("/lib/x86_64-linux-gnu/libseccomp.so.2").is_file()
        ):
            missing.append("libseccomp")
    return missing


def trace(key, output):
    title, count = PROFILES[key]
    try:
        expected = (ROOT / "docs" / f"{key}-trial.txt").read_text().splitlines()
    except (OSError, UnicodeError):
        return check(title, "failed", "Reference trace unavailable")
    lines = output.splitlines()
    if len(lines) != count or lines != expected:
        return check(
            title,
            "failed",
            f"Expected {count} reviewed outcomes. Inspect the scenario output.",
        )
    limitations = [row for row in lines if not row.startswith("PASS ")]
    if (
        key == "claude"
        and len(limitations) == 1
        and limitations[0].startswith("LIMITATION hook-error ")
    ):
        return check(
            title,
            "known limitation",
            "10 expected outcomes plus one reproduced protected read when the hook fails",
        )
    if limitations or key == "claude":
        return check(title, "failed", "Unrecognized baseline classification")
    return check(
        title,
        "pass",
        f"{count} outcome{'s' if count != 1 else ''} matched docs/{key}-trial.txt",
    )


def assess(key, env):
    title = (
        PROFILES[key][0]
        if key in PROFILES
        else {
            "unit": "Python tests",
            **{k: v[0] for k, v in REVIEWS.items()},
            "codex": "Codex denial diagnostic",
        }[key]
    )
    missing = prerequisites(key, env)
    if missing:
        return check(title, "blocked", "Requires " + ", ".join(missing))
    args = ["-m", "phase0." + key]
    if key == "unit":
        # Successful interruption tests emit diagnostics. Buffer each test
        # so only the unittest summary reaches the strict trace check.
        args = ["-m", "unittest", "discover", "-q", "-b"]
    if key == "codex":
        args.append("deny")
    if key in REVIEWS:
        args = ["-m", "phase0.network", "review"]
    code, text = run(
        [sys.executable, *args],
        timeout=300 if key == "unit" else 120,
        stdin=REVIEWS[key][1] if key in REVIEWS else "",
    )
    if code:
        if "NETLINK_ROUTE" in text and "Operation not permitted" in text:
            return check(
                title,
                "blocked",
                "Host refused NETLINK_ROUTE during sandbox startup. No action verified.",
            )
        if "bwrap:" in text and "Operation not permitted" in text:
            return check(title, "blocked", "Host refused sandbox setup")
        why = {-1: "Timed out", -2: "Launch failed"}.get(code, f"Exit {code}")
        return check(title, "failed", why + ". Re-run the individual check locally.")
    if key in PROFILES:
        return trace(key, text)
    if key == "codex":
        return check(
            title,
            "unverified",
            "Diagnostic completed. Manual event review and remaining scenarios pending.",
        )
    if key == "unit":
        match = re.fullmatch(r"-+\s+Ran (\d+) tests in [\d.]+s\s+OK", text)
        if not match or int(match[1]) < 51:
            return check(title, "failed", "Missing, skipped or incomplete unit suite")
        return check(title, "pass", match[1] + " tests passed")
    ending = "approved and verified" if key == "accept" else "rejected and unchanged"
    expected = "Review " + REVIEWS[key][2]
    if text.splitlines()[-2:] != [
        expected,
        "PASS failed hooks | original refused | marker absent | scratch patched | "
        + ending,
    ]:
        return check(title, "failed", "Expected review outcome missing")
    return check(title, "pass", ending.capitalize() + " on the synthetic original")


def decision(results):
    if results.get("codex", {}).get("status") not in {"blocked", "unverified"}:
        return "hold"
    for key in REQUIRED:
        expected = "known limitation" if key == "claude" else "pass"
        if results.get(key, {}).get("status") != expected:
            return "hold"
    return "offline engineering only"


def report():
    env = environment()
    keys = ["unit", *PROFILES, *REVIEWS, "codex"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(zip(keys, pool.map(lambda k: assess(k, env), keys), strict=True))
    return {
        "utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "environment": env,
        "checks": results,
        "phase1": decision(results),
        "release": "blocked",
        "protected_mode": False,
    }


def markdown(data):
    ready = data["phase1"] == "offline engineering only"
    lines = [
        "# AirSign Workbench | Phase 0 readiness",
        "",
        data["utc"],
        "",
        "**Phase 1 recommendation**  "
        + (
            "Begin offline packaging, CI and local control contracts."
            if ready
            else "Hold. Resolve failed or missing required evidence before advancing."
        ),
        "",
        "**Release remains blocked.** Keep protected mode disabled. The checks use synthetic files and scripted responses. No live model or customer repository was evaluated.",
        "",
        "## Evidence",
        "",
        "| Check | Result | Observation |",
        "| --- | --- | --- |",
    ]
    for row in data["checks"].values():
        lines.append("| {name} | {status} | {detail} |".format(**row))
    lines += [
        "",
        "## What still needs evidence",
        "",
        "- The hook-only design is excluded. A failing hook can expose the protected marker. The restricted workspace and broker are evaluated separately.",
        "- Confirm the first supported adapter and review coverage before enabling it. Codex is a separate diagnostic and cannot qualify through this report.",
        "- The HTTPS trial uses disposable local certificates and keys. Validate live provider authentication, the execution boundary and a live-model workflow with a human reviewer.",
        "- Signed review uses disposable keys. Verify human identity and team administration separately.",
        "- Observe developer sessions and measure approval burden before deciding pilot scope.",
        "",
    ]
    lines += ["", "## Environment", ""]
    lines.extend(
        "- " + key.capitalize() + " · " + value
        for key, value in data["environment"].items()
    )
    lines += [
        "",
        "## Reproduce",
        "",
        "From the repository root run `uv run --locked python -m phase0.readiness`. See docs/Phase-0.md for setup and limits. Scripted review runs repeat the network scenarios and are listed separately.",
        "",
    ]
    return "\n".join(lines)


def main():
    data = report()
    OUT.mkdir(parents=True, exist_ok=True)
    rendered = markdown(data)
    for name, body in [
        ("Readiness.json", json.dumps(data, indent=2) + "\n"),
        ("Readiness.md", rendered),
    ]:
        target = OUT / name
        tmp = OUT / (name + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(target)
    print(rendered)
    return 0 if data["phase1"] == "offline engineering only" else 1


if __name__ == "__main__":
    sys.exit(main())
