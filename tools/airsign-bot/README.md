# AirSign maintainer diagnostics

This optional Python project is specific to AirSign Workbench. It has its own environment and lockfile. Run these commands from the repository root with uv 0.13.15 and Python 3.12 or 3.13. Deactivate any product environment first.

```sh
cd tools/airsign-bot
uv sync --locked
uv run --locked --offline airsign-bot doctor
uv run --locked --offline airsign-bot doctor --json
```

Initial setup may download packages. The installed command reads four optional shell variables listed in [.env.example](.env.example). It never loads dotenv files. Leave them unset for defaults. The repository name and numeric ID are assertions about the fixed target. An override must match exactly. The report includes the public target, presence flags and log mode. An OK result means these settings passed local validation. It says nothing about GitHub access or CI.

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

CI runs the following coverage and wheel checks on Python 3.12 and 3.13. For the wheel comparison, first run `uv sync --locked` at the repository root as well. Coverage.py is a separate pinned CI tool. Its first use can download packages.

```sh
uv run --locked --with coverage==7.18.1 coverage run -m pytest -q
uv run --locked --offline --with coverage==7.18.1 coverage report
bash check-wheel.sh
```

The branch-aware coverage gate is 85%. The existing test matrix must succeed for ci-ok. The security job audits the nested lock separately. Dependabot monitors the tooling directory. The product lock and installation remain independent.

## Local ledger

The ledger API is for internal use. Doctor stays stateless. No background process opens the cache. All examples in tests use synthetic records. GitHub is authoritative for shared state.

- Domain records use schema version 1, UUIDs and UTC times. GitHub object IDs and URL numbers are separate. A source revision must increase for each object. Adapters must provide a consistent revision sequence and stable event UUID across retries.
- Records are immutable snapshots. Save referenced records first. The cache accepts one Workbench repository ID. It records references, typed statuses and digests. Adapter state is excluded. Never supply credentials, free text or session transcripts.
- A draft stores a digest of the proposed body. Its approval hash also covers the operation, repository, target identity, state and revision. An approval record represents a claim. Identity verification, authority, actual submission and single-use execution are outside this module.
- One local event can create one draft. A matching replay returns the original draft, which may now be stale. A conflicting replay fails. Never infer permission to act from a receipt. No receipt is shared between runners.

## Storage and rollback

Opening the cache creates `$XDG_STATE_HOME/airsign-bot/workbench.sqlite3`, defaulting to `~/.local/state/airsign-bot/workbench.sqlite3`. Use a private local directory outside the checkout. SQLite uses WAL and foreign keys. The first migration creates the record and snapshot tables. The second adds local receipts. Newer schemas are refused.

Close all connections before removing the database and its matching `-wal` and `-shm` files. This discards local-only drafts, evidence and duplicate protection. Reopening creates an empty cache. Reapplication of trusted snapshots can rebuild the projection. Sync is manual and cannot restore local-only records. Deletion has no effect on GitHub. Revert the ledger change to return to the standalone diagnostic.

Follow the root [contribution guide](../../CONTRIBUTING.md) and [security policy](../../SECURITY.md). The repository ownership rules apply here. To uninstall, remove only the nested virtual environment and its build output. Reverting the bootstrap also removes the guide, navigation entry and changelog line. Remove local cache files separately as described above.

## Inspect the public Workbench repository

After installing the tool, run these commands from the tool directory.

```sh
uv run --locked --offline airsign-bot repo sync
uv run --locked --offline airsign-bot repo status
uv run --locked --offline airsign-bot repo search "assignment" CONTRIBUTING.md
uv run --locked --offline airsign-bot repo links pr:104
```

The uv offline flag controls package downloads. **Sync and status contact GitHub.** They use anonymous REST reads by default. Append `--gh` after sync or status to opt into the local GitHub CLI account after `gh auth login`. Use a trusted gh executable and read-only access. The adapter uses the github.com credential only for api.github.com. Never pass a token on the command line. Missing authentication fails explicitly. The internal discussion reader requires authentication and fixed GraphQL queries. Nested replies mark a thread incomplete. No Discussion text enters the index.

Sync refreshes metadata for issues, PRs and workflow runs and checks the public default branch. The third SQLite migration adds an FTS5 index. It stores **public source text** in the same local database. By default the root README, contributor and security guides, Markdown under docs, and Python under runtime and tests qualify. Authenticated `repo sync --gh` also includes the public maintainer Python sources, tests and named guides. An anonymous sync removes these additional files. Hidden paths, symlinks and named sensitive patterns are excluded. Callers of Index.sync can supply additional exclusion globs. This path policy cannot identify every secret. Keep the cache private.

The index compares blob IDs and retrieves changed files at the selected SHA. It removes paths that leave scope. Files over 256 KiB, more than 128 eligible files, truncated trees, a moving head or incomplete metadata prevent replacement. The workflow graph keeps at most 500 recent run IDs and resumes from the last high-water ID. A windowed refresh reports `recent_window`. Historical edges can persist until eviction. Consult live GitHub evidence for decisions. Reads have a five-page default per collection and a 4 MiB response cap. A throttled request may return a reset timestamp. Wait for capacity before rerunning. There is no automatic retry of a submission.

Search and links work offline. Search matches a case-sensitive literal phrase at token boundaries within a line. The optional prefix limits paths. Up to 50 matches include a commit permalink and line. Indexed text proves that words were present. It does not prove that a proposed feature exists. Links return up to 200 adjacent relationships for issue, PR, workflow run, contributor, commit or file nodes and local record UUIDs. Graph metadata is observed separately from the source commit. Offline freshness is unknown. Use status to check branch and SHA, then sync to refresh. Status does not certify current issue or workflow state.

