# Maintainer policy and offline execution

Run `airsign-bot policy explain` for the classification table in JSON. The command accepts no proposal, token or approval. Unknown operations are denied. The existing local ledger records describe past observations. They cannot grant authority.

| Level | Action | Decision |
| --- | --- | --- |
| L0 | Read scoped metadata | Local operator or maintainer with evidence of read access |
| L1 | Analyze scoped records | Same, with evidence |
| L2 | Prepare a private draft | Same, no publication |
| L3 | Reply to a Discussion or create an issue | Protected review required. Simulation only |
| L4 | Create a branch, commit or PR | Disabled |
| Forbidden | All remaining writes, including labels, assignments, approvals, merges, rules, secrets, permission grants, releases and bypasses | Deny |

The classifier describes the policy for candidate actions. It does not replace the existing read adapter's access checks. No model, local record, slash command or dispatch can approve a write. Policy and executor modules expose no GitHub write client. The only simulated host lives in tests. A future integration needs its own issue and independent review.

## Protected review contract

1. A human selects public-safe text. A separate public Workbench issue comment identifies the proposal. The snapshot binds the numeric and node IDs, comment digest, edit time, source Discussion and version, destination and version, operation, title and exact body. A reply targets the source Discussion. An issue targets Workbench. The source link and opaque effect marker are part of the reviewed body.
2. The preview shows only a Workbench link, digest, operation and expiry. The digest also covers the requester, expected reviewer, workflow and code SHA, policy version and digest, run and attempt. Changes require fresh review. Retry counters and approval IDs are excluded from the effect key.
3. Only a first-attempt manual dispatch from reviewed protected main qualifies for simulation. Both workflow and code SHA must equal the observed main SHA. The owner must independently approve in the fixed `airsign-bot-write` environment. Reject bypass, missing protections, ambiguous history, revoked authority, owner self-dispatch, bot identities, clock ambiguity and expiry. PR code-owner approval is separate.
4. Each simulated job requires precisely the listed permissions. The names below are fixture identities. No corresponding workflow is installed.

| Job | Workflow filename | Read scopes | Write scope |
| --- | --- | --- | --- |
| reply | maintainer-reply.yml | actions, contents, issues | discussions |
| issue | maintainer-issue.yml | actions, contents, discussions | issues |

## Single attempt and recovery

Simulation defaults to off. The first proposed pilot is one owner-reviewed Discussion reply. Issue creation is exercised in a separate test job identity. Neither is activated. No CLI flag, environment setting or repository event turns a simulation into a live operation.

A simulated remote service serializes the target, checks complete receipt evidence, then atomically reserves the approval event, run and effect. The executor rechecks the snapshot and clock before a single attempt. The reservation stays spent even if authority changes or the response is lost. A matching receipt must have the expected bot author, repository, destination, operation, title, body, link and marker. Multiple matches, missing history, queue overflow, malformed evidence or a lost receipt require human reconciliation. Never resubmit automatically. Return only bounded result codes, policy version and a verified public permalink.

Tests exercise fresh callers against one synthetic service. They do not establish that GitHub can atomically reserve effects or preserve review history across runners. A live design must prove durable duplicate protection, trusted evidence retrieval, review history, disabled retries, main-only dispatch, queue compatibility and marker round trips. A local SQLite file or workflow cache cannot provide those guarantees. The pinned workflow linter still rejects the proposed queue option. Keep live publication disabled.

## Verify and roll back

Run `uv run --locked --offline python -m pytest -q tests/test_policy.py tests/test_executor.py` after setup. Revert this milestone to remove the classifier, simulation, tests and explanatory command. There is no schema migration, workflow, dispatch, environment configuration or remote effect to reverse.
