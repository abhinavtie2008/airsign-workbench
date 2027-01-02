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

The package contains an internal record model and a disposable SQLite cache. The cache can track source revisions, task handoffs and evidence, and deduplicate a local draft across restarts. No GitHub event listener or executor is active. A recorded approval does not authorize a GitHub change.

The diagnostic never opens the database. Developers using the storage module should read the [cache location and removal instructions](../tools/airsign-bot/README.md#storage-and-rollback). Removing the cache loses all local-only work and receipts.

## Read-only repository search

From the tool directory, run `uv run --locked --offline airsign-bot repo sync` to read the public Workbench repository from GitHub. The uv flag only prevents dependency downloads. Sync stores selected public source lines and repository relationships locally. Check the default branch revision with `airsign-bot repo status`.

After sync, try `airsign-bot repo search "assignment" CONTRIBUTING.md` for commit-linked results or `airsign-bot repo links pr:104` for related records. Both operate offline and report unknown freshness until you check the live branch separately.

See [access, limits and rollback](../tools/airsign-bot/README.md#inspect-the-public-workbench-repository). Event workflows remain disabled.

## Review repository activity locally

Run `airsign-bot inbox` for a maintainer summary, then `airsign-bot inbox --changes` to see changed attention items. Use `airsign-bot issue triage --number 103` or `airsign-bot pr review --number 104` to inspect a source. These commands contact GitHub and produce private local reports.

For an authenticated seven-day Discussion summary, run `gh auth login` and then `airsign-bot discussion community-report`. The assistant can prepare drafts. It cannot post, assign, approve or merge. Verify links, revision and coverage before acting. See the [local maintainer guide](../tools/airsign-bot/README.md#local-maintainer-inbox) for limitations and schema 4 rollback.

## Inspect the action policy

Run `airsign-bot policy explain` locally. The command reports what the bot may read, analyze or draft and which actions require review. The executor is disabled by default and has only a test host. No GitHub publisher or environment is configured by this change. See the [policy table and recovery procedure](../tools/airsign-bot/POLICY.md).

## Local task coordination

The [local agent connector](../tools/airsign-bot/CONNECTOR.md) shares an assigned issue with a trusted MCP client and records unverified handoffs. Human review remains required.

## Read a private dashboard

From the installed bot environment run `airsign-bot dashboard`. Open `$XDG_STATE_HOME/airsign-bot/dashboard.html` in a browser. The default path is `~/.local/state/airsign-bot/dashboard.html`. The file shows the local OS account's task states, agent capabilities, consent and recorded requests awaiting review. Use a separate OS account or private state directory per contributor. Anyone with access to the file can read the snapshot.

Run `airsign-bot dashboard --github` to include anonymous public reads of issues, blockers, open pull requests and default-branch workflows. Follow the source links for evidence. PR checks cover up to ten open PRs. Missing evidence, pagination limits or rate limits can leave the view incomplete. Release readiness always needs independent verification.

The approval panel separates pending ledger records from recorded review requests and action drafts across all runs. Historical requests can include completed tasks. A missing PR check appears as unknown. Release review reports failed or interrupted, unresolved and unexamined PR gates separately from workflow results. Compare the short commit SHA on each workflow with the revision under review.

The snapshot has no listener, scripts, approval controls or automatic refresh. Regenerate it and reload the browser after changes. A failed refresh can leave the previous file in place. Check its UTC timestamp. Run `airsign-bot dashboard delete --confirm` to remove it. Delete any browser or backup copies separately. Keep this file outside the checkout and published documentation.

[Optional local tracing](Bot-observability.md) is independent of the dashboard.

## Recovery and release checks

Use the [operations guide](../tools/airsign-bot/OPERATIONS.md) to make a private schema-5 backup and recover into a new state directory. Recovery disables agent access in the copy and leaves the original untouched. The [release review](../tools/airsign-bot/READINESS.md) lists the supported scope, workflow limits and outstanding human checks.
