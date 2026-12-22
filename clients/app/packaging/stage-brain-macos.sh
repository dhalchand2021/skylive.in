#!/usr/bin/env bash
# Stage the brain for the Freefall Tauri bundle on macOS: the pinned runtime and
# the hash-locked brain, through scripts/dmg_brain.py (the same helper the Swift
# app's DMG uses), into clients/app/packaging/stage/brain. The Swift app stays
# the primary macOS build; this dmg is an alternate artefact from the Tauri shell.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
STAGE="${HERE:?}/stage"
CACHE="${HERE:?}/out/cache"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "stage-brain-macos.sh runs on macOS only" >&2
  exit 2
fi

rm -rf "${STAGE:?}"
mkdir -p "$STAGE" "$CACHE"
FAKE_APP="${HERE:?}/out/Freefall.app"
rm -rf "${FAKE_APP:?}"
mkdir -p "$FAKE_APP/Contents/Resources"
python3 "$ROOT/scripts/dmg_brain.py" fetch --cache "$CACHE"
python3 "$ROOT/scripts/dmg_brain.py" stage --app "$FAKE_APP" --cache "$CACHE"
mv "$FAKE_APP/Contents/Resources/brain" "$STAGE/brain"
python3 "$ROOT/scripts/dmg_brain.py" leaks --app "$STAGE"
echo "staged $STAGE/brain"
