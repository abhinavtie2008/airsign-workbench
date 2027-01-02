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
from email.parser import BytesParser

with zipfile.ZipFile(sys.argv[1]) as wheel:
    if any("airsign_bot" in path or "airsign-bot" in path for path in wheel.namelist()):
        raise SystemExit("Unexpected bot files in product wheel")
    metadata, = [p for p in wheel.namelist() if p.endswith(".dist-info/METADATA")]
    for dep in BytesParser().parsebytes(wheel.read(metadata)).get_all("Requires-Dist", []):
        if dep.lower().startswith(("mcp", "airsign-bot", "airsign_bot")):
            raise SystemExit("Unexpected bot dependency in product wheel")
PY
export UV_PROJECT_ENVIRONMENT="$tmp/runtime"
uv sync --locked --no-dev --no-install-project
uv pip install --python "$tmp/runtime/bin/python" --no-deps "$tmp"/*.whl
uv pip check --python "$tmp/runtime/bin/python"
cd "$tmp"
env -i HOME="$tmp" PATH="$tmp/runtime/bin" runtime/bin/airsign-bot doctor --json
env -i HOME="$tmp" PATH="$tmp/runtime/bin" runtime/bin/airsign-bot policy explain
runtime/bin/python -I - <<'PY'
from importlib.util import find_spec

from airsign_bot import dashboard, recovery, stdio, telemetry

if find_spec("airsign") or find_spec("pytest"):
    raise SystemExit("Unexpected product or test dependency in bot wheel")
PY
