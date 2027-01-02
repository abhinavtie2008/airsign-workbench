# Compare dependency findings offline

Use the installed bot environment from `tools/airsign-bot`. Save input outside the checkout. Include evidence from one Workbench revision only. Use the JSON objects from the OSV summaries and local pip-audit JSON reports for their corresponding exported lockfiles. The standard CI pip-audit text output is unsuitable as input.

## Generate the inputs

From `tools/airsign-bot` on the revision being audited, use Bash, uv and jq. The following preparation uses the network to query advisories. The comparison itself stays offline. Save only the two JSON summary lines from the matching OSV run in `$HOME/scan/osv.jsonl`. The workflow in #125 produces them. A legacy text log cannot supply those summaries.

```bash
set -euo pipefail
umask 077
mkdir -p "$HOME/scan"
for scope in root bot; do
  project=.
  if [[ "$scope" == root ]]; then project=../..; fi
  file="$HOME/scan/$scope"
  (cd "$project" && uv export --locked --all-groups --no-emit-project --format requirements-txt > "$file.txt")
  status=0
  uvx pip-audit==2.10.1 --disable-pip --require-hashes --aliases --format json -r "$file.txt" > "$file.json" || status=$?
  jq -e '.dependencies | type == "array"' "$file.json" >/dev/null
  if [[ "$status" == 1 ]]; then
    jq -e 'any(.dependencies[]; (.vulns | length) > 0)' "$file.json" >/dev/null
  elif [[ "$status" != 0 ]]; then exit "$status"; fi
done
```

## Compare a single revision

For example, with jq, two OSV summary objects in a JSONL file and the two results from pip-audit's JSON format, run the following from a trusted checkout of the scanned commit.

```sh
set -o pipefail
jq -n --arg sha "$(git rev-parse HEAD)" \
  --slurpfile osv "$HOME/scan/osv.jsonl" \
  --slurpfile root "$HOME/scan/root.json" \
  --slurpfile bot "$HOME/scan/bot.json" \
  '{repository:"abhinavtie2008/airsign-workbench", commit:$sha, osv:$osv,
    pip_audit:{"uv.lock":$root[0],"tools/airsign-bot/uv.lock":$bot[0]}}' |
  .venv/bin/airsign-bot findings
```

Supply an empty array for missing OSV data or omit missing lockfile keys from the pip_audit object. Missing inventories, skipped packages, redacted entries and truncated OSV summaries mark the comparison partial. Check the source reports. Exact IDs and explicit pip-audit aliases are grouped transitively within one normalized package, version and lockfile. The first ID alphabetically is the display ID. Remaining IDs appear under aliases. Unsupported versions such as `1!2.0` are omitted and mark the result partial. The original `python -m airsign_bot.findings` entry point remains available. Use `airsign-bot findings --help` for usage.

The module accepts at most 1 MiB of JSON and 2,000 finding rows. It makes no network requests or GitHub changes and excludes raw descriptions. A successful exit means the comparison ran. It cannot authenticate a report, confirm its revision or establish that a build is safe. Review identifiers before sharing.
