#!/usr/bin/env bash
# One-command setup for a fresh clone.
set -euo pipefail
cd "$(dirname "$0")/.."

for tool in git uv ssh-keygen openssl; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Missing $tool. See CONTRIBUTING.md for the requirements." >&2
    exit 1
  fi
done

uv sync --locked
echo "Setup complete. Verify with: uv run --locked --offline python scripts/check.py"
