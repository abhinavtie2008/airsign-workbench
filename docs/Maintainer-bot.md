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
