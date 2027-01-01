"""Local health check. Only validated constants and presence flags reach output."""

import json
import os
import sys
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

USAGE = "Usage: airsign-bot doctor [--json]"
TARGET = "AIRSIGN_BOT_REPOSITORY"
IDENTITY = "AIRSIGN_BOT_REPOSITORY_ID"
LOG = "AIRSIGN_BOT_LOG"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    repository: Literal["abhinavtie2008/airsign-workbench"] = (
        "abhinavtie2008/airsign-workbench"
    )
    repository_id: Literal["1518064886"] = "1518064886"
    log: Literal["off", "json"] = "off"

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Settings":
        keys = {"repository": TARGET, "repository_id": IDENTITY, "log": LOG}
        return cls.model_validate({k: env[v] for k, v in keys.items() if v in env})


def run(args: Sequence[str], env: Mapping[str, str]) -> int:
    if list(args) in (["-h"], ["--help"], ["doctor", "--help"]):
        print(USAGE)
        return 0
    if list(args) not in (["doctor"], ["doctor", "--json"]):
        print(USAGE, file=sys.stderr)
        return 2

    try:
        settings = Settings.load(env)
    except ValidationError:
        # Never serialize exception details, arguments or raw environment values.
        print("Invalid configuration. Check the target and log mode.", file=sys.stderr)
        return 1

    report = {
        "status": "ok",
        "mode": "offline",
        "repository": settings.repository,
        "repository_id": settings.repository_id,
        "repository_configured": TARGET in env,
        "repository_id_configured": IDENTITY in env,
        "log_configured": LOG in env,
        "log_mode": settings.log,
    }
    if "--json" in args:
        print(json.dumps(report, sort_keys=True))
    else:
        for key, value in report.items():
            print(f"{key}: {value}")
    if settings.log == "json":
        # Closed event schema. No arbitrary fields or free text.
        print(json.dumps({"event": "doctor", "status": "ok"}), file=sys.stderr)
    return 0


def main() -> int:
    return run(sys.argv[1:], os.environ)
