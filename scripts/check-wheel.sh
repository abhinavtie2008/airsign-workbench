#!/usr/bin/env bash
# Run from the repository root after uv sync --locked.
set -euo pipefail
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT

uv build --wheel --no-build-isolation --out-dir "$scratch"
export UV_PROJECT_ENVIRONMENT="$scratch/runtime"
uv sync --locked --no-dev --no-install-project
uv pip install --python "$scratch/runtime/bin/python" --no-deps "$scratch"/*.whl
uv pip check --python "$scratch/runtime/bin/python"
cp scripts/check_adapter.py "$scratch/"
(
  cd "$scratch"
  runtime/bin/airsign --version
  runtime/bin/airsign doctor --json
  runtime/bin/python -I -m airsign doctor
  runtime/bin/python -I check_adapter.py
  runtime/bin/python -I - <<'PY'
from importlib.util import find_spec

if find_spec("phase0") or find_spec("pytest"):
    raise SystemExit("Unexpected experiment or test dependency in runtime")
PY
)