The [event fixtures](EVENTS.md) remain disabled. Reconciliation compares fresh records and paginated markers with the expected source, actor and body. It never submits a change. Missing evidence after an attempted submission requires manual review.

To roll back, close all cache users and archive the private database together with its WAL and SHM files before reverting. The previous tool refuses schema 3. Restore a pre-upgrade backup or start with an empty cache. Deleting the cache loses local drafts and receipts.

## Local maintainer inbox

Run these commands in a trusted local shell after setup. Use the installed executable or prefix each invocation with `uv run --locked --offline`. The uv flag only affects dependency resolution. All reports below read GitHub. They refuse to run when CI or GITHUB_ACTIONS is set. Keep stdout private. Reports can contain untrusted excerpts, proposed replies and review notes.

```sh
airsign-bot inbox
airsign-bot inbox --changes
airsign-bot issue triage --number 103
airsign-bot issue similar --number 103
airsign-bot issue starter documentation
airsign-bot pr review --number 104
airsign-bot discussion inspect --number 1
airsign-bot discussion summarize --number 1
airsign-bot discussion draft-answer --number 1
airsign-bot discussion draft-issue --number 1
airsign-bot discussion community-report
```

Substitute an existing Discussion number. Discussion commands always require GitHub CLI authentication. For inbox, issue and PR reports, append `--gh` to use that credential instead of anonymous REST. Inbox and issue reports can then include Discussions. The bot needs read access only. It never requests privileged scanner details. No automatic triggers, publication, cloud model or remote state.

### Reading the output

- **Inbox.** Inspect blockers, possible competing claims, unanswered issues, out-of-date approvals and required check results. Each row identifies evidence, revision and a human next step. The changes flag filters the items list against the last successful observations. Summary fields remain visible. Anonymous and authenticated views have separate histories. Incomplete reads do not clear prior rows. Check the completeness fields before drawing conclusions.
- **Issues.** Title overlap suggests related work. Confirm with the original authors. Scope, handoff and dependency detection use wording and current GitHub records. Missing or ambiguous history requires human confirmation. Starter recommendations match explicit interests against issue titles. Check comments and wait for assignment. The optional advisor interface accepts validated suggestions only. No model is connected.
- **PRs.** The seven perspectives are a checklist for independent review. Check the target and revision before relying on a result. Patch counts reveal some omissions. Assertion matching cannot establish correctness. Inline annotation grouping uses matching fingerprints and available producer baselines. Unknown evidence stays unknown. The owner reader handles the repository's current wildcard rule. More complex ownership rules require manual review. No PR code runs. Repeated patch analysis is cached only within the current process.
- **Discussions.** All seven Workbench categories are supported. Setup guidance requires a matching indexed citation. Run repo sync first and confirm freshness with repo status. Summaries are bounded quotes. Weekly reports use the last seven days of activity. Nested replies can leave coverage partial. The only exact command names recognized after `/airsign ` are help, summarize, explain, similar, draft-answer, draft-issue and community-report. A recognized comment never starts a command. Bot comments are ignored. Drafts are regenerated from reads and never stored. Discard any exported draft after source changes.
- **Workflow evidence.** CI, dependency checks, CodeQL, Scorecard, Linux trials, docs and release signals refer to runs or checks. A status does not prove the absence of vulnerabilities. OSV offers text logs only. The combined secrets and audit job cannot establish which step failed. Optional main-only Codecov uploads cannot provide changed-file PR coverage. Failure watcher links require the bot author, run and short SHA. Release summaries list merged PR links since the latest available published release. No draft release is requested.

### Local state and rollback

Schema 4 stores inbox fingerprints and previously reviewed commit IDs. No report body is stored. Earlier versions reject this schema. Close cache connections and preserve a private backup before upgrading. For rollback, revert the milestone and restore a pre-upgrade database or rebuild an empty cache as described above. No hosted change needs reversal.

## Maintainer policy

Run `airsign-bot policy explain` offline to see operation levels and the default denial rule. Live writes are disabled. See the [policy and recovery contract](POLICY.md) for the two synthetic execution cases, review requirements and limits.

## Local MCP client

See [Local agent connector](CONNECTOR.md) for registration, assignment, credential handling, review and rollback.

## Private dashboard and tracing

Run `uv run --locked --offline airsign-bot dashboard` to generate a private local HTML snapshot. See the [dashboard guide](../../docs/Maintainer-bot.md#read-a-private-dashboard) for viewing, optional public reads and cleanup. The dashboard works with [tracing](../../docs/Bot-observability.md) disabled. The default is `AIRSIGN_BOT_TRACE=off`. Only `off`, `counts` and `local` are accepted, with exact spelling. Invalid values stop the command before it runs. Before reverting this milestone, remove any generated dashboard and trace files using the documented deletion commands. No schema migration is needed.

## Operations and release review

Use the [operations guide](OPERATIONS.md) for safe schema-5 backup and restore, workflow controls, retention and incident response. Check the [release review](READINESS.md) before relying on a capability or proposing a release.

## Maintainer review reminders

Only a current-head approval from a different human account listed in the PR base revision's single wildcard CODEOWNERS rule clears the independent-review reminder. Unsupported rules, missing evidence and incomplete review histories need human review. This is an advisory inbox check. GitHub rules determine merge eligibility.

Use `airsign-bot dashboard --watch` for a local-only refresh every 60 seconds. Open the generated file while the command is running. Ctrl+C restores a static snapshot. Stop the watcher before deleting the file. Public GitHub refresh remains manual.
