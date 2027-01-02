"""Offline registration and configuration checks. No token or activation path."""

import json
import sys
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, ValidationError

from .domain import REPO, REPO_ID

SLUG = "airsign-bot"
OWNER_ID = 245568536
GRANTS = {"metadata": "read", "issues": "read"}
LIMIT = 65536


def registration() -> str:
    params = {
        "name": SLUG,
        "url": f"https://github.com/{REPO}",
        "public": "false",
        "webhook_active": "false",
        "request_oauth_on_install": "false",
        "issues": "read",
    }
    return "https://github.com/settings/apps/new?" + urlencode(params)


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Account(Strict):
    id: PositiveInt
    login: str
    type: str


class Installation(Strict):
    id: PositiveInt
    app_id: PositiveInt
    app_slug: str
    account: Account
    repository_selection: str
    permissions: dict[str, str]
    suspended_at: str | None
    events: list[str]


class Repository(Strict):
    id: PositiveInt
    full_name: str
    private: bool
    fork: bool


class Evidence(Strict):
    installation: Installation
    total_count: NonNegativeInt
    repositories: list[Repository]
    owner_only: bool
    webhooks_enabled: bool
    oauth_on_install: bool


def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def inspect(raw: bytes, app_id: int, installation_id: int) -> str:
    if len(raw) > LIMIT or type(app_id) is not int or type(installation_id) is not int:
        raise ValueError
    data = Evidence.model_validate(json.loads(raw, object_pairs_hook=unique))
    item = data.installation
    if (item.app_id, item.id, item.app_slug) != (app_id, installation_id, SLUG):
        return "identity_mismatch"
    if item.suspended_at is not None:
        return "installation_suspended"
    if (item.account.id, item.account.login, item.account.type) != (
        OWNER_ID,
        REPO.split("/")[0],
        "User",
    ):
        return "owner_mismatch"
    if (
        not data.owner_only
        or data.webhooks_enabled
        or data.oauth_on_install
        or item.events
    ):
        return "app_settings_mismatch"
    if (
        item.repository_selection != "selected"
        or data.total_count != 1
        or len(data.repositories) != 1
    ):
        return "selection_mismatch"
    repo = data.repositories[0]
    if repo.id != REPO_ID or repo.full_name != REPO or repo.private or repo.fork:
        return "repository_mismatch"
    if item.permissions != GRANTS:
        return "permissions_mismatch"
    return "snapshot_matches"


def main() -> int:
    args = sys.argv[1:]
    if args == ["registration"]:
        print(registration())
        return 0
    if len(args) != 3 or args[0] != "check":
        print(
            "Usage: app_setup registration | check APP_ID INSTALLATION_ID",
            file=sys.stderr,
        )
        return 2
    if any(
        not value.isascii()
        or not value.isdecimal()
        or value.startswith("0")
        or len(value) > 20
        for value in args[1:]
    ):
        print("Expected positive decimal App and installation IDs.", file=sys.stderr)
        return 2
    try:
        status = inspect(sys.stdin.buffer.read(LIMIT + 1), int(args[1]), int(args[2]))
    except (ValidationError, ValueError, RecursionError, OSError):
        status = "invalid_snapshot"
    print(
        json.dumps({"status": status, "live_verified": False, "writes_enabled": False})
    )
    return 0 if status == "snapshot_matches" else 1


if __name__ == "__main__":
    raise SystemExit(main())
