# AirSign maintainer diagnostics

This optional Python project is specific to AirSign Workbench. It has its own environment and lockfile. Run these commands from the repository root with uv 0.13.15 and Python 3.12 or 3.13. Deactivate any product environment first.

```sh
cd tools/airsign-bot
uv sync --locked
uv run --locked --offline airsign-bot doctor
uv run --locked --offline airsign-bot doctor --json
```

Initial setup may download packages. The installed command reads three optional shell variables listed in [.env.example](.env.example). It never loads dotenv files. Leave them unset for defaults. The repository name and numeric ID are assertions about the fixed target. An override must match exactly. The report includes the public target, presence flags and log mode. An OK result means these settings passed local validation. It says nothing about GitHub access or CI.

Logging defaults to off. Set `AIRSIGN_BOT_LOG=json` to emit one local success event to stderr. Only the event name and status are allowed. No credentials are needed. Invalid settings return 1, usage errors return 2 and success returns 0. Errors use fixed messages on stderr, even in JSON mode.

## Verification

From this directory after sync, run the following checks.

```sh
uv lock --check --offline
uv run --locked --offline ruff check src tests
uv run --locked --offline ruff format --check src tests
uv run --locked --offline mypy src tests
uv run --locked --offline python -m pytest -q
uv build --offline --wheel
```

For an optional coverage check, use an environment with coverage.py and the test dependencies. Run `python -m coverage run -m pytest` followed by `python -m coverage report`. The configured branch coverage gate is 85%. Coverage.py is outside this lock.

## CI proposal for separate review

The root lint, type and test commands target product paths. Add a separate job in the existing CI matrix for the checks above on both Python versions. Use the reviewed uv bootstrap from #99. Install from the nested lock, test the installed wheel outside the checkout and verify that the product wheel excludes this package. Require explicit success in ci-ok. Keep the job read-only, without credentials or uploaded diagnostics.

Dependabot currently targets the root uv project. Add a separate directory entry with the same uv_build exception. Verify nested lock discovery in OSV and the dependency audit using file lists before adding scans. Review Python analysis coverage for this path. Keep workflow changes under independent review per #97. This bootstrap adds no workflows.

Follow the root [contribution guide](../../CONTRIBUTING.md) and [security policy](../../SECURITY.md). The repository ownership rules apply here. To uninstall, remove only the nested virtual environment and its build output. Reverting the bootstrap also removes the guide, navigation entry and changelog line. No stored data or service needs migration.
