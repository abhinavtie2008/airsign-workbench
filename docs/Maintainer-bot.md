# Maintainer bot

Use the optional offline diagnostic to check the local target settings for AirSign Workbench. Contributors can run the product and its tests without installing this tool.

From the repository root with uv and Python 3.12 or 3.13, run the following commands.

```sh
cd tools/airsign-bot
uv sync --locked
uv run --locked --offline airsign-bot doctor --json
```

Setup may download dependencies. After setup, doctor runs locally without a token. Look for `status` equal to `ok` and `mode` equal to `offline`. A false configuration flag means the default was used. If validation fails, unset the three optional settings described in the [tool README](../tools/airsign-bot/README.md) and retry.

Doctor cannot check live permissions, assign issues, review pull requests or change GitHub. It stores no records and exports no telemetry. Continue to [comment on an issue and wait for assignment](../CONTRIBUTING.md) before starting work.

## Local ledger for developers

The package also contains an internal record model and a disposable SQLite cache. The cache can track source revisions, task handoffs and evidence, and deduplicate a local draft across restarts. No GitHub event listener or executor is active. A recorded approval does not authorize a GitHub change.

The diagnostic never opens the database. Developers using the storage module should read the [cache location and removal instructions](../tools/airsign-bot/README.md#storage-and-rollback). Removing the cache loses all local-only work and receipts.
