#!/usr/bin/env bash
# Build the Freefall Linux bundles (deb, rpm, AppImage) from the Tauri shell,
# with the brain on a standalone CPython. Builds only; never uploads.
#
#   clients/app/packaging/build-linux.sh [--no-brain] [--bundles deb,rpm,appimage]
#
# Needs the Tauri system libraries (clients/app/README.md), Node 22, cargo (pinned
# toolchain), curl, sha256sum, tar. With --no-brain the bundles hold no Python (the
# app then needs FREEFALL_BRAIN_PYTHON or a brain you start yourself): for a quick
# check of the packaging only. Output: clients/app/packaging/dist/ with SHA256SUMS.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
APP="$ROOT/clients/app"
BUNDLES="deb,rpm,appimage"
BRAIN=1
while [ $# -gt 0 ]; do
  case "$1" in
    --no-brain) BRAIN=0 ;;
    --bundles) BUNDLES="$2"; shift ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
  shift
done

if [ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]; then
  echo "build-linux.sh runs on Linux x86_64 only" >&2
  exit 2
fi

echo "1/4 UI"
(cd "$APP/ui" && npm ci --ignore-scripts && npm run build)

CONFIG=()
if [ "$BRAIN" = 1 ]; then
  echo "2/4 brain"
  "$HERE/stage-brain-linux.sh"
  CONFIG=(--config tauri.bundle.conf.json)
else
  echo "2/4 brain: skipped (--no-brain)"
  rm -rf "${HERE:?}/stage"
fi

echo "3/4 bundles ($BUNDLES)"
# No build machine paths in the binary: the repo, the cargo home and the home
# directory are remapped, as build-appimage.sh does.
CARGO_HOME_DIR=${CARGO_HOME:-$HOME/.cargo}
export RUSTFLAGS="--remap-path-prefix=$HOME=/build-home --remap-path-prefix=$CARGO_HOME_DIR=/cargo --remap-path-prefix=$ROOT=/freefall"
export CARGO_TARGET_DIR="${HERE:?}/out/target"
(cd "$APP/shell" && "$APP/ui/node_modules/.bin/tauri" build "${CONFIG[@]}" --bundles "$BUNDLES" -- --locked)

echo "4/4 SHA256SUMS"
rm -rf "${HERE:?}/dist"
mapfile -t FILES < <(find "$CARGO_TARGET_DIR/release/bundle" -type f \( -name '*.deb' -o -name '*.rpm' -o -name '*.AppImage' \) | sort)
if [ "${#FILES[@]}" -eq 0 ]; then
  echo "no bundle was produced" >&2
  exit 1
fi
python3 "$HERE/sums.py" write "$HERE/dist" "${FILES[@]}"
echo "built (not published): $HERE/dist"
