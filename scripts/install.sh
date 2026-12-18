#!/bin/sh
# Linux: build the Rust client and brain in build/linux (use --debug for development).
# Set FREEFALL_PIPEWIRE=1 for Wayland or 0 for X11 only. Default: auto.
#
#   scripts/install.sh            Python brain + native client (release build)
#   scripts/install.sh --debug    faster debug build of the app
#   scripts/install.sh --brain    only the Python brain
#   scripts/install.sh --open     launch the client when done
#   FREEFALL_SIGNING=adhoc scripts/install.sh
#                                 ad-hoc signature (make app-adhoc)
#
# On macOS the app is signed with a stable identity by default, so macOS keeps its
# permissions when you rebuild (public #831; see app/scripts/bundle.sh for
# which identity, and the build output for how to undo it).
#
# Mac builds need macOS 14+, the Command Line Tools (Swift 6) and Python 3.11+ (or uv,
# which fetches Python for you). Installs pinned dependencies only, into
# .venv inside this folder. Writes one small file that tells the app where
# its brain lives: ~/Library/Application Support/Freefall/brain.json.
# Nothing is installed system-wide and no key is asked for here.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

APP_BUILD=1
OPEN=0
for arg in "$@"; do
  case "$arg" in
    --debug) FREEFALL_CONFIG=debug; export FREEFALL_CONFIG ;;
    --brain) APP_BUILD=0 ;;
    --open) OPEN=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (see --help)"; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$1"; }
fail() { printf '\nerror: %s\n' "$1" >&2; exit 1; }
START=$(date +%s)

OS=$(uname -s)
case "$OS" in
  Linux)
    if [ "$APP_BUILD" = 1 ]; then
      command -v cargo >/dev/null || fail "Install Rust with rustup (https://rustup.rs) and retry."
    fi ;;
  Darwin)
    MACOS_MAJOR=$(sw_vers -productVersion | cut -d. -f1)
    [ "$MACOS_MAJOR" -ge 14 ] || fail "Freefall needs macOS 14 or newer (this Mac has $(sw_vers -productVersion))." ;;
  *) fail "Source installer supports Linux and macOS." ;;
esac

# ---------------------------------------------------------------- Python brain
step "Python brain (.venv)"
VENV="$ROOT/.venv"
UV="$(command -v uv || true)"
pick_python() {
  for name in python3.13 python3.12 python3.11 python3; do
    p="$(command -v "$name" || true)"
    [ -n "$p" ] || continue
    if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}
if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  rm -rf "$VENV"
  if [ -n "$UV" ]; then
    # On-device speech has no wheels for 3.14 yet: prefer 3.12 or 3.13 if one is here.
    "$UV" venv --quiet --no-python-downloads --python ">=3.12,<3.14" "$VENV" 2>/dev/null \
      || "$UV" venv --quiet --python ">=3.11" "$VENV"
  else
    PY="$(pick_python)" || fail "Python 3.11 or newer is missing. Install uv (https://docs.astral.sh/uv/) or Python with venv support."
    "$PY" -m venv "$VENV"
  fi
fi
echo "    $("$VENV/bin/python" --version) at $VENV"
# On-device speech (the local-stt extra, pinned in pyproject.toml) is installed
# here when this Python has its wheels (3.12 or 3.13). Nothing installs Python
# packages later: Settings > Voice only downloads the model files.
TARGET="$ROOT"
if "$VENV/bin/python" -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
  TARGET="$ROOT[local-stt]"
fi
if [ "$OS" = Linux ]; then
  TARGET="$ROOT[voice]"
fi
if [ -n "$UV" ]; then
  "$UV" pip install --quiet --python "$VENV/bin/python" -e "$TARGET"
else
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -e "$TARGET"
fi
"$VENV/bin/python" -m freefall.cli --version >/dev/null || fail "the brain did not import; see the pip output above"
if [ "$OS" = Linux ]; then
  [ "$APP_BUILD" = 1 ] || exit 0
  step "Linux client"
  set -- build --locked --manifest-path clients/Cargo.toml -p freefall-linux --target-dir "$ROOT/clients/target"
  profile=debug
  if [ "${FREEFALL_CONFIG:-release}" != debug ]; then
    profile=release
    set -- "$@" --release
  fi
  case "${FREEFALL_PIPEWIRE:-auto}" in
    auto)
      if [ -n "${WAYLAND_DISPLAY:-}" ] || [ "${XDG_SESSION_TYPE:-}" = wayland ] || pkg-config --exists libpipewire-0.3 2>/dev/null; then
        set -- "$@" --features pipewire
      else
        echo "Building for X11 only. Install PipeWire development headers and clang for Wayland."
      fi ;;
    1) set -- "$@" --features pipewire ;;
    0) ;;
    *) fail "FREEFALL_PIPEWIRE must be auto, 1 or 0" ;;
  esac
  cargo "$@"
  # Reuse AppRun's authenticated loopback startup and signal handling.
  out="$ROOT/build/linux"
  mkdir -p "$out/usr/bin"
  ln -sfn "$VENV" "$out/python"
  install -m 755 "$ROOT/clients/target/$profile/freefall-linux" "$out/usr/bin/freefall-linux"
  mkdir -p "$out/usr/share/freefall"
  install -m 644 clients/linux/packaging/prompt.py "$out/usr/share/freefall/prompt.py"
  install -m 755 clients/linux/packaging/AppRun "$out/freefall"
  ln -sfn "$out/freefall" "$VENV/bin/freefall-linux"
  echo "Ready. Run make demo or make open."
  if [ "$OPEN" = 1 ]; then exec "$out/freefall"; fi
  exit 0
fi

echo "    brain installed (pinned dependencies)"

# Tell the app where its brain is. Paths only, never keys.
SUPPORT="$HOME/Library/Application Support/Freefall"
mkdir -p "$SUPPORT"
"$VENV/bin/python" -c 'import json, sys; json.dump({"python": sys.argv[1], "root": sys.argv[2]}, open(sys.argv[3], "w"), indent=2)' \
  "$VENV/bin/python" "$ROOT" "$SUPPORT/brain.json"
echo "    recorded in $SUPPORT/brain.json"

# ---------------------------------------------------------------- Swift app
if [ "$APP_BUILD" = 1 ]; then
  step "Freefall.app (Swift)"
  command -v swift >/dev/null 2>&1 || fail "Swift is missing. Install the Command Line Tools: xcode-select --install"
  SWIFT_VERSION=$(swift --version 2>/dev/null | sed -n 's/.*Swift version \([0-9]*\)\..*/\1/p' | head -1)
  [ "${SWIFT_VERSION:-0}" -ge 6 ] || fail "Swift 6 or newer is needed (found: $(swift --version 2>&1 | head -1)). Update the Command Line Tools."
  # A source build keeps its permissions across rebuilds unless told otherwise.
  FREEFALL_SIGNING="${FREEFALL_SIGNING:-stable}" "$ROOT/app/scripts/bundle.sh"
fi

# ---------------------------------------------------------------- done
END=$(date +%s)
step "Ready in $((END - START)) s"
if [ "$APP_BUILD" = 1 ]; then
  echo "    open app/build/Freefall.app     the app starts its brain by itself"
fi
echo "    make doctor                     check permissions and keys, with fixes in plain words"
echo "    make brain                      run the brain by hand (for the CLI or another client)"
if [ "$OPEN" = 1 ] && [ "$APP_BUILD" = 1 ]; then
  open "$ROOT/app/build/Freefall.app"
fi
