# Read-only event fixtures

This example is documentation only. Keep it outside the workflows directory. The current workflow linter cannot validate the bounded queue. A separate review must verify compatible tooling, the trusted main revision and each scope before activation. No upstream checkout, artifacts, caches, private output or inherited secrets.

```yaml
name: Workbench discussion fixture
on:
  discussion:
    types: [created, edited, deleted, category_changed, answered, unanswered]
  discussion_comment:
    types: [created, edited, deleted]
permissions: {}
jobs:
  analyze:
    if: github.repository == 'abhinavtie2008/airsign-workbench' && github.repository_id == '1518064886' && github.ref == 'refs/heads/main'
    permissions:
      contents: read
      discussions: read
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    steps:
      - run: echo 'Fixture only'
```

After compatibility review, the native job requires this additional fragment.

```yaml
concurrency:
  group: airsign-discussion-${{ github.repository_id }}-${{ github.event.discussion.id }}
  queue: max
  cancel-in-progress: false
```

Use the parent object for comment queues. At 100 pending jobs stop relying on delivery and reconcile manually. Dispatch and scheduled refreshes must read current state, never replay submission. A completion observer uses workflow_run completed, a reviewed ID and name mapping, and the upstream head SHA. Use actions read access in place of discussions. For issue and PR fixtures use issues or pull-requests read access respectively. Never run operational code from a PR ref. Keep fork tests separate. All job output is public.

## Existing Workbench watcher and dependency scans

The failure watcher handles Workbench default-branch CI and Linux trials. It checks repository identity, event type and the latest matching completed result among the first 100 runs. A late or superseded attempt is ignored. Only a single GitHub Actions bot issue with the matching title, label, workflow-specific introduction, Workbench run link and commit line is eligible. Original unmarked incidents and CRLF bodies are supported. Ambiguous ownership needs manual reconciliation. An attempt marker in the issue or a bot comment suppresses replay even after a manual close. Legacy events without markers cannot prove prior delivery. Check the newest run and the existing incident before manual recovery. Concurrent API changes and removed markers can still require reconciliation.

The OSV workflow independently scans the root and maintainer lockfiles. It copies only regular lockfiles into a temporary directory. Each job log summary contains the path, total unique findings and at most 50 rows with provider, advisory ID, package, version and path. A failed or unreadable scan logs the exit code and up to 8 KiB of scanner stderr with command processing suspended. Logs are public. A missing or unreadable report fails the scan. Review incomplete scans separately. A clean scan does not establish release readiness.

From a trusted checkout with Node and jq installed, run `node --test scripts/test-maintainer-workflows.mjs` to exercise the embedded watcher with mocked GitHub data and validate both OSV summaries. The unprivileged workflow lint job runs these fixtures. They never run inside the privileged watcher.
