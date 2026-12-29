#!/bin/sh
# Build dist/setup-stubs.sh: installer/setup-head.sh, a line __PAYLOAD_BELOW__, then the app as a base64 tarball.
#   sh installer/build.sh
# What the app needs to run is deploy/build.sh's list, the same one a release is built from: a new module needs no edit
# here. This adds only what the installer itself uses (the init script and the cron jobs in ops/), README.md and
# .env.example to read, and COMMIT. Tests, data/ and dist/ never ship.
set -eu
cd "$(dirname "$0")/.."
STAGE=$(mktemp -d /tmp/stubs-stage.XXXXXX 2>/dev/null || mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p dist "$STAGE/stubs"

HADEPLOY_OUT="$STAGE/stubs" sh deploy/build.sh
cp -R README.md .env.example ops "$STAGE/stubs/"
mkdir "$STAGE/stubs/deploy"
cp deploy/stubs.initd "$STAGE/stubs/deploy/"  # the installer installs it as /etc/init.d/stubs

# COMMIT, for /healthz and `ha-deploy adopt`: the commit's full SHA, then owner/name of a GitHub origin (else an empty
# line), the same two lines ha-deploy writes into a release. Only when the payload is that commit: outside git (or in a
# directory inside some other repository), or with uncommitted or untracked files, there is no COMMIT, and /healthz
# leaves `commit` out.
SHA=""
if [ -z "$(git rev-parse --show-prefix 2>/dev/null)" ]; then
  SHA=$(git rev-parse --verify -q 'HEAD^{commit}' 2>/dev/null || true)
fi
if [ -z "$SHA" ]; then
  echo "warning: git names no commit for this directory: no COMMIT in the payload, so /healthz will not report a commit" >&2
elif [ -n "$(git status --porcelain)" ]; then
  echo "warning: the tree has uncommitted changes: no COMMIT in the payload, so /healthz will not report a commit" >&2
else
  REPO=$(git config --get remote.origin.url 2>/dev/null | sed -n 's#^.*github\.com[:/]\([^/]*/[^/]*\)$#\1#p' | sed 's/\.git$//' | grep -E '^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$' || true)
  printf '%s\n%s\n' "$SHA" "$REPO" > "$STAGE/stubs/COMMIT"
fi

# Clean cache directories portably (avoid find -exec + which BusyBox find can reject)
find "$STAGE" \( -name __pycache__ -o -name .pytest_cache \) -exec rm -rf {} \; 2>/dev/null || true

# GNU tar can record root as the owner; BusyBox tar has no such options.
TAR_EXTRA=""
if tar --owner=0 --group=0 --help >/dev/null 2>&1; then
  TAR_EXTRA="--owner=0 --group=0"
fi

OUT=dist/setup-stubs.sh
{
  cat installer/setup-head.sh
  echo "__PAYLOAD_BELOW__"
  # shellcheck disable=SC2086  # TAR_EXTRA is empty or two flags: it must word-split
  ( cd "$STAGE" && tar $TAR_EXTRA -czf - stubs ) | base64
} > "$OUT"
chmod +x "$OUT"
sh -n "$OUT"
echo "Built $OUT ($(wc -c < "$OUT" | tr -d ' ') bytes)"
