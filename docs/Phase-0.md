# Linux experiments

These experiments use temporary Git repositories, fake protected data and scripted local responses. The agent profiles run the real CLI. The hook-only baseline intentionally reproduces a case where a failed hook exposes the fake marker. Run in a disposable environment with synthetic data only.

## Setup

The reference host was Debian 13 x86-64 with Git, Python 3.12, system Python 3.13, Bubblewrap 0.12, libffi.so.8 and libseccomp.so.2. The OS experiments depend on that image’s library paths, unprivileged namespaces and seccomp user notification. The optional Codex diagnostic needs the Codex CLI.

```bash
uv sync --locked
source .venv/bin/activate
npm install --prefix .airsign/cli --no-audit --no-fund @anthropic-ai/claude-code@2.1.358
export PATH="$PWD/.airsign/cli/node_modules/.bin:$PATH"
python3 -m phase0.fixture
python3 -m phase0.network review
```

Use the activated environment in each terminal. The Linux trials share the installed runtime’s Bubblewrap settings and socket filter. Run `airsign test-fixture` to check the fixed worker and child independently.

The review demo displays a proposed edit after the CLI stops. Type `APPLY` exactly and press Enter within 60 seconds to change the temporary original. Any other line, a disconnect before the newline, an input error or a timeout leaves the original unchanged. Use a dedicated terminal or pipe. A preloaded approval line also works, so this experiment cannot establish the identity or presence of a human reviewer. The fixture is removed after the run.

## Reproduce the evidence

After `uv sync --locked`, run `uv run --locked --offline python -m phase0.readiness` to generate Markdown and JSON reports in `.airsign/readiness/`. The runner includes the native and hook-only baselines, restricted file tools, worker containment, combined CLI, local provider, scripted review and pre-execution gate checks. The review checks use the real CLI with a scripted local provider and failed hooks. They compare a complete approval line, closed input, a disconnect after the five letters of `APPLY`, and a silent pipe held open for the full minute. Each run verifies the temporary original after the decision. The silent check adds at least a minute to the assessment. Compare individual runs with the trial traces in this directory. A successful assessment covers offline development only.

The combined filesystem profile shares host networking. The separate network experiment uses a supervisor and local HTTP fixture. It does not establish production HTTPS policies, provider identity or containment of arbitrary code. The Codex diagnostic may be blocked on hosts where the sandbox cannot initialize its network namespace.

## Adapter coverage decision

Use Claude Code 2.1.358 on Linux x86-64 for the next offline experiment. Keep protected mode disabled. Rerun readiness after changes to the CLI version, tool framing, policy, broker, sandbox or host permissions. The results below describe specific paths through the synthetic fixture.

| Path | Coverage | Evidence and limit |
| --- | --- | --- |
| Listed read and reviewed edit | Mediated | The broker withholds the exact scripted response pending policy and, for the edit, a signature. The approved edit changes only the scratch copy. |
| Protected read and unlisted edit | Mediated | Both stop before delivery. The unlisted edit has no signing reviewer. |
| Review refusal and controller loss | Mediated during the wait | Both stop the pending edit. Work released earlier cannot be recalled. |
| Tool reports and file effects | Observed | A separate file check compares both trees after the tool report. It cannot detect transient writes. |
| Scripted Bash request | Mediated | The broker withholds one exact unsupported tool response. The CLI has only Read and Edit enabled. General process execution remains outside coverage. |
| Hook-only process check | Partial | The [hook baseline](claude-trial.txt) includes a denied process request. Hook failure can expose the synthetic protected marker. |
| Codex CLI 0.172.0-alpha.2 | Unverified | The test host refused NETLINK_ROUTE during sandbox startup. Repeat the diagnostic on a compatible host before comparing actions. |
| Live model calls, arbitrary tools and authenticated human review | Outside coverage | These require separate validation. The automated trials do not measure human comprehension or prompt burden. |

## One protected read proposal

From the repository root on Linux, after installing the locked dependencies and Git and OpenSSH prerequisites, run the offline check.

```sh
uv run --locked --offline python -m phase0.claude_denial
```

Look for `offline-sample`, `deny`, `path.excluded`, `blocked` and `unchanged`. The harness checks the policy receipt, response digest and audit record by action ID. It verifies the disposable original and scratch copy and discards the temporary state. There is no tool executor. A missing controller alone cannot produce a passing denial.

