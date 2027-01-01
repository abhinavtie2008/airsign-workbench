# External services setup

## What the repository supplies

CI keeps the 85% coverage gate in pyproject.toml and requires a strict documentation build. Codecov is optional. Scorecard, OSV, release drafts and publishing run separately. Service accounts, billing, repository settings and publication decisions belong to the owner. Choose free options only and stop if a paid upgrade is required.

## Owner checklist after merge

1. **Actions and scanning.** Under Settings → Actions → General review the allowed actions, including the pinned official actions in this repository. Keep default token permissions restricted. Permit the declared job permissions for draft contents, Pages deployment, OIDC and security events. No workflow needs permission to approve pull requests. Check that code scanning is enabled under Settings → Advanced Security. Repository policy can override workflow permissions. Confirm CI passes and the existing required check is still named `ci-ok`.
2. **Documentation.** Under Settings → Pages → Build and deployment, select GitHub Actions. Limit the github-pages environment to main. Under Actions → Documentation choose Run workflow on main. The owner controls hosting and environment rules. Verify the deployment URL, navigation, search and a trial link at the expected [project site](https://abhinavtie2008.github.io/airsign-workbench/). A successful local build alone does not publish the site.
3. **Coverage.** Sign into [Codecov](https://app.codecov.io/) with GitHub. Select abhinavtie2008 and add airsign-workbench. In repository Settings find the upload token. Save it only under GitHub Settings → Secrets and variables → Actions → New repository secret as `CODECOV_TOKEN`. The owner controls this credential. Confirm a subsequent main push shows the matching commit on Codecov. Without it, CI still exports XML and skips sharing. Public fork PRs may qualify for tokenless uploads under [Codecov rules](https://docs.codecov.com/docs/codecov-tokens), subject to repository and organization settings. This workflow skips uploads for all PRs and never assumes tokenless access to main.
4. **Security reports.** After a main push, check Actions → OpenSSF Scorecard and Security → Code scanning for SARIF. The public [Scorecard](https://scorecard.dev/) reflects repository practices, including dependency hygiene and review controls. Verify the public result before adding a badge. Review OSV lockfile scan summaries and logs alongside pip-audit. Investigate overlaps manually. No OSV issues are automatically opened or closed. If publishing is denied, the owner must review organization policy and OIDC permissions.
5. **Dependency updates.** Install the official [Renovate App](https://github.com/apps/renovate) for only this repository. Enable onboarding. Review the onboarding PR if offered. A committed configuration can skip onboarding, in which case inspect the first run and update PR. Only the owner can authorize installation. Expect only the three custom matches listed below. Pause the app if it proposes unrelated updates. Keep automatic merging off.
6. **Release drafts.** Inspect Releases after a main push. Confirm a single unpublished development draft with attribution and an uncategorized fallback. Review untrusted titles, links, contributors, version and tag manually before any publication. Only the maintainer decides when to release. The workflow requests contents write for this draft only.
7. **Discussions.** Under Settings → General → Features verify Discussions. Open Discussions → edit categories, then add or adapt the categories below. These settings require administrative access. Verify each format in the new discussion menu. Use Issues for accepted tasks and Projects for planning.
8. **Future bot only.** Defer [Langfuse](Bot-observability.md) until the bot exists. An owner would choose Cloud or a self-hosted endpoint, approve retention and redaction, then provision a project public key, secret key and base URL in the bot's private environment. Do not provision them for Workbench. Validate with synthetic data and confirm offline operation before opting in.

## Dependency ownership

Dependabot owns uv dependencies and action references. Renovate uses only the [regex manager](https://docs.renovatebot.com/modules/manager/regex/) for coverage, pip-audit and zizmor in the CI workflow. Check all coverage invocations move together. Validate changes with `renovate-config-validator --strict renovate.json`.

Keep uv and uv_build synchronized across packaging, CI, Pages, trials and setup instructions. Update Claude Code only after comparing the pinned trial evidence. For Gitleaks, actionlint and OSV-Scanner, verify the release archive or binary and update its digest in the same change. Review Debian separately by resolving the trixie-slim image digest and rerunning Linux trials. These coupled pins are excluded from automated updates.

## Discussions

| Category | Format | Purpose |
| --- | --- | --- |
| Introductions | Open discussion | Meet contributors and share interests |
| Help & Setup | Q&A | Mark a reproducible setup answer |
| Ideas & Brainstorming | Open discussion | Explore possible improvements |
| Architecture | Open discussion | Compare designs before recording a decision in an issue |
| Announcements | Announcement | Maintainer updates |
| Show & Tell | Open discussion | Demonstrate synthetic examples |

Keep credentials out of chat, public issues, source files and logs. Follow the [private reporting process](../SECURITY.md) for vulnerabilities.
