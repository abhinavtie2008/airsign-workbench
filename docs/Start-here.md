# Your first AirSign contribution

Start in [GitHub Issues](https://github.com/abhinavtie2008/airsign-workbench/issues). Every change needs an issue before work begins. One issue can cover a coherent set of related changes. For sensitive reports use [SECURITY.md](../SECURITY.md).

## Claim one task

1. Check the [ready queue](https://github.com/abhinavtie2008/airsign-workbench/issues?q=is%3Aissue%20is%3Aopen%20label%3Astatus%3Aready) and [starter issues](https://github.com/abhinavtie2008/airsign-workbench/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22good%20first%20issue%22). Read comments, linked work and the assignee. Ready describes scope. Someone may already be working on it.
2. Before branching or working, post a [claim comment](../CONTRIBUTING.md#claim-every-task) naming the outcome and files. Request assignment there and wait for it. Maintainers must also comment before self-assigning. If claimed, agree a handoff on the issue first and confirm one primary assignee. For `status:needs-design`, only propose a design. For `status:blocked`, wait for the dependency.
3. If nothing fits, use the [issue forms](https://github.com/abhinavtie2008/airsign-workbench/issues/new/choose). Include a verifiable outcome, exclusions, dependencies and required environment. Ask for design agreement before altering shared contracts, authorization or evidence formats.

## Set up Linux

Install Git, OpenSSH with ssh-keygen, OpenSSL, Python 3.12 and uv 0.13.15. The first sync may need network access. Routine local checks need no provider account or agent CLI.

For a collaborator with write access, clone the repository below. For a fork, clone your fork instead and add the original URL as the upstream remote.

```bash
git clone https://github.com/abhinavtie2008/airsign-workbench.git
cd airsign-workbench
bash scripts/bootstrap.sh
uv run --locked --offline airsign doctor --json
```

Expect Git to be detected and protected mode to be disabled. To follow one action through the CLI, run the [sample session](../README.md#record-a-session) and the [policy preview](../README.md#preview-a-policy-decision). Use synthetic data. The preview evaluates a hypothetical action without spending the session budget.

Branch from current main. Replace the example number and description with your issue.

```bash
git fetch origin
git switch -c feat/65-session-list origin/main
```

For a fork, use these commands after cloning instead of the two above. Add the upstream remote only once.

```bash
git remote add upstream https://github.com/abhinavtie2008/airsign-workbench.git
git fetch upstream
git switch -c feat/65-session-list upstream/main
```

## Find the code

| Step | Start in runtime/airsign | What to preserve |
| --- | --- | --- |
| Open a session | [workspace_cli.py](../runtime/airsign/workspace_cli.py), [registry.py](../runtime/airsign/registry.py), [contracts.py](../runtime/airsign/contracts.py) | Workspace owner, agent, session and mandate revision must match. |
| Evaluate a request | [policy.py](../runtime/airsign/policy.py) | The rule, risk and decision follow the scope and usage limits. |
| Record and deliver | [receipts.py](../runtime/airsign/receipts.py), [daemon.py](../runtime/airsign/daemon.py) | Commit the proposal before delivery. An absent result means the outcome is unknown. |
| Review a copy | [scratch.py](../runtime/airsign/scratch.py), [review.py](../runtime/airsign/review.py) | Recheck the original and the reviewed bytes. Verification of a disposable edit leaves the workspace write skipped. |
| Run the fixed diagnostic | [fixture_runner.py](../runtime/airsign/fixture_runner.py), [linux_sandbox.py](../runtime/airsign/linux_sandbox.py) | The separate test runner accepts only built-in cases. It cannot execute reviewed projects. |

The installed package lives in [runtime/airsign](../runtime/airsign/). Keep [phase0](../phase0/) experiments outside the wheel. The [roadmap](Roadmap.md) lists shared contracts and design decisions.

## Avoid overlapping work

| Work | Coordination |
| --- | --- |
| Session listing (#65) and sandbox diagnostics (#68) | Independent starting points if unclaimed. |
| Refusal tests (#66) and readable history (#67) | Coordinate session tests with #65 and CLI tests with #68. Agree output compatibility before changing replay. |
| Scratch cleanup (#69) and history wording (#74) | Keep cleanup explicit. History must distinguish observation from attribution. |
| Host support (#70), streaming (#73), multi-file review (#75), reviewer identity (#76) | Propose the design first. Agree record and file boundaries before implementing #75. |
| Codex diagnostic (#71) and Claude comparison (#72) | Confirm a suitable disposable Linux host. Coordinate edits to the trial report with #74. |
| Study plan (#77) | Deliver the plan. Recruitment needs a separate decision. |
| Coverage (#83, #84) | Agree the coverage table before exposing it in the CLI. Coordinate README edits with #91. |
| Test execution (#85–#88) | Separate timeout reporting from proposals for test selection, descendants and reviewed edits. |
| Workspace ownership (#89) and restart tests (#90) | Coordinate daemon tests. Agree ownership before changing the runtime. |

## Check and submit

```bash
uv run --locked --offline python scripts/check.py
bash scripts/check-wheel.sh
git diff --check
```

The fixture deliberately starts with a failing assertion. The check must subsequently confirm the fix and exit successfully. The wheel check installs outside the checkout. Run the [Linux trials](Phase-0.md) when relevant and report any checks you could not run.

- If offline sync misses a package, run the bootstrap script with network access once.
- If a sandbox check reports unavailable, compare the host with the [trial requirements](Phase-0.md#setup). Report the missing prerequisite on the issue. Keep sandbox controls enabled.
- If a fork needs CI approval, request it on the PR. Reviewers should inspect the proposed workflows before allowing a run.

Commit the relevant files, push your branch with `git push -u origin HEAD` and use the [PR template](../.github/pull_request_template.md). Paste a permalink to your claim comment. Link the issue with `Refs #123` for partial work or `Closes #123` for the final change. Follow the [merge rules](../CONTRIBUTING.md#review-and-merge).

## Maintainer triage

Keep one current priority, one status and one milestone label per open task. P0 blocks the baseline, P1 is current work and P2 is queued. Milestone labels group integration evidence (M0), runtime (M1), file review (M2), sandbox (M3) and onboarding (M7).

Use [design](https://github.com/abhinavtie2008/airsign-workbench/issues?q=is%3Aopen%20label%3Astatus%3Aneeds-design) or [host](https://github.com/abhinavtie2008/airsign-workbench/issues?q=is%3Aopen%20label%3Astatus%3Aneeds-host) for prerequisites. Move ready work to `status:in-progress` when claimed and `status:needs-review` when submitted. Link blockers in a comment. Close only when the agreed outcome is met.
