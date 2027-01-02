# Compare dependency findings offline

Use the installed bot environment from `tools/airsign-bot`. Save input outside the checkout. Include evidence from one Workbench revision only. Use the JSON objects from the OSV summaries and local pip-audit JSON reports for their corresponding exported lockfiles. The standard CI pip-audit text output is unsuitable as input.

For example, with jq, two OSV summary objects in a JSONL file and the two results from pip-audit's JSON format, run the following from a trusted checkout of the scanned commit.

```sh
set -o pipefail
jq -n --arg sha "$(git rev-parse HEAD)" \
  --slurpfile osv "$HOME/scan/osv.jsonl" \
  --slurpfile root "$HOME/scan/root.json" \
  --slurpfile bot "$HOME/scan/bot.json" \
  '{repository:"abhinavtie2008/airsign-workbench", commit:$sha, osv:$osv,
    pip_audit:{"uv.lock":$root[0],"tools/airsign-bot/uv.lock":$bot[0]}}' |
  .venv/bin/python -m airsign_bot.findings
```

Supply an empty array for missing OSV data or omit missing lockfile keys from the pip_audit object. Missing inventories, skipped packages, redacted entries and truncated OSV summaries mark the comparison partial. Check the source reports. Exact advisory IDs, normalized Python package names, versions and lockfile paths must match to group findings. Alias mapping is outside this comparison.

The module accepts at most 1 MiB of JSON and 2,000 finding rows. It makes no network requests or GitHub changes and excludes raw descriptions. A successful exit means the comparison ran. It cannot authenticate a report, confirm its revision or establish that a build is safe. Review identifiers before sharing.
