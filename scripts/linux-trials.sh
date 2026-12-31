#!/usr/bin/env bash
# Run the Phase 0 sandbox trials. For a disposable Debian 13 x86-64 container
# started as root with nested user namespaces, as .github/workflows/linux-trials.yml does.
# Source is read from /src. The readiness report is written to /out.
set -euo pipefail

if [[ "${1:-}" != "--as-user" ]]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -qq -y --no-install-recommends \
    bubblewrap ca-certificates git libffi8 libseccomp2 nodejs npm \
    openssh-client openssl python3 python3-venv >/dev/null
  # The trials run without root, as they would on a developer machine.
  useradd --create-home trials
  cp -R /src /home/trials/repo
  chown -R trials: /home/trials/repo /out
  exec runuser -u trials -- env HOME=/home/trials \
    CLAUDE_VERSION="$CLAUDE_VERSION" UV_VERSION="$UV_VERSION" \
    bash /home/trials/repo/scripts/linux-trials.sh --as-user
fi

cd /home/trials/repo
python3 -m venv /home/trials/tools
/home/trials/tools/bin/pip install --quiet --disable-pip-version-check "uv==$UV_VERSION"
UV_PYTHON=/usr/bin/python3.13 UV_PYTHON_DOWNLOADS=never \
  /home/trials/tools/bin/uv sync --locked --quiet
npm install --prefix /home/trials/cli --no-audit --no-fund --loglevel=error \
  "@anthropic-ai/claude-code@$CLAUDE_VERSION"
export PATH="/home/trials/cli/node_modules/.bin:$PATH"

status=0
.venv/bin/python -m phase0.readiness || status=$?
cp .airsign/readiness/Readiness.md .airsign/readiness/Readiness.json /out/

# Preserve the first run's verdict. The redacted report already includes
# diagnostics, and replaying a review could change its stdin or timing.
exit "$status"
