# Contributor workflow

Start with a short description of the problem and the expected behaviour. Use a dedicated branch and keep each pull request focused on one change. Include the commands used to check it, any limitations and a redacted example for permission changes.

Keep credentials, private code and raw agent transcripts out of issues and pull requests. Report sensitive defects to the maintainer privately.

## Every change starts with an issue

Search [open and closed issues](https://github.com/abhinavtie2008/airsign-workbench/issues?q=is%3Aissue) before starting. Use an existing open issue or [create one](https://github.com/abhinavtie2008/airsign-workbench/issues/new/choose) before branching, including for small fixes, documentation, tooling and work delegated to an agent. Group related edits under one outcome. Follow [private reporting](SECURITY.md) for sensitive problems.

## Claim every task

Before branching or starting work, **everyone, including maintainers, must comment on the issue**. Check comments, assignees and linked PRs first. If someone has claimed it, wait for agreement. For a handoff, record what is done, link any branch or PR and confirm the new owner on the issue. The incoming owner posts their own claim.

> I'd like to add a session listing and check empty results. I expect to edit `runtime/airsign/cli.py` and `tests/test_cli.py`. Please assign this to me.

Request assignment in that comment and wait for a maintainer to assign you. Maintainers working on a task comment first, then self-assign. Keep one primary assignee. A `status:ready` label means the scope is clear, not that the issue is free. For `status:needs-design`, propose a design and wait for agreement before implementation. For `status:blocked`, wait for the dependency to be resolved.

## Your first contribution

Use the [walkthrough](docs/Start-here.md) for setup, ownership, troubleshooting and the runtime map.

1. Read the [roadmap](docs/Roadmap.md) and pick an open issue, ideally a [good first issue](https://github.com/abhinavtie2008/airsign-workbench/labels/good%20first%20issue).
2. Follow the [claim and assignment steps](#claim-every-task).
3. Fork the repository unless you have been added as a collaborator, then branch from current `main`. In a fork clone, run `git remote add upstream https://github.com/abhinavtie2008/airsign-workbench.git` once and fetch with `git fetch upstream`. Branch from `upstream/main`.
4. Set up and run the checks as described under [Local development](#local-development).
5. Link the issue and your claim comment in your pull request and list the acceptance checks you completed. On your first PR from a fork, CI starts only after the maintainer approves the run.

## Ground rules

These are product boundaries. Raise an issue and get agreement before a change that crosses one.

- **Synthetic or disposable data only** in experiments, tests, issues and PRs.
- **Deny by default.** Missing or stale information never allows an action.
- **Protected mode and agent execution stay disabled** until the maintainer decides otherwise.
- **Claim only what is enforced.** A planned or simulated control is never described as protection.
- **Keep `phase0/` out of the wheel.**

A change is finished when it meets the [definition of done](docs/definition-of-done.md).

## Local development

Use Linux with Git, OpenSSH (including ssh-keygen), OpenSSL, Python 3.12 and uv 0.13.15. A Windows contributor can use a Linux environment, but Windows and WSL support have not been verified. Start from a fresh clone.

1. Run `bash scripts/bootstrap.sh`, or `uv sync --locked`, once to populate the environment. For a warm cache and existing interpreter use `uv sync --locked --offline`.
2. Run `uv run --locked --offline python scripts/check.py` before opening a PR. This runs Ruff, formatting, strict mypy, a lighter mypy pass over `phase0/`, pytest, Phase 0 unit tests, the disposable fixture, a Markdown link check and installed CLI smoke tests. The fixture first confirms an intentional assertion failure and then applies a known fix to temporary files.
3. Run `bash scripts/check-wheel.sh` to build a wheel and install it in a temporary environment with runtime dependencies only. It checks both entry points outside the repository. To keep a wheel locally use `uv build --wheel --offline --no-build-isolation`.
4. Keep source in `runtime/airsign/`, package tests in `tests/` and disposable integration experiments in `phase0/`. For dependency changes commit both pyproject.toml and uv.lock. The wheel should include only the runtime package and metadata.

## Branches and pull requests

- Branch from `main`. Name it `feat/…`, `fix/…`, `docs/…` or `chore/…` plus a few words.
- Include the issue number in the branch name. Link partial work with `Refs #123` and reserve `Closes #123` for the last change that meets the acceptance criteria.
- Fill in the pull request template. Add a line under *Unreleased* in the [changelog](CHANGELOG.md) for anything a user or reviewer would notice. Keep drafts as draft PRs until they are ready.
- If your work depends on another open PR, target that branch and say so. Retarget to `main` after the parent merges.

## Review and merge

Nothing reaches `main` without a pull request that the maintainer has approved. See [CODEOWNERS](.github/CODEOWNERS).


### Independent review

-Every pull request must receive a formal approving review
from an eligible code owner who is different from the
pull request author.
-This requirement applies to all contributors, including
repository maintainers and repository owners.
-Authors must not approve their own pull requests.
-The approval must apply to the latest reviewable changes.
A new push invalidates earlier approval, so a fresh
approval from another eligible reviewer is required.
-Maintainer-authored pull requests follow exactly the same
independent review requirements.
-No routine review bypasses are permitted.

- The `ci-ok` check must pass, and CodeQL must report no new errors or high severity alerts.
- A new push dismisses earlier approval.
- Resolve every review thread before merging.
- `main` takes squash merges only, from a branch that is up to date with `main`. The PR title becomes the commit message.
- After a squash merge, rebase any PR that was stacked on the merged branch.

The rules live in [main.json](.github/rulesets/main.json). Editing that file does not change GitHub by itself. The maintainer imports it under Settings, Rules, Rulesets.

## CI checks

| Job | What it checks |
| --- | --- |
| Test (Python 3.12 and 3.13) | `scripts/check.py` and the wheel build |
| Coverage | Branch coverage of `runtime/airsign/`, with the minimum in `pyproject.toml` |
| Secrets and dependencies | gitleaks over the history and pip-audit over `uv.lock` |
| Workflow and shell lint | actionlint, zizmor and ShellCheck |
| CodeQL | Static security analysis of Python and workflows |
| Dependency review | Vulnerable dependencies added by the PR |
| Strict documentation | Build the searchable site from the public navigation list |
| ci-ok | Passes only when the jobs above pass. This is the required check |

CI installs tools and dependencies from the network, and runs the weekly audit even without a new commit. The tests use local loopback sockets for fake endpoints. They do not contact a model provider or require credentials. Offline mode is a dependency setting, not an OS network sandbox.

The [Linux trials](.github/workflows/linux-trials.yml) workflow runs the Phase 0 sandbox trials in a Debian 13 filesystem, using a scripted local provider and no credentials. It runs on relevant pushes to main, weekly and on manual dispatch from main. Pull requests use the regular CI suite. For pre-merge evidence run `uv run --locked python -m phase0.readiness` on a supported disposable Linux machine. Check the hosted report after merging. Docker installs dependencies with its default restrictions. The runner exports that filesystem and starts an unprivileged bubblewrap process under a dedicated AppArmor profile. Only the trial home, temporary storage and report directory need writable file storage. The trials have a private network with loopback and a fresh procfs. Running them inside Docker instead can block nested procfs mounts and the per-namespace limit used by `--disable-userns`. A fixed startup probe checks both before launching any agent. It preserves the original readiness verdict and report without replaying failed reviews. Its container image, Claude Code and uv versions are updated by hand.

If a workflow fails on `main`, the failure watcher opens an issue and closes it after the next success.

Dependabot proposes updates for locked dependencies and actions. Tool versions written inside [ci.yml](.github/workflows/ci.yml) (uv, coverage, pip-audit, gitleaks, actionlint, zizmor) are updated by hand, with the new checksum where there is one.

The broader Linux integration suite has its own prerequisites in [Phase 0](docs/Phase-0.md). Pull request CI does not run it, so note in your PR if you ran it.

## Editor and hooks

To run the fast checks before each commit, use `uvx pre-commit@4.7.0 install`. A [dev container](.devcontainer/devcontainer.json) is available for contributors who are not on Linux.
