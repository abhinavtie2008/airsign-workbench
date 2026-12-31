#!/usr/bin/env bash
# Prepare Debian in Docker, then run the exported tree as the trials user.
set -euo pipefail

if [[ "${1:-}" == "--prepare" ]]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -qq -y --no-install-recommends \
    bubblewrap ca-certificates git libffi8 libseccomp2 nodejs npm \
    openssh-client openssl python3 python3-venv >/dev/null
  # The trials run without root, as they would on a developer machine.
  useradd --create-home --uid 1000 --user-group trials
  test "$(id -g trials)" = 1000
  cp -R /src /home/trials/repo
  chown -R trials: /home/trials/repo
  exec runuser -u trials -- env HOME=/home/trials \
    CLAUDE_VERSION="$CLAUDE_VERSION" UV_VERSION="$UV_VERSION" \
    bash /home/trials/repo/scripts/linux-trials.sh --as-user
fi

cd /home/trials/repo
if [[ "${1:-}" == "--as-user" ]]; then
  python3 -m venv /home/trials/tools
  /home/trials/tools/bin/pip install --quiet --disable-pip-version-check "uv==$UV_VERSION"
  UV_PYTHON=/usr/bin/python3.13 UV_PYTHON_DOWNLOADS=never \
    /home/trials/tools/bin/uv sync --locked --quiet
  npm install --prefix /home/trials/cli --no-audit --no-fund --loglevel=error \
    "@anthropic-ai/claude-code@$CLAUDE_VERSION"
  exit 0
fi

[[ "${1:-}" == "--run" && "$EUID" == 1000 ]] || exit 2
export PATH="/home/trials/cli/node_modules/.bin:$PATH"

# Fixed startup probe exposes mount errors without logging agent output.
bwrap --unshare-user --unshare-pid --unshare-ipc --unshare-uts \
  --disable-userns --cap-drop ALL --ro-bind /usr /usr --symlink usr/lib /lib \
  --symlink usr/lib64 /lib64 --proc /proc -- /usr/bin/true

.venv/bin/airsign test-fixture

status=0
.venv/bin/python -m phase0.readiness || status=$?
cp .airsign/readiness/Readiness.md .airsign/readiness/Readiness.json /out/

# Preserve the first run's verdict. The redacted report already includes
# diagnostics, and replaying a review could change its stdin or timing.
exit "$status"
