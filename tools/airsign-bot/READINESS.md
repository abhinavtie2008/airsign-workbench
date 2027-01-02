# Maintainer bot release review

**Decision on 2 January 2027 — Hold publication.** The candidate scope is a local contributor preview of the development build. This is an implementation review, with independent code-owner approval still required. The package remains private, version 0.1.0.dev0. This review authorizes no tag, release, deployment or permission change.

## Scope and evidence

The review covers the stack through [#119](https://github.com/abhinavtie2008/airsign-workbench/pull/119) plus [#120](https://github.com/abhinavtie2008/airsign-workbench/issues/120) recovery changes. Confirm the final tree after the stack lands. No branch check is transferable to a different commit.

| Surface | Verified in code or tests | Boundary |
| --- | --- | --- |
| Identity and events | Workbench name and numeric ID 1518064886, trusted main SHA and workflow reference, actor, event/action, parent, scope and revision checks. Edited, removed and recategorized sources invalidate stale drafts. | The native read workflow is a fixture. No real webhook delivery, queue or automatic Discussion responder is installed. |
| Replay and recovery | Fixture reconciliation checks exact content, bot identity and effect markers. Incomplete evidence and overflow stop automatic progress. Recovery sanitizes active agent state and preserves indexed data. | No live exactly-once guarantee. Runners cannot depend on previous SQLite files. An existing watcher rerun can repeat a comment or process an older result. |
| Discussion and PR handling | Seven categories including Show and tell and Polls. Authenticated GraphQL reads. Exact command recognition and structured draft tools. Remote text remains untrusted. | No category creation, live response or automatic claim assignment. Review harvested text before sharing it with a provider. |
| Human control | Offline policy and executor tests cover replay, changed state, forged evidence, approval reuse and uncertain delivery. Unknown actions default to deny. | No production approval environment verified. The executor has a synthetic host only. No bot merge, PR approval, branch push or release publisher. |
| Storage and observability | Private SQLite cache, default-off traces, bounded export, failure isolation, private static dashboard and explicit public refresh. | A shared OS account can view shared local data. Deleting a profile does not erase previous exports or backups. |
| Packaging | Separate nested environment and lock. The wheel check runs credential-free diagnostics outside the checkout and imports optional modules. Product wheel checked for bot paths and direct bot/MCP requirements. | No PyPI publication. Keep the root runtime independent and rerun the wheel check after dependency changes. |

## Compatibility matrix

| Client or system | Evidence and status |
| --- | --- |
| Linux, Python 3.12 and 3.13 | CI matrix targets both. Require successful test jobs on the final head. Local recovery tested on Linux. |
| MCP Python SDK 2.4.1, STDIO | Subprocess client exercises 15 tools, task scoping, input rejection, reports and completed handoffs. Connector launch uses an environment allowlist. |
| Claude Code, Codex, Gemini CLI, Copilot | Registration labels only. No live vendor compatibility certification. Test one consenting local client with synthetic data before making any named compatibility claim. |
| ACP and A2A | No verified ACP adapter. Remote A2A excluded. No remote orchestration service or HTTP listener. |
| macOS and Windows | No end-to-end certification. Verify private directory permissions independently before use. |

Task briefs and reservations coordinate work in one local database. They do not sandbox an external editor or enforce separate worktrees. Evidence is self-reported. An agent's own launch environment and network access remain the operator's responsibility.

## Workflow and cost audit

See the [operations matrix](OPERATIONS.md#workflow-controls) for triggers, token scopes and recovery. CI tests PR code. The failure watcher reads completed default-branch CI and trial runs, excludes PR runs and checks out no upstream code. It alone owns the ci-failure thread. Its title-and-label match does not verify the original issue author. Check provenance before relying on it. Do not give an untrusted fork write tokens or secrets. No pull_request_target workflow was present.

There is one ci-ok aggregate. It requires the test matrix to succeed, then permits success or skipped for other dependencies. Inspect skipped jobs, especially dependency review on PRs. Check CodeQL results independently. The branch endpoint reported protected main but exposed no required checks in its summary. Detailed enforcement and bypass settings were unavailable. Treat enforcement as unverified.

| Integration | Scope and outstanding verification |
| --- | --- |
| CI and Codecov | Local coverage is enforced independently. Optional token-based upload only on Workbench main pushes. No PR changed-file coverage claim. Confirm [open-source eligibility](https://about.codecov.io/for/open-source/) or leave the token unset. |
| Dependencies | CI runs pip-audit on both locks. OSV scans only the root lockfile and writes a text report. Renovate configuration covers selected regex updates with automerge disabled. App installation and active scheduling are unverified. |
| CodeQL and Scorecard | CI requests security-events write for CodeQL. Scorecard publishes results and uploads SARIF on main or schedule. Neither green job status nor missing alerts proves zero findings. |
| Documentation and drafts | Zensical builds public docs. Pages deploys from trusted main. Release Drafter has contents write but explicitly disables publication. Check the real deployment and draft separately. |
| Cost | No paid model, remote telemetry, hosted database, public server or subscription is required for the local path. Standard public-repository runners are assumed. Review [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) before changing visibility, runner class, storage or retention. Local hardware and network costs and any separately selected provider remain outside this claim. |

## Verification and release gates

The local bot suite passed 99 tests at 91% coverage. Ruff, formatting, strict mypy, the isolated wheel check and a clean schema-5 backup, restore and dashboard drill passed. No bot tests were skipped. Reproduce with the [verification commands](README.md#verification) and use the PR checks for current security and product results. Main-only deployments, scheduled trials, real vendor sessions, destructive incident exercises and live write approvals were not run for this review.

The product checks passed 134 pytest cases and 183 unittest cases. The first offline product wheel run lacked a cached locked Rich distribution. A fresh locked runtime sync populated the cache and the unchanged offline wheel check passed. Both documentation checks passed. An empty package cache needs an initial sync before offline use.

- [ ] Merge reviewed parents in order, rebase the remaining stack after squashes and verify the final diff. Obtain independent approval for each current head.
- [ ] Owner verifies effective branch rules, required ci-ok, code-owner review, stale approval handling, bypass permissions, fork restrictions and read-only default token permissions.
- [ ] Confirm both Python jobs, product and bot wheels, coverage, docs, workflow lint, dependency review, CodeQL, secrets and dependency scans on the final applicable revision. Triage alerts and unexpected skips. Check the latest trusted main Linux trials.
- [ ] Rehearse restore in a private operator account. Verify dashboard freshness, revocation and retained data. Confirm public outputs and external service costs.
- [ ] Keep all live bot writes disabled. Any future activation needs a separate issue, trusted workflow, independently verified protected environment and replay review.
- [ ] Human maintainer records the scope, residual risks and go/no-go decision. Do not infer a release from passing CI.
