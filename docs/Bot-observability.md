# Optional local bot observability

Tracing starts **off**. These settings apply only to the optional maintainer CLI for the public Workbench repository. No provider SDK, content capture, remote exporter, service account or paid hosting is required. [Langfuse](https://langfuse.com/docs) remains a possible future local experiment. Any other project or destination needs a separate opt-in.

## Record a diagnostic

Run these commands in `tools/airsign-bot` after [setup](Maintainer-bot.md).

```sh
AIRSIGN_BOT_TRACE=local uv run --locked --offline airsign-bot doctor
uv run --locked --offline airsign-bot traces export
uv run --locked --offline airsign-bot traces delete --confirm
```

Set the variable for an individual invocation. The CLI records a completion event for doctor, repository, inbox, issue, PR, Discussion and agent management commands. It excludes the MCP server, approval logic, dashboard and trace management. The existing doctor log setting operates independently.

Use `AIRSIGN_BOT_TRACE=counts` to print only success and failure counts for the invocation to standard error. This setting does not sanitize normal command output. Treat Actions output as public. Local tracing, export and deletion are refused or ignored under CI. No workflow opts in automatically.

## Data boundary

The recorder accepts a fixed repository, optional public issue number, opaque trace and run UUIDs, optional parent UUID, allowlisted provider, model and template identifiers, duration, optional token counts and bounded failure codes. Successful task control commands reuse their run UUID as the trace ID. Child events retain the trace and reference the parent run. Other CLI calls create independent traces. Model and token usage stay unknown when absent.

Agent validation refusals and GitHub access denials are recorded as `denied`. Operational failures such as throttling are `unavailable`. Invalid trace modes stop dispatch without recording the supplied value.

The recorder rejects extra fields before serialization. Keep code, diffs, prompts, tool arguments, contributor conversations, credentials and private data out of events. Tests use synthetic markers and compare fixture variants with expected outcomes, reviewer scores and latency. These fixtures give no evidence of live model performance.

## Retention and recovery

Each completion creates a private single-record JSONL file in the bot state directory. Local writes and exports prune files older than seven days and keep the newest 128 private single-link regular files. Unsafe entries are skipped and left for manual cleanup. They do not block pruning of eligible files or count towards that limit. There is no background cleanup while idle. Export revalidates every record before writing to standard output. Empty or invalid records are skipped. Export prints a skipped count to standard error and fails if all available records were skipped. Treat exported copies and backups as private and delete them separately.

Failures drop the event. The CLI reports the invocation's drop count to standard error when possible. Check private directory permissions and free space. A failed exporter cannot resubmit a command, retry a model or change an approval. Unset the variable to stop tracing. Deleting traces leaves the SQLite cache and dashboard intact.
