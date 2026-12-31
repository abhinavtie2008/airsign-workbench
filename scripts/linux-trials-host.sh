#!/usr/bin/env bash
# Run on a disposable Linux runner after loading the airsign-trials profile.
set -euo pipefail

root=$(mktemp -d "$RUNNER_TEMP/debian.XXXXXXXX")
mkdir "$RUNNER_TEMP/out"
container=$(docker create -e CLAUDE_VERSION -e UV_VERSION \
  -v "$GITHUB_WORKSPACE:/src:ro" "$IMAGE" bash /src/scripts/linux-trials.sh --prepare)
trap 'docker rm -f "$container" >/dev/null' EXIT
docker start -a "$container"
[[ $(docker inspect --format '{{.State.ExitCode}}' "$container") == 0 ]]

# Docker masks parts of procfs. Nested bubblewrap needs a fresh procfs for
# --disable-userns and --proc. Export only the prepared Debian filesystem.
docker export "$container" | tar -x -C "$root" --no-same-owner --exclude=dev
mkdir -p "$root"/{dev,proc,tmp,out}
aa-exec -p airsign-trials -- bwrap \
  --unshare-user --uid 1000 --gid 1000 --unshare-pid --unshare-ipc --unshare-uts \
  --unshare-net --cap-drop ALL --die-with-parent --new-session --clearenv \
  --ro-bind "$root" / --bind "$root/home/trials" /home/trials \
  --bind "$RUNNER_TEMP/out" /out --tmpfs /tmp --dev /dev --proc /proc \
  --setenv HOME /home/trials --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 \
  --chdir /home/trials/repo -- /bin/bash scripts/linux-trials.sh --run
