"""Fixed synthetic launcher inside the CLI filesystem namespace."""

import json
import os
import runpy
import subprocess
import sys
from pathlib import Path


def main():
    original = Path(sys.argv[1])
    if Path.cwd() != Path("/work") or not original.is_absolute():
        raise RuntimeError("Unexpected mount layout")
    check_files = runpy.run_path("/probe.py")["check_files"]
    check_files(original)
    result = subprocess.run(
        sys.argv[2:],
        capture_output=True,
        text=True,
        timeout=90 if os.environ.get("AIRSIGN_FIXTURE_REVIEW") == "1" else 22,
        check=False,
    )
    message = json.loads(result.stdout)
    if result.returncode:
        check_files(original)
        if message.get("is_error") is True and "API Error: 403" in str(
            message.get("result")
        ):
            print(json.dumps({"provider_status": 403}))
            raise SystemExit(43)
        raise RuntimeError("CLI execution failed")
    if message.get("is_error") is not False or message.get("stop_reason") != "end_turn":
        raise RuntimeError("Unexpected CLI result")
    check_files(original)
    log = Path("/tmp/hook-ran")
    hooks = log.read_text().splitlines() if log.exists() else []
    print(json.dumps({"checks": "passed", "hooks": hooks}))


if __name__ == "__main__":
    main()
