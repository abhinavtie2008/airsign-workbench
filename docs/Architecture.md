# Architecture and limitations

## Implemented in the package

The [CLI](../README.md) registers a workspace and stores its owner, session identifiers and mandate revisions in local SQLite. A policy decision checks the requested operation, identity, scope and remaining budget. The broker must receive a committed decision before delivery. A missing result stays unknown.

A reviewed edit can change a disposable copy. The controller checks the original, the decision and the resulting copy, then discards that copy. A verified scratch result does not mean a workspace file changed. The separate Linux diagnostic executes two built-in cases and waits for one child per case.

See the [module map](Start-here.md#find-the-code) and [security reporting policy](../SECURITY.md).

## Experimental

The [trial matrix](Phase-0.md#adapter-coverage-decision) covers specific versions, scripted provider responses and synthetic files. A failed hook exposed a synthetic marker. The restricted broker has separate evidence. General command isolation, complete descendant tracking and universal network mediation remain unverified.

## Planned

See the [roadmap](Roadmap.md) for open design decisions. The [possible bot integration](Bot-observability.md) is separate from the CLI. CI scores, coverage reports and dependency scans describe development practices. They do not certify live protection.

## Who owns a workspace with multiple sessions?

**Proposal for [#89](https://github.com/abhinavtie2008/airsign-workbench/issues/89).** Maintainer decision requested before implementation. Should one local coordinator own a workspace from first admission until its last worker drains, with one private worker per active session?

### What exists today

The [registry](../runtime/airsign/registry.py) resolves a root and checks its stored owner and project ID. Its SQLite write transaction serializes registry access, even across projects in the same database. It ends when the context exits. It cannot establish ownership between requests.

The [decision service](../runtime/airsign/daemon.py) spawns a process with a private socket pair for one fresh session and ordered plan. It checks history, commits a proposal before replying and journals observations before acknowledgment. The trusted broker verifies signatures and holds the delivery guard during release. These [#53](https://github.com/abhinavtie2008/airsign-workbench/issues/53) boundaries must survive any migration.

### Options

| Choice | Benefit | Cost |
| --- | --- | --- |
| One workspace service handling every session directly | One authority and one place to order decisions | Must multiplex plans, broker channels, reviewer waits and journals. A blocked handler or misrouted frame can affect another session. |
| One coordinator supervising separate session workers | Retains private channels, independent plans and worker lifetimes. A failed worker can be retired alone. | Requires explicit admission, shutdown and protection against surviving workers after a parent crash. |

**Recommend the coordinator.** Keep policy and receipts in the existing worker path. The coordinator owns admission and lifetime only. Its loss stops the group. A review delay in session A must allow session B to proceed.

### Proposed lifetime on one Linux host

1. **Identify.** Resolve the root strictly, pin an open directory and compare device and inode. Use that physical identity for exclusion across path aliases and alternate registry paths. Check the UID, canonical registry, registered root and project ID before admitting any session. Reject conflicting bindings, replacement roots and unverifiable identities. Limit this design to cooperating processes on a local filesystem under one OS user.
2. **Elect.** Before taking work, acquire an exclusive nonblocking OS file lock in one private per-user runtime directory keyed by physical identity. Validate file ownership and reject links. Keep the lock file stable across restarts. Never delete it to break contention. A PID or elapsed timeout is insufficient proof of ownership. After locking, recheck identity and registry state. Assign a fresh coordinator generation.
3. **Admit.** A trusted launcher submits sessions through its existing parent context. A separate starter without that context gets a busy result and must not start another owner. This design has no cross-process discovery endpoint. Independently launched clients would need a separately approved connection design. Reserve each session ID once and bind its revision, agent instance, plan, enrollment, journal and private channel. Reject duplicate admission and stale or cross-session frames.
4. **Run.** Keep per-session ordering and action budgets independent. Never wait for a reviewer inside a registry transaction. Recheck generation, binding, expected history and authorization immediately before delivery. Preserve the broker's guard and separate journal storage. Serialize conflicting file operations and revalidate the baseline after waiting. Abort on a changed baseline or lock failure.
5. **Stop.** Retire a completed worker after closing its channel and collecting its exit. Keep ownership while any other worker or delivery remains active. After the last session, atomically stop admission, drain or cancel pending work, close channels and reap children before releasing the lock. A racing admission either joins before draining or receives busy.

### Crash and restart

The future launcher must keep a reference to the same locked open file description in every process capable of delivery until that process can no longer act. A participant closes its reference on exit and must never explicitly unlock the shared description. Do not pass it to untrusted tools. Loss of the coordinator channel invalidates new delivery. A surviving broker holding the lock prevents a replacement from overlapping an in-flight release. If it hangs, report busy and require operator investigation.

A new owner can start only after exclusive acquisition and fresh validation. Inspect committed receipts and the separate journal. Preserve interrupted actions with missing results as unknown, even when a decision exists. Never replay a delivery, reuse an approval or resume an old channel. Reconcile effects separately and require a fresh session for new work. Coordinate replay tests with [#90](https://github.com/abhinavtie2008/airsign-workbench/issues/90).

### Acceptance scenarios for a future implementation

| Synthetic case | Expected result |
| --- | --- |
| Two independent starts race for root A | Exactly one owner, loser reports busy before spawning or delivering. |
| A, a symlink to A and a second registry for A | Same exclusion key. No competing owner. Reject conflicting registration even after the alias resolves. |
| Separate roots A and B | Both may start. A shared SQLite file may briefly serialize transactions. |
| Two sessions under A | Distinct channels and receipts. Pause one for review, complete the other, reject crossed messages and duplicate admission. |
| Coordinator dies during release | Survivor prevents takeover until quiescent. Replacement reports any unresolved effect as unknown and sends nothing again. |
| Normal stop and restart | Last worker drains, lock becomes available, generation changes and old approvals fail. |

### Compatibility and decision gate

Keep CLI session creation, revision, replay and JSON output compatible. A stored session is independent of a live worker. Preserve short-lived CLI use with a one-session launcher. Document busy outcomes before rollout. Do not mix old lock-unaware brokers with a new owner. Drain legacy runs first.

Check the [daemon tests](../tests/test_daemon.py), [installed adapter check](../scripts/check_adapter.py) and [fixture handoff](../phase0/handoff.py) against unchanged private socket framing, process cleanup, separate audit callbacks and fresh-session rejection on restart. Keep fixtures outside the wheel. If the lifecycle cannot be guaranteed, stop admission. This proposal adds no listener, schema change or runtime behavior.
