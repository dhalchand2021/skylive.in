#!/usr/bin/env bash
# Stage the brain for the Freefall Tauri bundle on Linux x86_64: the pinned
# standalone CPython plus the brain and its pinned dependencies, in
# clients/app/packaging/stage/brain/python (bundled as resources; the app finds
# brain/python/bin/python3 in its resource folder).
#
# The same pins and checks as clients/linux/packaging/build-appimage.sh (steps 3
# to 5): the CPython archive is checked against its SHA-256 before use, the
# brain's dependencies are the exact pins in pyproject.toml, wheels only, and
# the build fails if a path of this machine is in what we ship. Builds only;
# never uploads or publishes.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
STAGE="${HERE:?}/stage"
CACHE="${HERE:?}/out/cache"

if [ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]; then
  echo "stage-brain-linux.sh runs on Linux x86_64 only" >&2
  exit 2
fi

# name|url|sha256 (the same release as build-appimage.sh)
PYTHON="cpython-3.12.16+20261124-x86_64-unknown-linux-gnu-install_only.tar.gz|https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16%2B20261124-x86_64-unknown-linux-gnu-install_only.tar.gz|6774c7f49ee21c1723f7ac91961a5bf9f3ee3ae6e4d82ff58bd358958b546461"

fetch() { # spec -> prints the verified local path
  local name url sum
  IFS='|' read -r name url sum <<<"$1"
  mkdir -p "$CACHE"
  if [ ! -f "$CACHE/$name" ]; then
    curl --fail --location --proto '=https' --silent --show-error -o "$CACHE/$name.part" "$url"
    mv "$CACHE/$name.part" "$CACHE/$name"
  fi
  if ! echo "$sum  $CACHE/$name" | sha256sum --check --status; then
    echo "checksum mismatch for $name; deleting it" >&2
    rm -f "${CACHE:?}/${name:?}"
    exit 1
  fi
  echo "$CACHE/$name"
}

rm -rf "${STAGE:?}"
mkdir -p "$STAGE/brain"

echo "1/3 standalone CPython"
tar -xzf "$(fetch "$PYTHON")" -C "$STAGE/brain"   # extracts python/

echo "2/3 brain and its pinned dependencies (wheels only)"
"$STAGE/brain/python/bin/python3" -I -m pip install --disable-pip-version-check --no-cache-dir --no-compile \
  --only-binary ':all:' --no-binary freefall "$ROOT"
find "$STAGE/brain/python" -name '__pycache__' -type d -prune -exec rm -rf {} +
# pip records where a local project came from (direct_url.json holds the
# checkout's file:// URL). Drop it, and its line in RECORD.
for f in "$STAGE"/brain/python/lib/python3*/site-packages/*.dist-info/direct_url.json; do
  [ -e "$f" ] || continue
  dist=$(dirname "$f")
  rm -f "${f:?}"
  sed -i "\#^$(basename "$dist")/direct_url.json,#d" "$dist/RECORD"
done

echo "3/3 no build machine paths in what we ship"
SITE=$(echo "$STAGE"/brain/python/lib/python3*/site-packages)
LEAKS=$(grep -rlF --binary-files=text -e "$HOME" -e "$ROOT" "$SITE/freefall" "$SITE"/freefall-*.dist-info || true)
if [ -n "$LEAKS" ]; then
  echo "build machine paths found in:" >&2
  echo "$LEAKS" >&2
  exit 1
fi
"$STAGE/brain/python/bin/python3" -I -B -c "import freefall, sys; print('brain', freefall.__name__, sys.version.split()[0])"
echo "staged $STAGE/brain/python"
