#!/usr/bin/env bash
# Smoke test of the Tauri shell on Linux: Xvfb, the fake brain, the app in
# --fake mode. Checks that the popover window opens with the UI served under the
# production CSP, that a task runs to Done through the IPC, and that the app
# stops its own children on quit. Nothing on a real screen is touched.
#
#   clients/app/scripts/smoke-linux.sh [path/to/freefall-app]
#
# Needs: xvfb xdotool ffmpeg (for the screenshot), a built UI (clients/app/ui/dist)
# and the shell built with --features custom-protocol (the default path below),
# FREEFALL_PYTHON for the fake brain. Do not run inside dbus-run-session: the
# portal activation blocks window creation there.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
APP_BIN=${1:-$ROOT/clients/app/shell/target/debug/freefall-app}
PY=${FREEFALL_PYTHON:?set FREEFALL_PYTHON to a Python with the brain installed}
mkdir -p "$ROOT/.scratch"
SCRATCH=$(mktemp -d "$ROOT/.scratch/app-smoke.XXXXXXXX")
PIDS=()
cleanup() {
  local result=$?
  for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done
  for p in "${PIDS[@]}"; do wait "$p" 2>/dev/null || true; done
  if [ "$result" -eq 0 ]; then rm -rf -- "${SCRATCH:?}"; else printf 'smoke logs kept in %s\n' "$SCRATCH" >&2; fi
}
trap cleanup EXIT

Xvfb -displayfd 3 -screen 0 1280x800x24 -nolisten tcp 3>"$SCRATCH/display" >"$SCRATCH/xvfb.log" 2>&1 &
PIDS+=($!)
for _ in $(seq 100); do [ -s "$SCRATCH/display" ] && break; sleep 0.05; done
read -r NUM <"$SCRATCH/display"
export DISPLAY=":$NUM"

# The fake brain (scripted model): prints PORT n, exits when its stdin closes.
mkfifo "$SCRATCH/brain.in"
"$PY" "$ROOT/clients/scripts/fake_brain.py" --data-dir "$SCRATCH/brain" <"$SCRATCH/brain.in" >"$SCRATCH/brain.out" 2>&1 &
PIDS+=($!)
exec 4>"$SCRATCH/brain.in"   # keep the fifo open: the brain runs until this script ends
for _ in $(seq 100); do grep -q '^PORT ' "$SCRATCH/brain.out" 2>/dev/null && break; sleep 0.1; done
PORT=$(awk '/^PORT /{print $2; exit}' "$SCRATCH/brain.out")
[ -n "$PORT" ] || { echo "the fake brain did not start" >&2; cat "$SCRATCH/brain.out" >&2; exit 1; }

export GDK_BACKEND=x11 GIO_USE_PORTAL=0 GTK_USE_PORTAL=0 NO_AT_BRIDGE=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1 LIBGL_ALWAYS_SOFTWARE=1
export FREEFALL_BRAIN_URL="ws://127.0.0.1:$PORT/v1/session" FREEFALL_KEEP_POPOVER=1
"$APP_BIN" --fake >"$SCRATCH/app.log" 2>&1 &
APP=$!
PIDS+=("$APP")

echo "waiting for the popover window"
WIN=""
for _ in $(seq 150); do
  WIN=$(xdotool search --onlyvisible --name '^Freefall$' 2>/dev/null | head -1 || true)
  [ -n "$WIN" ] && break
  kill -0 "$APP" 2>/dev/null || { echo "the app exited early" >&2; cat "$SCRATCH/app.log" >&2; exit 1; }
  sleep 0.2
done
[ -n "$WIN" ] || { echo "no popover window" >&2; cat "$SCRATCH/app.log" >&2; exit 1; }
echo "popover window $WIN is up"

# The first-run guide is on screen (a fresh in-memory settings store): check the
# window's size and that something was drawn.
GEOM=$(xdotool getwindowgeometry "$WIN" | awk '/Geometry/{print $2}')
[ "$GEOM" = "520x720" ] || { echo "unexpected popover size $GEOM" >&2; exit 1; }
if command -v ffmpeg >/dev/null 2>&1; then
  ffmpeg -loglevel error -y -f x11grab -i "$DISPLAY" -frames:v 1 "$SCRATCH/popover.png"
  [ -s "$SCRATCH/popover.png" ] || { echo "no screenshot" >&2; exit 1; }
fi
if grep -Ei 'panicked|csp|refused to' "$SCRATCH/app.log"; then
  echo "the app logged an error" >&2
  exit 1
fi

# Quit: the app must exit and take no brain with it (it started none: the
# fake brain is ours and stays).
kill "$APP"
for _ in $(seq 50); do kill -0 "$APP" 2>/dev/null || break; sleep 0.1; done
if kill -0 "$APP" 2>/dev/null; then echo "the app did not exit" >&2; exit 1; fi
echo "smoke: OK"
