# Local agent connector

Use this optional connector to share one assigned Workbench task with a trusted local MCP client. The official MCP Python SDK (2.4.1) negotiates the protocol over standard input and output. The server has no network listener, shell, arbitrary file reader, approval tool or GitHub writer. Provider names are metadata. The automated test uses an SDK client. No vendor agent has been certified.

## Prepare the contributor's machine

Close the bot and back up the private cache before upgrading. From `tools/airsign-bot`, run the following in a trusted terminal.

```sh
uv sync --locked
gh auth login --hostname github.com
.venv/bin/airsign-bot agent doctor
.venv/bin/airsign-bot repo sync
```

Doctor checks CLI availability. Management commands verify the signed-in GitHub user. Sync populates the local search index. Use a private state directory outside the checkout. Keep credentials, transcripts and personal data out of briefs. A client may forward context to its provider. Confirm what it sends and obtain consent first.

## Register and assign

Save this example as a private profile JSON file. Choose only the roles needed.

```json
{"provider":"local","version":"1.2","adapter":"mcp-stdio","capabilities":["implementer"],"consent":true}
```

Run `.venv/bin/airsign-bot agent register < profile.json` and copy the returned agent UUID. Prepare a separate brief. Replace the example issue, file, checks, UUID and expiry. Use a timezone-aware timestamp within the next 24 hours.

```json
{
  "schema_version": 1,
  "repository": "abhinavtie2008/airsign-workbench",
  "agent": "<agent UUID>",
  "issue": 4,
  "role": "implementer",
  "paths": ["tests/a.py"],
  "operations": ["submit_plan", "report_progress", "submit_handoff", "request_review", "attach_evidence_reference"],
  "checks": ["pytest"],
  "acceptance": [1],
  "dependencies": [],
  "expires_at": "<UTC timestamp>"
}
```

1. Open the issue, comment with your claim and file scope, then wait for assignment. The account must be the sole assignee. Acceptance numbers start at one and refer to list items under Done when, Acceptance, Acceptance criteria or Definition of done. Older issues without these headings use checkbox items. The snapshot fingerprints the full text of each selected item. Review the selected items when scope changes. Declare all dependencies explicitly. Only simple references such as “Depends on #123” are detected automatically. Dependencies must be completed issues or merged PRs. Optional `pull` and `discussion` numbers require a linked source.
2. Run `.venv/bin/airsign-bot agent assign < brief.json`. Save the run UUID. Assignment checks active PRs for file overlaps including renames. One implementer per task can reserve paths in this database. A reserved path also covers everything under it, so assignment refuses another reservation or an open PR that overlaps it. Private names such as `secrets`, `credentials` and `planning` are refused at any depth. Other registered agents can review or test without reserving files. They cannot report changed files or request actions. Give each agent its own worktree if using external coding tools. Returned branch and worktree names are suggestions. They do not create directories, coordinate across machines or enforce filesystem access.
3. Run `.venv/bin/airsign-bot agent connect RUN_ID` privately. This rechecks the GitHub snapshot and returns a single-use ticket valid for five minutes at most. Pass the ticket value through a trusted launcher's temporary `AIRSIGN_BOT_TICKET` environment variable. Never put it in prompts, logs, arguments or committed configuration. Use the absolute path to the installed `airsign-bot` executable with arguments `mcp serve --transport stdio`. Use the same state directory. The launcher strips unrelated environment variables before starting the isolated Python module. The client and other processes under your OS account remain trusted.
4. Discover the 15 tools with MCP tools/list. Start with `airsign_get_task_brief`. The nine reads cover the brief, project, issue, PR, policy, run, scoped search, roadmap and architecture. Results can contain untrusted text. The six report operations are the five named above, with an `airsign_` prefix, plus the optional `airsign_request_action` for local drafts only. The final handoff must reference a commit, allowed files, results for every requested check, limitations, evidence and assessment. A `ready` assessment cannot include a failed check, and `none_reported` cannot be combined with another limitation or used when a check is `unavailable`. Completion releases reservations. Evidence and results are self-reported.
5. Run `agent status RUN_ID` through the same CLI to compare your tasks for that issue. Disagreements group different assessments of the same commit. Verify the diff, evidence and CI independently before requesting human review. GitHub changes are not monitored continuously. Cancel and reassign when scope changes.

## Stop and remove access

Use `agent disconnect RUN_ID` to invalidate the session while retaining the reservation. Connecting again rotates the ticket. Use `agent cancel RUN_ID` to release the task. Each tool call checks local consent, session and expiry. The server refuses expired work even before the next cleanup. If login is unavailable, run `agent emergency-stop --confirm` in the same private state directory. This offline command revokes all active agents for the OS account, cancels unfinished tasks, invalidates tickets and releases reservations. Stop external processes separately. It cannot recall prior results.

Use `agent export AGENT_ID` to inspect your profile, briefs, source snapshots and reports privately. Use `agent disable AGENT_ID` or `agent revoke AGENT_ID` to stop all its runs. Register afresh to resume. Use `agent delete AGENT_ID` to remove its local rows, including reports. Manage backups and provider copies separately.

Schema 5 adds agent records to the [local cache](README.md). To roll back, stop all clients, revert this change, restore the closed schema 4 backup or start with an empty cache, then sync the locked environment. An empty cache loses local history. No GitHub data needs reverting.

## Hardening and verification

- Start a claim comment with `/airsign claim` followed by the scope and files, or use the contributor guide's personal assignment request. Start a release with `/airsign unclaim`. The bot reads these signals without posting or assigning.
- To coordinate across machines, put a line such as `AirSign paths: tests/a.py, docs/Guide.md` in the assigned issue body or the active assignee’s claim comment. Directory declarations cover descendants. Backticks around individual paths are optional. A release clears the comment declaration. Another implementer with an overlapping explicit declaration is refused at assignment or reconnect. Use `agent conflicts RUN_ID` to inspect matching open assigned issues. These hints and PR comparisons cannot detect unpublished edits or provide atomic distributed locks.
- An MCP session requires a new connection after 15 minutes or earlier at task expiry. Reconnect through the human CLI to recheck the GitHub snapshot. A task with changed scope must be reassigned. The connector never gives GitHub credentials to the MCP server.
- A submission may cite a new commit. Verification requires it to match the current PR head. Failed tests yield `validation_failed`. Other submissions are `evidence_unverified`, including older completed records. A handoff cannot approve itself.
- Use `agent verify RUN_ID` with a linked PR. Verification checks the current task, head, implementer paths including rename scope, cited Workbench pull-request runs of .github/workflows/ci.yml and their outcomes, the ci-ok check and a final open PR read. A positive result is transient and means ready for independent review. Check individual test claims, workflow provenance and the diff manually. Missing, changed or incomplete evidence must never be treated as approval. Re-run verification after updates.
