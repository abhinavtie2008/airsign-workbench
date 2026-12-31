# Definition of done

A change is done when every line below is true, or the PR says which line is not and why.

## Every change

- [ ] It does one thing and the PR says why.
- [ ] Tests cover the new behaviour. A bug fix has a test that fails without the fix.
- [ ] `uv run --locked --offline python scripts/check.py` passes, and `ci-ok` is green on the PR.
- [ ] No keys, private code or raw agent transcripts appear in the diff, the PR text or CI output.
- [ ] Documents the change makes wrong are updated.
- [ ] Anything a user or reviewer would notice has a line in the [changelog](../CHANGELOG.md).

## Also, for permissions, approvals, sandboxing or receipts

- [ ] A test covers the refusal path, not only the success path.
- [ ] A failure leaves the original files unchanged, or records that their state is unknown.
- [ ] Receipts and logs hold no raw paths, commands or free text.
- [ ] No wording claims protection that the code does not enforce.

## Also, for dependencies

- [ ] `pyproject.toml` and `uv.lock` change together.
