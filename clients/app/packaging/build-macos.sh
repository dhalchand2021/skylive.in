#!/usr/bin/env bash
# Build Freefall-tauri.dmg from the Tauri shell on macOS: an alternate artefact.
# The Swift app (scripts/build_dmg.sh) stays the primary macOS build. Unsigned,
# not notarized. Builds only; never uploads.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
APP="$ROOT/clients/app"
if [ "$(uname -s)" != "Darwin" ]; then
  echo "build-macos.sh runs on macOS only" >&2
  exit 2
fi
echo "1/4 UI"
(cd "$APP/ui" && npm ci --ignore-scripts && npm run build)
echo "2/4 brain"
"$HERE/stage-brain-macos.sh"
echo "3/4 dmg"
export CARGO_TARGET_DIR="${HERE:?}/out/target"
(cd "$APP/shell" && "$APP/ui/node_modules/.bin/tauri" build --config tauri.bundle.conf.json --bundles dmg -- --locked)
echo "4/4 SHA256SUMS"
rm -rf "${HERE:?}/dist"
mapfile -t FILES < <(find "$CARGO_TARGET_DIR/release/bundle" -type f -name '*.dmg' | sort)
[ "${#FILES[@]}" -gt 0 ] || { echo "no dmg was produced" >&2; exit 1; }
python3 "$HERE/sums.py" write "$HERE/dist" "${FILES[@]}"
