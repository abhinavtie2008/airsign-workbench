# Roadmap

The work is split into four parts so that people can work side by side. It comes from the gaps stated in this repository's documents and code. It is a plan, not a promise, and nothing here enables protected mode or agent execution.

## The four parts

| Part | Goal | Main files | Issues |
| --- | --- | --- | --- |
| [Core](https://github.com/abhinavtie2008/airsign-workbench/labels/area%3Acore) | Sessions, policy, receipts and the CLI are complete and easy to read | `runtime/airsign/` `contracts.py`, `policy.py`, `receipts.py`, `registry.py`, `cli.py`, `workspace_cli.py` | #65, #66, #67, #89, #90 |
| [Sandbox](https://github.com/abhinavtie2008/airsign-workbench/labels/area%3Asandbox) | Disposable execution is isolated, cleans up and says what a host lacks | `runtime/airsign/` `linux_sandbox.py`, `fixture_runner.py`, `fixture_worker.py`, `scratch.py`. `phase0/` containment, combined and network experiments | #68, #69, #70, #85, #86, #87 |
| [Adapter](https://github.com/abhinavtie2008/airsign-workbench/labels/area%3Aadapter) | We know what a real agent does and which paths the gate covers | `runtime/airsign/daemon.py`. `phase0/` gate, handoff, provider, HTTPS and agent experiments | #71, #72, #73, #83, #84 |
| [Review](https://github.com/abhinavtie2008/airsign-workbench/labels/area%3Areview) | A person can decide, and later see what happened | `runtime/airsign/review.py`. `phase0/` signed, reviewers, recovery, reconcile and summary | #74, #75, #76, #77, #88 |

## Shared files

Several parts depend on these, so agree the change in an issue before writing it.

- `runtime/airsign/contracts.py`, `receipts.py` and `daemon.py` define records and messages.
- `phase0/fixture.py` and `phase0/readiness.py` decide what the trials prove.

## Order

See [Start here](Start-here.md) for the current queue, shared file conflicts and how to claim an issue.

- Issues marked [good first issue](https://github.com/abhinavtie2008/airsign-workbench/labels/good%20first%20issue) are scoped for newcomers. Check ownership and shared tests before claiming one.
- #75 builds on the session records (Core) and scratch copies (Sandbox).
- #70, #73, #75, #76, #86, #87, #88 and #89 need an agreed design before code.
- Complete #83 before #84. Coordinate contributor workflow updates (#91) with #83.

## What you need

Most work needs only the setup in [Contributing](../CONTRIBUTING.md). Running the sandbox or the trials needs a disposable Debian 13 x86-64 machine, described in [Phase 0](Phase-0.md). Pull request CI does not run the trials, so say in your PR whether you ran them.

## Maintainer decisions

These are not open tasks.

- Whether and when to enable agent execution or protected mode.
- Running the billable live provider check, which needs a private key.
- Pilot scope and any release.