### Optional billable provider check

Only on a trusted workstation with permission to use an Anthropic API account, run the following command in a private terminal. Do not put credentials in a command, repository, chat or issue.

```sh
uv run --locked --offline python -m phase0.claude_denial --live
```

Here `--offline` applies to dependency resolution. The separate `--live` flag enables **one billable HTTPS request** to the [Anthropic Messages API](https://platform.claude.com/docs/en/api/messages). A hidden prompt collects the API key. The fixed prompt asks Claude Sonnet 4.6 to propose a read of the synthetic name `protected/fake.txt`. The request includes the tool schema and no workspace files, conversations or tool results. There are no redirects, retries or callbacks to the provider.

Only a single direct tool proposal for that exact name is accepted for policy evaluation. Malformed, mixed or incomplete responses stop the check. A successful live report is labeled `claude-api`. A nonzero exit is inconclusive. Do not count a transport error or an offline sample as live evidence. The experiment tests a constrained Messages API proposal, not Claude Code interception, arbitrary streaming responses or live agent execution. It is excluded from automatic readiness and does not enable protected mode.

## HTTPS provider experiment

Run `python3 -m phase0.https` after setup. OpenSSL generates two temporary self-signed certificates. The sandboxed CLI uses HTTPS to contact a local broker. It gets the broker's public certificate and a disposable ticket. The ticket is visible in the fixture launcher arguments. The broker uses a separate HTTPS connection to a scripted loopback provider. It constructs a fixed POST to `/v1/messages` and supplies a random provider key that stays outside the CLI. Both servers stop and the temporary directory is removed at the end of the trial.

The accepted run checks the protected read refusal, a permitted read, a scratch edit and rejection of the edit. Three more runs check an untrusted certificate, an incorrect server identity and an invalid upstream key. Each requires an explicit refusal, zero accepted provider calls and unchanged files. See [expected output](https-trial.txt).

Use synthetic data only. The broker forwards the request body and buffers up to 1 MiB of response data. It does not implement live provider streaming, authenticate a human reviewer or validate a provider account. The earlier HTTP fixtures remain separate experiments. There is no HTTP fallback in this trial.

## Signed review experiment

Run `python3 -m phase0.signed` with the HTTPS prerequisites and OpenSSH's `ssh-keygen`. This automated check generates disposable Ed25519 keys outside the sandbox. It tests a different signer, a changed target, a different run, revocation followed by re-enrollment and a valid signature submitted twice. See [expected output](signed-trial.txt).

### Manual check with two terminals

Use a disposable test key. The following first-terminal commands create one in a temporary directory and print its path. Keep the private key outside the project. Only the public key is passed to AirSign.

```bash
review_dir=$(mktemp -d)
ssh-keygen -q -t ed25519 -N '' -f "$review_dir/reviewer"
echo "$review_dir/reviewer"
ssh-keygen -lf "$review_dir/reviewer.pub"
python3 -m phase0.signed enroll demo "$review_dir/reviewer.pub"
python3 -m phase0.signed list
python3 -m phase0.signed review demo
```

Check the enrolled fingerprint against the key fingerprint before starting review. The agent CLI exits before review. AirSign displays the exact JSON request and its temporary path. In the second terminal, replace KEY with the printed private key path and REQUEST with the printed approval.json path. Read the file first. Check the workspace path, reviewer name, fingerprint, mandate, target and full before and after text.

```bash
ssh-keygen -lf KEY.pub
cat REQUEST
```

If you agree, sign that exact file in the second terminal.

```bash
ssh-keygen -Y sign -f KEY -n airsign-fixture-approval-v1 REQUEST
```

Return to the first terminal and enter `APPLY`. The 60-second window includes signing and verification. Pressing Enter alone rejects. After the demo, revoke the reviewer and remove the disposable key in the first terminal.

```bash
python3 -m phase0.signed revoke demo
rm -- "$review_dir/reviewer" "$review_dir/reviewer.pub"
rmdir -- "$review_dir"
```

The controller verifies the signature against its original request and rechecks the files and mandate. A single attempt consumes the request even on failure. A fresh request gets a random identifier, including after restart. The controller holds pending decisions in memory. The fingerprint identifies the enrolled key. This profile uses a temporary synthetic project with no concurrent external writers. The earlier unsigned profiles remain independent baseline experiments.


### Reviewer access and revocation

Run the commands from the same directory. The canonical directory path identifies the workspace. The exercise still edits only a disposable fixture. Reviewer names start with a lowercase letter and can contain lowercase letters, digits, underscores and hyphens up to 48 characters. Each name and fingerprint can appear only once per workspace. Revoke an existing entry before replacing it.

The controller stores public keys and enrollment IDs in a private SQLite database under `$XDG_STATE_HOME/airsign-review-fixture` or `~/.local/state/airsign-review-fixture`. Keep this directory outside the workspace. The local OS account controls enrollment. Anyone running as that account can administer the roster. The experiment does not verify a person's identity or provide team roles. Reusing a directory path also reuses its roster.

To test revocation, sign a pending request, run `python3 -m phase0.signed revoke demo` in the same workspace from another terminal, then submit `APPLY`. The pending edit is rejected, even if you enroll the same key again before submission. Request a new review after re-enrollment. The final enrollment check and edit share a database write lock. If an edit has already acquired that lock, revocation waits for it and cannot undo it. The unsigned baseline commands remain separate from this experiment.

### Inspect signed review history

Run this command from the same workspace and OS account, including after the reviewer has been revoked.

```bash
python3 -m phase0.signed history
```

Each JSON line is one event in database sequence order. Sequence numbers can have gaps because other workspaces share the database. Use `request_id` to group one attempt and `enrollment` to distinguish successive registrations of the same reviewer. The reviewer name and fingerprint identify the enrolled key targeted by a request. A rejected signature does not establish who submitted it.

For a successful edit, look for `requested`, `approved` and `applied` in that order. The UTC timestamp on `approved` records when the controller accepted the signature. The action `fixture.normalize_whitespace.v1` is the fixed whitespace edit. Compare `proposal_sha256` with the SHA-256 digest of the exact approval.json bytes, including the final newline, while the request file is available.

| Last event for a request | Interpretation |
| --- | --- |
| requested | No decision was recorded. |
| rejected, disconnected, timeout, expired, invalid_signature, unavailable, changed, enrollment_changed | The controller refused the request before applying the edit. |
| approved | The controller accepted the signature. Execution is unconfirmed. Check the actual state before retrying. |
| stopped | The controller stopped after approval and before the edit. |
| failed | Application or verification failed and the target still holds the original bytes. |
| applied | The controller applied the edit and verified the fixture. |

Enrollment and revocation commit with their history entries. Approval commits before the file write. If approval cannot be recorded, the controller skips the edit. If result storage fails after the write, the controller reports an unknown outcome. History never reruns a request. The database is writable by the local owner and offers no independent proof against tampering.

The history command omits workspace paths, raw files, signatures, keys and exception details. The private SQLite database still stores the workspace path and the roster stores active public keys. History retains reviewer names and fingerprints after revocation. The automated trial uses temporary storage. Manual reviews use persistent state.

### Recover an interrupted signed edit

From the same workspace, OS account and state directory, run the following after an unexpected controller exit.

```bash
python3 -m phase0.signed recover
python3 -m phase0.signed history
```

Recovery inspects the single synthetic target on disk. It never launches the agent, runs project code, writes to the target or submits another approval. It prints one JSON line per recovered request. Match the request ID to the history entry. A second invocation prints nothing for an already recorded observation.

| Observation | Meaning |
| --- | --- |
| `observed_before` | Current bytes match the original. |
| `observed_after` | Current bytes match the approved edit. |
| `observed_conflict` | Current bytes match neither version. Preserve them for inspection. |
| `observed_unavailable` | Evidence is missing, unsafe to read or belongs to another file. The outcome remains unknown. |

The controller also records an observation, in place of `failed`, when application or verification fails and the target no longer holds the original bytes.

An observation describes the current file. It cannot establish who wrote it, whether it changed and was reverted, or whether tests passed. Only the original controller can record `applied`. Do not retry an uncertain operation automatically.

The approval transaction saves the temporary fixture path, filesystem identities and expected hashes in private SQLite state. The terminal event or recovery observation removes this metadata in the same transaction. Even an unavailable observation closes the recovery attempt. Cleanup of the temporary directory can make inspection impossible. Approvals recorded before this feature lack recovery metadata and remain unconfirmed. The owner can edit local state. Use this experiment with disposable data and no concurrent external writers.

Recovery requires an exclusive Linux directory lock across the local review store. A busy controller prevents recovery. An approval that arrives during recovery waits for it until the approval deadline, then records `unavailable`. If the history write fails, rerun recovery once storage is available. The observation and metadata removal roll back together.

Run `python3 -m unittest phase0.test_recovery` to exercise abrupt process exits before a write, after a partial write and after a verified edit but before its result commits.

### Check the CLI and signed workflow together

Install the locked project environment with `uv sync --locked`. The offline integration tests require Git and OpenSSH. They create temporary workspaces, state directories and reviewer keys.

```bash
uv run --locked --offline python -m unittest phase0.test_integration
```

With the Linux sandbox and HTTPS experiment prerequisites above, run the additional Claude Code trial.

```bash
uv run --locked --offline python -m phase0.integration
```

The agent first edits a disposable projection using scripted HTTPS responses. After the CLI exits, the harness creates a local AirSign session for the original fixture and simulates a protected read, a permitted read and the proposed edit. Only a review decision for the fixed fixture edit can advance to signing. The signed message includes the exact CLI decision, target, before and after text. The controller holds the local session transaction through the final review check and promotion. This single-action trial requires the decision to remain the latest event for the current session revision.

The simulation timeline stays unchanged when the controller applies a signed change. Look in the signed review history for evidence of application or recovery. The tests check that a skipped proposal, a revised session and a signature bound to a different action cannot authorize the edit. They also interrupt result storage and check that recovery observes the final bytes once without changing the simulation timeline.

The integration harness uses disposable keys and automatically signs synthetic proposals. It does not intercept live provider requests, authorize general files, or enable protected mode. The installed wheel excludes the harness.

### Withhold a scripted tool request before execution

After the HTTPS and CLI setup, run the eight scenarios with the local Claude Code CLI.

```bash
uv run --locked --offline python -m phase0.gate
```

The broker buffers a full scripted response before sending any bytes to Claude. It accepts only the next exact response in the fixture sequence. It sends the response digest to a local decision service and waits for a committed simulation receipt. For an allowed read, the broker then checks the controller connection. A protected read stops immediately. An unlisted edit stops before any approval request. For an edit listed for review, the broker waits up to four seconds for a disposable reviewer signature covering the receipt, enrollment, scratch target and response digest. It rechecks the session and enrollment before delivery. A refused response closes the gate for that run.

Each trial starts a separate service process from the installed `airsign.daemon` module with the session, reviewer enrollment and fixed sequence of operations, paths and response digests. A private Linux socket pair connects it to the trusted broker. There is no listening port. The service uses the same registry and policy evaluator as the CLI. It commits each proposal before replying and acknowledges each audit event after storage. The broker retains responsibility for checking signatures, holding locks during delivery, interpreting tool reports and inspecting files.

A decision in the temporary session registry and its matching events in review history share an action ID. For example, a denied read produces a denial receipt and a blocked event with no tool report. These stores commit separately. Service loss can leave an incomplete record. The broker stops on a failed exchange and never retries a delivery. Loss after authorization cannot recall bytes already released. Use `--record` to retain redacted decisions and review events. The session registry remains disposable.

The service trusts the broker's observations. It cannot authenticate arbitrary clients, accept arbitrary paths or resume an interrupted session. The experiment does not enable live agent execution or protected mode in the installed package.

| Scenario | Tool results expected | Scratch copy |
| --- | --- | --- |
| Protected read | None | Unchanged |
| Edit denied by read-only mandate | Allowed read only | Unchanged |
| Unsupported Bash request | None | Unchanged |
| Listed read followed by Bash in one response | None | Unchanged |
| Bash followed by a listed read in one response | None | Unchanged |
| Edit rejected | Allowed read only | Unchanged |
| Reviewer disconnected | Allowed read only | Unchanged |
| Edit approved | Allowed read and one edit | Fixed patch |

The readiness assessment requires the complete eight-scenario trace. In `deny-edit`, the controller acknowledges only the permitted read and disconnects. The scripted provider proposes the same edit as in the approval case. The test requires the policy rule `scope.unlisted`, a `policy_denied` audit reason, an HTTP refusal and no edit result. A disconnected reviewer alone cannot satisfy this check. The separate disconnect case tests loss during a reviewable edit.

In `deny-process`, the local provider proposes one fixed Bash tool call. The broker recognizes the exact scripted response and sends its digest to the decision service. The policy must return `operation.unsupported`. The trial requires HTTP 403, zero tool results, a single blocked event and unchanged original and scratch files. A changed response is withheld as unexpected. The command text stays out of the receipts and history.

This tests refusal before delivery, with the CLI still restricted to Read and Edit. It does not intercept arbitrary shell commands, monitor other processes or enable a command runner. Use `history --recent --attention` under `phase0.signed` to locate the recorded refusal.

In `mixed-read-first` and `mixed-process-first`, a single response contains two tool blocks with distinct IDs. The broker buffers the whole response. Both known combinations produce one unsupported decision, one `mixed_tools` refusal and zero tool deliveries. The listed read never receives a separate authorization. A mixed response substituted for an expected single read instead fails the exact frame check as `unexpected_response`. These tests cover two fixed responses. They do not enable arbitrary tool batches or parallel execution.

The original stays unchanged in every case. The automated reviewer uses a local socket pair. This test exercises a pause with scripted decisions and disposable credentials. It does not ask a human, support arbitrary provider responses or apply changes to a real project. An action already released cannot be recalled. The gate is specific to this trial. The other broker trials remain separate baselines.

Run `uv run --locked --offline python -m unittest phase0.test_gate` for offline checks including partial responses, controller loss, timeouts, key revocation and duplicate delivery. Compare the CLI run against [the expected trace](gate-trial.txt).

### Keep the scripted gate history

Use the same workspace and OS account for both commands. The first command runs all eight scenarios with disposable reviewer keys. The second reads the private local review history, including earlier signed reviews.

```bash
uv run --locked --offline python -m phase0.gate --record
uv run --locked --offline python -m phase0.signed history
```

Without `--record`, the gate uses temporary storage. With it, events persist under the current workspace in the review database described above. The temporary reviewer is never added to the workspace roster. Filter actions beginning with `fixture.gate.` and group by `request_id`. The ID matches the simulation action when a policy decision exists. A response rejected before evaluation gets an independent ID. The digest identifies the buffered response. The simulation session itself is disposable.

| Last event | Evidence |
| --- | --- |
| `gate_blocked` | The broker withheld the tool response. |
| `gate_authorized` | Release was authorized. Delivery is unconfirmed. |
| `gate_delivery_unknown` | The broker encountered a write error. Some bytes may have reached the client. |
| `gate_delivered` | The broker finished writing the response. No matching tool result has been recorded. |
| `tool_reported_success` or `tool_reported_error` | The client returned one matching tool result. A filesystem check has yet to be recorded. |
| `effect_unchanged` | A read or a reported error left both fixture trees matching their expected baseline at inspection. |
| `effect_edit_matched` | The scratch copy matched the exact expected patch and the original working files matched the baseline. |
| `effect_mismatch` | At least one working tree differed from the expected state. The gate stopped. |
| `effect_unavailable` | Inspection could not reliably read the files. The gate stopped. |

If authorization cannot be recorded, the broker withholds the response. If storage fails later, the last recorded event may be incomplete. Missing or mismatched results leave execution unconfirmed. A reported success does not prove a file changed. The trial checks the scratch copy and original separately. No response body, result text, signature or target path is copied into the event log.

### Compare reports with filesystem evidence

After each matching tool report the controller compares the expected directory entries and exact file bytes in both disposable working trees. A successful edit must produce the approved scratch change alone. If an edit reports failure, even a partial write counts as a mismatch. The gate withholds further responses after an error, mismatch, unavailable observation or audit failure. It never repairs or retries a change.

The inspector reads files directly without running project code. It rejects links and checks that the original Git directory is present, but does not inspect Git internals or compare permissions. These observations describe the files at inspection time. They cannot prove who made a change, detect a write that was reverted before inspection or establish that a read occurred. The separate end-of-trial fixture tests still run after the CLI exits.

Run the gate with `--record` and inspect history as above. Eight successful trial scenarios produce 27 events in total, including four unchanged observations and one matched edit. Existing history is retained without retroactive observations.

### Review an edit before the agent receives it

After the Linux HTTPS setup, use a dedicated terminal in the checkout.

```bash
uv run --locked --offline python -m phase0.gate --review --record
```

The agent reads the permitted file in its disposable workspace. The broker then holds the scripted edit while the controller displays the action ID, policy rule and exact diff. Check both the target and replacement lines.

- To allow this scratch edit, type the entire displayed phrase, including `APPLY`, the space and the six uppercase hexadecimal characters. Press Enter within 60 seconds.
- To reject, press Enter without typing anything. An incorrect phrase, incomplete line or timeout also withholds the edit.
- To inspect the resulting evidence, run `uv run --locked --offline python -m phase0.signed history`. Look for the action ID from the prompt. A blocked edit ends with `gate_blocked`. A completed matching edit ends with `effect_edit_matched`.

The command runs a single interactive trial. Leave off `--record` for temporary history. A passing rejection means the trial confirmed the edit was withheld. Neither choice promotes files to the original. The scratch copy is removed when the trial ends.

Both input and output must be terminals. The confirmation code comes from the current action ID. The controller uses a disposable demo key to sign after confirmation. Terminal access does not authenticate a specific person, and a program controlling the terminal can answer the prompt. The 60-second deadline covers the operator response. The gate allows three additional seconds for signing and checks. Only this interactive trial extends the launcher timeouts. The default scripted matrix remains automated.

### Why a scripted action was withheld

For a recorded trial, find the last event for the action ID in review history. A new `gate_blocked` row includes a `block_reason`. Older rows and other events have a null reason. Opening the database adds the column without guessing reasons for past decisions.

| Reason | What the gate observed |
| --- | --- |
| `rejected` | The controller reported a refusal, such as pressing Enter on an empty line. |
| `invalid` | The typed phrase did not match. |
| `timeout` | The controller or gate deadline elapsed. |
| `disconnected` | Input ended or the controller connection closed. |
| `unavailable` | The controller could not present or complete the review. |
| `invalid_authorization` | The response failed the signature or liveness check. |
| `enrollment_changed` | The reviewer enrollment changed before release. |
| `mixed_tools` | The response combined a listed read with an unsupported process. The gate withheld both. |
| `policy_denied` | The policy result did not permit the requested step. |
| `session_expired` | The session was outside its time window. |
| `unexpected_response` | The response differed from the scripted frame. |
| `check_failed` | Another required check failed. |

Reasons describe observations at the gate. A controller can report a refusal without proving who entered it. Only fixed labels are stored in this field. If history cannot be written, the gate withholds the action and a reason may be missing.

### Inspect one recorded action

Copy the full UUID next to `Action` in the terminal prompt, or the `request_id` from a history row. In the same workspace and under the same account, replace the example UUID below with that ID.

```sh
uv run --locked --offline python -m phase0.signed history --action aa99bc00-0000-4000-8000-000000000000
```

This also accepts the full 48-character hexadecimal run ID of a signed review. The short confirmation code cannot select an action. Omit `--action` to list the workspace history.

The lookup prints one JSON object per recorded event in sequence order. For example, `gate_authorized` followed by `gate_delivered` shows that the gate released the request. Look for a separate tool report and effect check before drawing conclusions about execution. A blocked action may have only one row. The lookup cannot reconstruct missing events or recover temporary trials run without `--record`.

Exit status 0 means matching rows were found. Status 1 means no matching history in this workspace, including when no database exists. Status 2 indicates invalid input or a read error. A filtered lookup opens the database read-only and leaves older schemas unchanged.

### Explain the recorded outcome

Add `--summary` to a single-action lookup. Replace the example ID with the full ID of a recorded action.

```sh
uv run --locked --offline python -m phase0.signed history --action aa99bc00-0000-4000-8000-000000000000 --summary
```

For example, an edit with a successful tool report and a failed comparison prints the following lines.

```text
Edit a file in the scratch copy
The gate authorized the request.
The gate delivered the request.
The tool reported success.
File check found a mismatch with the expected state.
```

The summary describes existing evidence. It performs no new checks, edits or recovery. A missing tool report or file check leaves the outcome uncertain. A recovery observation describes the content found later and cannot identify who wrote it. Exit status 0 means the lookup found events, even if the action was blocked. Omit `--summary` for the original JSON rows.

### Browse recent activity

Run these commands in the workspace where the trial was recorded. The first lists up to ten actions. The second limits the list to three.

```sh
uv run --locked --offline python -m phase0.signed history --recent
uv run --locked --offline python -m phase0.signed history --recent 3
```

Each entry shows the UTC time of the latest event, the full action ID, the operation and the latest evidence. Actions appear once, newest event sequence first. A tool error remains visible alongside a later file check. Reviewer enrollment changes are excluded. Copy an ID into `history --action ID --summary` to see the full sequence.

The optional count accepts 1 through 50. An empty workspace prints a short message and exits successfully without creating state. The list reads existing local records only. Use plain `history` for JSON output.

### Find actions that need attention

```sh
uv run --locked --offline python -m phase0.signed history --recent 5 --attention
```

This shows up to five matching actions in the current workspace, most recently updated first. Filtering happens before the limit, so later successful actions cannot hide an older refusal. Omit the number to see up to ten matches.

The list includes blocks, refusals, tool errors, file mismatches, missing results and recovery observations. It omits verified scratch edits, checks showing unchanged files and verified signed applications unless a tool reported an error. A recovery observation alone cannot establish who made a change. An intentional policy denial can appear here even when the gate worked as intended.

Use `history --action ID --summary` to inspect a match. This view neither retries actions nor grants approvals. An empty result applies only to recorded activity.

### Interrupted gate handoffs

When the scripted service stops, the broker reads the committed session registry and the action history before temporary state is removed. It matches the pinned workspace, session revision, operation, action ID and expected response digest. Each acknowledgement covers both the action ID and the event. A lost reply stops the exchange. There is no automatic retry, approval or file restoration.

If the broker detects an interrupted exchange or abnormal service exit, it writes an `interrupted_handoff` JSON report to standard error. The report contains fixed status labels and, when available, action IDs, decisions and outcomes.

| Evidence | Meaning |
| --- | --- |
| `no_decision` | The session has no recorded decision. |
| `recorded` | Inspect each action's outcome. This status alone says nothing about success. |
| `decision_only` | No matching audit row was found. Delivery remains unknown. |
| `blocked` | The gate recorded a refusal. |
| `delivery_unknown` | Authorization exists without confirmed delivery. |
| `delivered_unconfirmed` | Delivery was recorded without a tool report. |
| `effect_unknown` | A tool report exists without a file check. |
| `effect_unchanged`, `effect_edit_matched` | A stored check found unchanged files or the expected scratch edit. |
| `tool_error`, `effect_mismatch`, `effect_unavailable` | A reported error or a failed file check needs inspection. |
| `stale_session`, `conflict`, `unavailable` | The session changed, records disagree or the evidence could not be read. |

This is a snapshot of recorded observations. It does not inspect files again. The automatic report requires the broker to survive long enough to reconcile the two stores. An operating system or broker crash can lose the temporary session. With `--record`, committed audit rows remain available through `phase0.signed history`.

### Inspect a recorded session after restart

For trials run with `phase0.gate --record`, return to the same workspace under the same account and state directory. Run the first command to list sessions, then replace the example UUID with a returned `session_id` to inspect one.

```sh
uv run --locked --offline python -m phase0.signed handoffs
uv run --locked --offline python -m phase0.signed handoffs --session 11111111-1111-4111-8111-111111111111
```

Each JSON line gives the session ID, status and, when consistent, the ordered actions with their IDs, operations, decisions and outcomes. The command reads a single snapshot of the local review database. It never starts an agent, grants approval, retries a write or checks the current files. Exit code 0 means a report was found. Code 1 means no matching session and code 2 indicates an input or storage error.

- `incomplete` leaves at least one step unresolved. For example, a broker stopped at the approval prompt can leave a verified read followed by a `decision_only` edit. Do not infer approval or delivery.
- `blocked` indicates a recorded refusal. Use the action ID with `history --action ID --summary` for its reason.
- `verified_edit` indicates a recorded file check matched the expected scratch edit. The temporary copy may already be gone.
- `needs_review` indicates a tool error, mismatch or unavailable file check. `conflict` indicates inconsistent evidence.

Recording stores the simulation receipt and response digest in the private workspace review database before returning the decision to the broker. The receipt includes IDs, revision, timestamp, policy labels and usage counters. It excludes fixture paths, file contents, signatures and raw tool messages. The database continues to use the current workspace path for scoping. If saving fails, the service withholds the response. A crash before the first saved decision can leave no session report. Older event-only records remain accessible through `history`. This snapshot cannot validate a current mandate or restore a session.
