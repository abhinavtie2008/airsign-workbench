## Summary

<!-- What changes, and why. -->

<!-- Link the existing issue for every PR. Use Closes #123 for completed work or Refs #123 for partial work. -->
- Issue link and keyword (Refs or Closes)
- Claim comment permalink (issue comment menu → Copy link)

<!-- List any dependencies and acceptance criteria still open. -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Docs, configuration or tooling
- [ ] Dependency update

## Changes and user impact

## How it was tested

<!-- Commands you ran and what you saw. Redact paths, keys and private code. -->

## Security impact

<!-- Does this touch permissions, approvals, the sandbox, credentials, stored data or CI? Write "none" if not. -->

## Coverage limits and rollback

<!-- What is not covered. How to undo this, and anything that cannot be undone. -->

## Checklist

- [ ] One focused change, with tests for new behaviour
- [ ] `uv run --locked --offline python scripts/check.py` passes
- [ ] Updated relevant documentation and added a changelog line if users or reviewers would notice
- [ ] Meets the [definition of done](https://github.com/abhinavtie2008/airsign-workbench/blob/main/docs/definition-of-done.md), or says which line does not
- [ ] No claim of protection that the code does not enforce
- [ ] Checked for secrets and private data
- [ ] Dependency changes include both `pyproject.toml` and `uv.lock`
- [ ] Stacked PR: the parent PR is named above
- [ ] Requested review from a code owner other than me
