#!/usr/bin/env bash
# Run in tools/airsign-bot after locked sync in both projects.
set -euo pipefail
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
uv build --wheel --no-build-isolation --out-dir "$tmp"
(cd ../.. && uv build --wheel --no-build-isolation --out-dir "$tmp/product")
python -I - "$tmp"/product/*.whl <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as wheel:
    if any("airsign_bot" in path or "airsign-bot" in path for path in wheel.namelist()):
        raise SystemExit("Unexpected bot files in product wheel")
PY
export UV_PROJECT_ENVIRONMENT="$tmp/runtime"
uv sync --locked --no-dev --no-install-project
uv pip install --python "$tmp/runtime/bin/python" --no-deps "$tmp"/*.whl
uv pip check --python "$tmp/runtime/bin/python"
cd "$tmp"
runtime/bin/airsign-bot doctor --json
runtime/bin/python -I - <<'PY'
from importlib.util import find_spec

if find_spec("airsign") or find_spec("pytest"):
    raise SystemExit("Unexpected product or test dependency in bot wheel")
PY
