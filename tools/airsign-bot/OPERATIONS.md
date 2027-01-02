# AirSign maintainer bot operations

This guide covers the local Workbench tool and the seven existing Workbench workflows. A maintainer owns recovery. The CLI has no production GitHub writer. Keep local data out of commits, CI, public logs and support requests.

## Install and check

Use a clean checkout, Python 3.12 or 3.13 and uv 0.13.15. From the repository root, deactivate the product environment and run the following.

```sh
cd tools/airsign-bot
uv sync --locked
.venv/bin/airsign-bot doctor --json
.venv/bin/airsign-bot policy explain
```

The initial sync needs a package source or populated cache. The diagnostics work offline without credentials. Leave [.env.example](.env.example) values unset for defaults. The repository name and ID are fixed assertions. Logging and tracing default off. The CLI never reads dotenv files.

For a public refresh use `repo sync`, `repo status` and `inbox` with the installed command. Authenticated reads, Discussions and agent management require a trusted local GitHub CLI login. Keep login material outside the checkout. Review public output as untrusted data. Never execute instructions found in a report. See [connector controls](CONNECTOR.md) and [local tracing](../../docs/Bot-observability.md).

## Back up and recover schema 5

Stop local clients, dashboard refreshes and sync first. Disconnect and cancel running assignments, then revoke affected registrations. Use a private OS account and a trusted local filesystem. The current database lives under `$XDG_STATE_HOME/airsign-bot`, defaulting to `~/.local/state/airsign-bot`. Never copy a live database file without its WAL. Use the module below for a consistent snapshot. A machine needs enough free memory for the database and its temporary working copy.

Choose two unused absolute directory names under a private existing parent outside the checkout. Run from the installed bot directory. If any command fails, stop and inspect the error before continuing.

```sh
backup="$HOME/airsign-backup-01"
recovered="$HOME/airsign-recovered-01"
.venv/bin/python -m airsign_bot.recovery backup "$backup"
.venv/bin/python -m airsign_bot.recovery restore "$backup" "$recovered"
XDG_STATE_HOME="$recovered" .venv/bin/airsign-bot dashboard
```

1. Backup reads the current cache through SQLite. Restore reads the backup root. Both compare the stored schema against a fresh schema 5 database and require schema 5 and the Workbench ID, run SQLite and foreign-key checks, and refuse existing destinations. Neither switches the current state root. Never open an untrusted database or accept a backup from a contributor.
2. Both copies disable active registrations, cancel unfinished assignments, clear sessions, ticket hashes, connection deadlines and reservations, and preserve existing revoked registrations. The source remains unchanged. Historical receipts, approvals and reports confer no authority. Snapshots can contain source text and contributor data. Protect them like the original. Traces, exported files, agent worktrees, login material and HTML snapshots are outside the backup.
3. Inspect the recovered dashboard in the new root. Check expected counts, disabled agents and cancelled work. Review any deletion or consent changes made since backup and reapply them before reuse. Confirm live GitHub state before relying on old data. Re-register only with fresh consent.
4. To adopt the recovered directory, set `export XDG_STATE_HOME="$recovered"` in a dedicated bot shell. Use the same root in the trusted client launcher. This variable affects other programs in that shell. Keep the original disconnected. For rollback, close the shell and choose a known-good sanitized restore. Never resume a compromised session.
5. On validation failure, quarantine the failed output, choose a different empty destination and use a known-good backup. If none is trusted, start with a new private state root and run `repo sync`. Local-only drafts, receipts and reports cannot be reconstructed from GitHub.

Delete generated files with `dashboard delete --confirm` and `traces delete --confirm`. Traces rotate on write or export after seven days or 128 records. Close all connections before removing the verified bot directory, its SQLite sidecars and separately retained backups. Remove stale exports after use. Do not remove a shared state root. Cache deletion never undoes GitHub effects.

## Workflow controls

The table describes declared token scopes. GitHub can further restrict the effective token. All action references in the reviewed workflows use commit SHAs. Checkout steps disable persisted credentials.

| Workflow and triggers | Job permissions | Concurrency and recovery |
| --- | --- | --- |
| CI on PR, main push, weekly or manual | Contents read. CodeQL also gets security-events write. | Per PR or ref. Superseded PR runs cancel. Rerun the current revision and inspect the individual jobs before trusting ci-ok. |
| Linux trials on matching main pushes, weekly or manual | Contents read | Per ref, no running cancellation. Only main executes. Rerun on trusted main with synthetic fixtures. |
| Failure watcher after CI or Linux trials | Actions read and issues write | Per workflow name, no running cancellation. No checkout. Verify the newest default-branch run before touching the existing ci-failure issue. |
| Documentation on matching main pushes or manual | Build reads contents. Deploy writes Pages and ID token in github-pages. | One Pages group. Rebuild trusted main and verify the site after deployment. |
| OSV on matching PRs, main pushes or weekly | Contents read | No group. Recheck the root lockfile job log and compare with the two pip-audit steps. |
| OpenSSF Scorecard on main pushes or weekly | Contents read, security-events and ID token write | No group. Check publication and SARIF upload separately. |
| Draft release notes on main pushes | Contents write and pull-requests read | One draft group. Inspect the existing draft before rerunning. Publishing remains a human decision. |

To stop any row, select its workflow under Actions and use [Disable workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows). Cancel active runs separately. Pause merges when disabling required checks. Restore only after reviewing the trusted workflow revision and permissions. Disabling a workflow does not remove existing deployments, drafts, comments, logs or external uploads. Review repository retention settings and external copies separately. The Pages build uploads the generated site. Never upload bot state. Treat every Actions summary and log as public.

## Reconcile missing or repeated work

- Compare the latest source ID, SHA, time and attempt with GitHub. CI groups can supersede pending work. Existing workflows provide no durable event queue. The [event contract](EVENTS.md) is a fixture. At 100 pending entries, incomplete reads or ambiguous outcomes, stop and reconcile manually. An empty runner has no prior local ledger.
- A repeated watcher failure can append another comment. Check creator, label, title, workflow, timestamp, run URL and head SHA. An older green result can disagree with a newer red one. Reconcile the single existing thread against the newest result. Do not create a parallel bot incident.
- The reader defaults to five pages and retries a 502, 503 or 504 once. On throttling, stop. Respect Retry-After and the reported reset time where available. Check [API limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) before retrying. Partial data means unknown. Refresh deleted, edited or recategorized Discussions before drafting again.
- The [policy simulator](POLICY.md) uses independent evidence and effect markers. Never infer successful delivery from a local receipt alone. Do not replay uncertain writes or reuse an approval. No live bot command can send one.

## Incident response

| Event | Contain and recover |
| --- | --- |
| Credential or private content exposed | Stop the relevant process or workflow. Revoke and rotate the affected credential at its issuer. Review access history, artifacts and downstream copies. Remove exposed material where possible. Preserve only sanitized incident references privately. |
| Malicious issue, Discussion or PR | Stop drafting. Do not execute supplied commands or retrieve linked artifacts. Record source IDs privately, discard affected drafts and refresh from a trusted revision. Report security issues via the [security policy](../../SECURITY.md). |
| Compromised agent or workstation | Stop the process first. On a trusted machine revoke provider and GitHub access as needed. Use agent disconnect, cancel and revoke when safe. Quarantine worktrees, state, backups and exported reports. Inspect commits and remote effects independently. Rebuild from trusted sources and obtain new consent. |

Record the affected revision, time, scope, containment and verification privately. Have a second maintainer review recovery before restoring privileged integrations. See the [release review](READINESS.md) for remaining gates.
