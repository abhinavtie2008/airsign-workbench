# AirSign Workbench

[![CI](https://github.com/abhinavtie2008/airsign-workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/abhinavtie2008/airsign-workbench/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Give developers a way to see what a coding agent intends to do, control consequential actions before they happen and review the evidence afterwards.

**Development build · 0.1.0.dev0** · The CLI records sessions, evaluates proposed actions, reviews disposable edits and runs a fixed Linux test. Agent execution and protected mode remain disabled.

**New contributor?** Start with the [first contribution walkthrough](docs/Start-here.md). Before branching or starting work, [comment on the issue and confirm assignment](CONTRIBUTING.md#claim-every-task). This includes maintainers.

## Quick start

Use Python 3.12, Git, OpenSSH (including ssh-keygen), OpenSSL and uv 0.13.15 on Linux. Run these commands from the repository root. Initial setup downloads the locked dependencies unless the uv cache is populated.

```bash
bash scripts/bootstrap.sh
uv run --offline --locked airsign --version
uv run --offline --locked airsign doctor
uv run --offline --locked python scripts/check.py
bash scripts/check-wheel.sh
```

Use `airsign doctor --json` inside the environment for machine-readable results. The command reports the installed version, Python version and whether Git is on PATH. It also reports each prerequisite for `airsign test-fixture` as present or missing: `/usr/bin/bwrap`, `/usr/bin/python3.13`, libseccomp, the x86-64 library paths and user namespaces. Missing sandbox prerequisites do not change the exit status. The command returns exit 1 if Git is missing. The check launches no agent, starts no process and writes nothing to the workspace. No agent CLI, model account or API key is required.

The project name is `airsign-workbench`. The package and executable are both `airsign`. See [contributor setup](CONTRIBUTING.md) for packaging and CI details.

## Record a session

Run the following from the checkout after setup. The provider and agent names are local labels. This example records the task without contacting a provider.

```bash
uv run --offline --locked airsign init
uv run --offline --locked airsign session start examples/mandate.json --provider local --agent reviewer
```

Copy the project and session UUIDs from the returned binding. Substitute those values for PROJECT_ID and SESSION_ID below. Change the objective or limits in a copy of the sample mandate before submitting a revision.

```bash
uv run --offline --locked airsign session show SESSION_ID
uv run --offline --locked airsign session revise SESSION_ID revised.json --project-id PROJECT_ID --expected-revision 1
uv run --offline --locked airsign session show SESSION_ID --revision 1
```

Use the same working directory for each command or pass `--root PATH` to each. The workspace ID follows the canonical directory path. Each start creates independent session and agent instance IDs. Revisions append to the session history. If the expected revision is stale, reload the session and review the changes before retrying.

The [sample mandate](examples/mandate.json) declares literal relative paths, exclusions, action and time limits, and success criteria. The CLI validates and stores these declarations. Policy enforcement and execution are pending. Path checks are syntactic and do not resolve file links.

On Linux the local registry is stored as plain SQLite data in `$XDG_STATE_HOME/airsign/registry.sqlite3` or `~/.local/state/airsign/registry.sqlite3`. It includes the owner identifier, absolute project path and full mandate history. Keep credentials out of mandate files. IDs identify records and do not authenticate users.

## Preview a policy decision

Use the session ID from the sample above. Enter the number of actions already used and elapsed seconds to simulate a point in the session.

```bash
uv run --offline --locked airsign session preview SESSION_ID edit src/normalize.py --actions-used 0 --elapsed-seconds 10
```

The sample returns `review` with medium risk and rule `edit.listed`. Reading that same file returns `allow` with low risk. When the 12-action budget is exhausted, both operations return `deny` with high risk.

The local-v1 policy uses exact file names. Exclusions include descendant paths. The policy denies unsupported operations, unknown policy versions, mismatched identities, exhausted limits, invalid paths, Git metadata and environment files. The decision records the rule, reason, usage, session binding and proposed action. A successful CLI exit indicates a completed preview. Inspect the JSON outcome to see the decision.

This is a simulation. Usage comes from the operator. The preview does not reserve budget, inspect filesystem links, grant approval or execute an action.

## Record and replay a simulation

Start a fresh session with the sample mandate. Use its session ID and current revision. Copy the returned action ID into the second command if the outcome is `allow`.

```bash
uv run --offline --locked airsign session propose SESSION_ID read src/normalize.py --expected-revision 1
uv run --offline --locked airsign session finish SESSION_ID ACTION_ID succeeded
uv run --offline --locked airsign session replay SESSION_ID
```

Each proposal consumes one simulated action, including denied attempts. Elapsed time starts at session creation and includes idle time. Revising a mandate preserves both counters and closes earlier proposals to further results. Preview leaves the timeline unchanged.

An allowed proposal accepts one operator-reported result of `succeeded`, `failed` or `skipped`. Review and deny decisions only accept `skipped`. A missing result means no outcome was reported. These commands never execute a tool, approve a change or verify that work happened.

Replay prints one JSON event per line in session sequence order across revisions. It reads saved decisions without evaluating them again. Receipts include IDs, timestamps, operation category, usage, policy version, risk, outcome and rule ID. They omit target paths, command text, tool output and free-form explanations. Unknown operations appear as `unsupported`. Keep secrets out of CLI arguments, shell history and the separate mandate records. Anyone with write access to the local database can alter its contents.

## Local adapter check

On Linux, run `uv run --locked --offline python scripts/check_adapter.py` after setup. This starts a private decision process for a fresh simulation session, copies one allowed sample into a temporary directory and changes the copy. The check verifies that an excluded sibling was absent, the original kept its bytes and the read result survived daemon shutdown. Both temporary trees are removed. The same check runs against the installed wheel in `bash scripts/check-wheel.sh`.

The packaged `airsign.daemon` module accepts an ordered plan from a trusted local broker. The broker sends a digest for each expected request over an inherited socket. The daemon commits the policy proposal before replying. The broker must hold `delivery_guard` during delivery and verify any review signature independently. A journal supplied by the broker records observations before acknowledgment. The guard holds the registry write lock, so journal callbacks during delivery must use separate storage. Only a successful read with an unchanged file check can advance to another step.

A failed exchange stops the adapter. A missing acknowledgment can mean that a write committed before the connection broke. Inspect history instead of retrying. The daemon has no listening port, provider credentials or agent launcher. The scripted broker and its separate evidence store remain experimental.

### Disposable scratch files

On Linux the trusted controller can call `airsign.scratch.project_files` with a fresh session, an external registry database, the canonical workspace root and a tuple of 1–32 distinct, exact relative paths. Use `project_file` for a single name. Each file requires its own read grant and consumes one action, even when listed for edit review.

```python
from airsign.scratch import project_files

with project_files(session, database, root, ("src/app.py", "tests/test_app.py")) as batch:
    # Only these copies are available in batch.directory.
    batch.verify_current()  # Raises if the session or original metadata is stale.
```

The daemon records a decision before the controller opens each source. Denials produce a skipped read and unsafe or unstable inputs produce a failed read. Earlier successful reads remain in the history. No partial directory is returned. A lost acknowledgment may leave incomplete evidence, so discard the session after interruption.

The controller walks each component without following links and accepts only regular files up to 1 MiB with one hard link. It checks the copied bytes and keeps each original digest and file version in memory. Before yielding, it checks every result, the session and original metadata again. Later calls to `verify_current()` compare device, inode, size, change time and link count without rereading file contents. This is a point-in-time check. It cannot guarantee an atomic snapshot or authorize a write.

The private directory sits beside the registry and is removed on context exit. Changes to copies are never written back. See [the wheel check](scripts/check_adapter.py) for a complete example.

Use a trusted state directory and a stable local filesystem with procfs. The controller does not isolate arbitrary processes, prevent concurrent edits after the check, police mount points or clean up after a forced process kill. No Git metadata is copied and no agent is launched.

## Review a replacement in a disposable session

On Linux, start a **fresh** session using the sample mandate and a disposable workspace containing `src/normalize.py`. Run one of the commands below from that workspace. Supply the complete replacement on standard input. Use the session ID and revision from `session start`.

```bash
# Preview only
printf 'return_value = 42\n' | airsign session review SESSION_ID src/normalize.py --expected-revision 1

# For a separate fresh session, review and record a decision
printf 'return_value = 42\n' | airsign session review NEW_SESSION_ID src/normalize.py --expected-revision 1 --decide
airsign session replay NEW_SESSION_ID

# In another fresh session, approve a one-time edit of the temporary copy
printf 'return_value = 42\n' | airsign session review COPY_SESSION_ID src/normalize.py --expected-revision 1 --apply-scratch
airsign session replay COPY_SESSION_ID
```

Each review uses a read and an edit proposal. The mandate must grant both exact paths and have two actions available. Use UTF-8 text up to 64 KiB and 2,000 lines per side, without NUL bytes. The diff quotes each line as JSON so missing newlines and control characters are visible. It can expose file contents to your terminal or output logs. Use synthetic files only.

With either `--decide` or `--apply-scratch`, read the diff on the controlling terminal. Type the displayed `approve` phrase exactly to approve, or `reject` to decline. Any other answer counts as rejection and returns a nonzero exit status. Input piped into the command cannot supply this answer. The fingerprint binds the session decision, path, mode and both content digests. A stale source, expired session, changed revision or intervening action invalidates the decision. An interruption may leave an incomplete proposal. Start a new session to try again.

Use `--decide` to simulate the choice without editing anything. Use `--apply-scratch` to edit only the disposable copy after approval. These options are mutually exclusive. AirSign checks the scratch file identity and baseline, writes through a checked descriptor, reads back the exact bytes and checks the original metadata again. The copy is discarded on normal exit. No command writes to the workspace or launches an agent.

Replay shows the choice and fingerprint under `review`. The workspace edit result stays `skipped`. For an approved disposable edit, inspect `review.scratch` separately.

- `verified` means the copied bytes matched the reviewed replacement and the original metadata still matched at verification time.
- `unverified` means a write or verification failed. A partial edit may have occurred in scratch. The command exits with an error.
- A missing or null field gives no evidence of a scratch edit. An interrupted run can leave a pending proposal.

A receipt cannot authorize a future write. Use a fresh session after an interruption and inspect the trusted state directory for leftover copies after a forced kill.

## Check the isolated test runner

Run `airsign test-fixture` on the [reference Linux host](docs/Phase-0.md). The command accepts no project path, command line or test file. It runs two built-in whitespace checks. Each gets a separate Bubblewrap environment with a read-only Python runtime and packaged worker. The worker and its single forked child check for a read-only root, absent host procfs and denied socket creation. The worker waits for that child and reports its exit status.

Expected JSON Lines output follows.

```jsonl
{"case":"baseline","status":"failed","child_exit":1}
{"case":"fixed","status":"passed","child_exit":0}
```

The baseline deliberately preserves the extra spaces. The corrected case collapses them. The CLI exits successfully only for this exact sequence. A negative child status identifies a signal. A missing sandbox, filter error or invalid report produces `unavailable`. Each launch has a 15-second timeout. A timeout or missing report leaves the child outcome unknown. There is no fallback to running the test on the host.

This diagnostic exercises a fixed synthetic example. It does not run reviewed patches, authorize general shell commands, track arbitrary descendants or enable protected mode. It needs the Debian 13 x86-64 runtime paths, Bubblewrap, libseccomp and working user namespaces.

## Experiments

See [tool and network coverage](docs/Coverage.md) for what each check can prevent, what it observes and where evidence ends.

The [Linux experiments](docs/Phase-0.md) use synthetic repositories and scripted tool requests to explore how a developer can review a coding agent’s proposed changes before they reach the original files. The experiments require separate setup. Use disposable data only.

The installed package lives in `runtime/airsign/`. The experimental harness lives in `phase0/` and is excluded from the wheel.

## Development and community

Run the [contributor checks](CONTRIBUTING.md) and build the [documentation](docs/index.md) with `uv run --locked --only-group docs python scripts/build_docs.py`. Serve the generated site locally with `python -m http.server --bind 127.0.0.1 --directory dist/site`.

CI checks runtime coverage and documentation. Dependabot, pip-audit and CodeQL cover dependencies and code. Supplemental OSV and OpenSSF Scorecard workflows report dependency findings and repository practices. See [service setup](docs/External-Services-Setup.md) for activation and optional coverage sharing.

Use [Discussions](https://github.com/abhinavtie2008/airsign-workbench/discussions) for questions and ideas. Post your claim comment in [Issues](https://github.com/abhinavtie2008/airsign-workbench/issues) before branching.

## Contributing and license

Start with the [contributor guide](CONTRIBUTING.md) and the [roadmap](docs/Roadmap.md). Report vulnerabilities as described in the [security policy](SECURITY.md). Changes are listed in the [changelog](CHANGELOG.md).

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE).
