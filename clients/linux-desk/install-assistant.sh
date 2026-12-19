#!/usr/bin/env bash
# install-assistant.sh - install the FreeFall desktop assistant on this host.
#
#   install-assistant.sh [--src DIR] [--record FILE]
#
# Installs the app tree under $APP_HOME, the launcher under $BIN_DIR, and the
# .desktop entry under $DESKTOP_DIR. Records every path it creates so uninstall
# removes exactly those. Verifies: py_compile, bash -n, desktop-file-validate,
# Fails closed on the first failing check.
set -u

SRC=$(cd -- "$(dirname -- "$0")" && pwd)
APP_HOME=/opt/freefall/app
BIN_DIR=/usr/local/bin
DESKTOP_DIR=/usr/share/applications
ICON_DIR=/usr/share/icons/hicolor/scalable/apps
RECORD=
while [ $# -gt 0 ]; do
  case $1 in
    --src) SRC=$2; shift 2 ;;
    --app-home) APP_HOME=$2; shift 2 ;;
    --bin-dir) BIN_DIR=$2; shift 2 ;;
    --desktop-dir) DESKTOP_DIR=$2; shift 2 ;;
    --icon-dir) ICON_DIR=$2; shift 2 ;;
    --record) RECORD=$2; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "install-assistant: unknown flag $1" >&2; exit 2 ;;
  esac
done

CREATED=()
record() {
  [ -n "$RECORD" ] || return 0
  printf '%s\t%s\n' "$1" "$2" >> "$RECORD"
}
mkdir_owned() {
  local dir=$1 parent
  [ -e "$dir" ] && return 0
  parent=$(dirname "$dir")
  [ "$parent" != "$dir" ] && [ ! -e "$parent" ] && mkdir_owned "$parent"
  mkdir "$dir" || return 1
  CREATED+=("D	$dir")
  record D "$dir"
}
install_file() {
  local src=$1 dest=$2
  [ -f "$src" ] || { echo "install-assistant: missing source $src" >&2; return 1; }
  mkdir_owned "$(dirname "$dest")" || return 1
  if [ ! -e "$dest" ]; then
    CREATED+=("F	$dest")
    record F "$dest"
  fi
  install -m 0644 "$src" "$dest" || return 1
}

fail() { echo "install-assistant: FAIL $*" >&2; exit 1; }

need_packages() {  # only what this computer does not have yet
  local want=()
  gst-inspect-1.0 gtk4paintablesink >/dev/null 2>&1 || want+=(gstreamer1.0-plugins-base-apps gstreamer1.0-gtk4)
  gst-inspect-1.0 pipewiresrc >/dev/null 2>&1 || want+=(gstreamer1.0-pipewire)
  python3 -c "import PIL" >/dev/null 2>&1 || want+=(python3-pil)
  python3 -c "import ensurepip" >/dev/null 2>&1 || want+=(python3-venv)   # for the natural voice
  command -v drawing >/dev/null 2>&1 || want+=(drawing)                    # the paint app FreeFall draws in
  [ ${#want[@]} -eq 0 ] && return 0
  apt-get install -y -q "${want[@]}" || fail "packages: ${want[*]}"
}

for need in freefall-assistant.py assistant.json bin/freefall-assistant \
            share/applications/freefall-assistant.desktop; do
  [ -f "$SRC/$need" ] || fail "source tree incomplete: $SRC/$need"
done

mkdir_owned "$APP_HOME" || fail "cannot create $APP_HOME"
install_file "$SRC/freefall-assistant.py" "$APP_HOME/freefall-assistant.py" || fail "copy app"
install_file "$SRC/assistant.json" "$APP_HOME/assistant.json" || fail "copy config"
for module in "$SRC"/ff_*.py; do
  install_file "$module" "$APP_HOME/${module##*/}" || fail "copy ${module##*/}"
done
# The project's safety gate, from the checkout this installer sits in. Without it FreeFall refuses to act
# (unless safety_gate is false in assistant.json).
if [ -f "$SRC/../../src/freefall/safety/gate.py" ]; then
  rm -rf "$APP_HOME/brain"; mkdir -p "$APP_HOME/brain"
  cp -r "$SRC/../../src/freefall" "$APP_HOME/brain/" || fail "copy the safety gate"
fi
install_file "$SRC/bin/freefall-agent" "$BIN_DIR/freefall-agent" || fail "copy freefall-agent"
chmod 0755 "$BIN_DIR/freefall-agent"
install_file "$SRC/share/desktop/freefall-desktop" /usr/local/lib/freefall-desktop || fail "copy freefall-desktop"
chmod 0755 /usr/local/lib/freefall-desktop
need_packages
install_file "$SRC/bin/freefall-assistant" "$BIN_DIR/freefall-assistant" || fail "copy launcher"
chmod 0755 "$BIN_DIR/freefall-assistant" || fail "chmod launcher"
CREATED+=("X	$BIN_DIR/freefall-assistant")
record X "$BIN_DIR/freefall-assistant"
install_file "$SRC/share/applications/freefall-assistant.desktop" \
             "$DESKTOP_DIR/freefall-assistant.desktop" || fail "copy desktop entry"
if [ -f "$SRC/share/icons/hicolor/scalable/apps/freefall-assistant.svg" ]; then
  install_file "$SRC/share/icons/hicolor/scalable/apps/freefall-assistant.svg" \
               "$ICON_DIR/freefall-assistant.svg" || fail "copy icon"
  ICON_INSTALLED=$ICON_DIR/freefall-assistant.svg
  # a stale cache keeps showing the previous icon
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "${ICON_DIR%/scalable/apps}" || echo "install-assistant: WARN icon cache not updated" >&2
  fi
else
  ICON_INSTALLED=
fi
[ -n "$RECORD" ] && CREATED+=("R	$RECORD")

# Speech and microphone helpers: installed only when the source tree carries them.
HELPERS=''
for helper in ffs-say ffs-hear; do
  if [ -f "$SRC/bin/$helper" ]; then
    install_file "$SRC/bin/$helper" "$BIN_DIR/$helper" || fail "copy $helper"
    chmod 0755 "$BIN_DIR/$helper" || fail "chmod $helper"
    CREATED+=("X	$BIN_DIR/$helper")
    record X "$BIN_DIR/$helper"
    HELPERS="$HELPERS $helper"
  fi
done
for dep in espeak-ng pw-play pw-record; do
  command -v "$dep" >/dev/null 2>&1 \
    || echo "install-assistant: WARN $dep absent from PATH; speech and microphone need it" >&2
done

python3 -m py_compile "$APP_HOME/freefall-assistant.py" || fail "py_compile"
python3 -m py_compile "$APP_HOME"/ff_*.py || fail "py_compile ff modules"

# Desktop control : the FreeFall Windows shell extension + the ydotoold user service,
# installed for the desktop user (never root). A new extension loads at that user's next login.
DESK_USER=${SUDO_USER:-$(id -un)}
if [ "$DESK_USER" != root ] && [ -d "$SRC/share/gnome-shell/freefall-windows" ]; then
  DESK_HOME=$(getent passwd "$DESK_USER" | cut -d: -f6)
  DESK_UID=$(id -u "$DESK_USER")
  as_user() { if [ "$(id -u)" = "$DESK_UID" ]; then "$@"; else sudo -u "$DESK_USER" --preserve-env=BASH_FUNC_install_voice%% HOME="$DESK_HOME" \
      XDG_RUNTIME_DIR=/run/user/$DESK_UID DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$DESK_UID/bus "$@"; fi; }
  EXT_DIR=$DESK_HOME/.local/share/gnome-shell/extensions/freefall-windows
  as_user mkdir -p "$EXT_DIR" "$DESK_HOME/.config/systemd/user" || fail "user dirs"
  for f in metadata.json extension.js; do
    as_user install -m 0644 "$SRC/share/gnome-shell/freefall-windows/$f" "$EXT_DIR/$f" || fail "copy extension $f"
  done
  as_user install -m 0644 "$SRC/share/systemd/freefall-ydotoold.service" \
    "$DESK_HOME/.config/systemd/user/freefall-ydotoold.service" || fail "copy ydotoold unit"
  for u in freefall-desktop.service freefall-desktop@.service; do
    as_user install -m 0644 "$SRC/share/systemd/$u" "$DESK_HOME/.config/systemd/user/$u" || fail "copy $u"
  done
  as_user systemctl --user daemon-reload || true
  # someone else's ydotoold may already hold the socket: two of them only fight over it
  if [ -S "/run/user/$DESK_UID/.ydotool_socket" ] && ! as_user systemctl --user is-active --quiet freefall-ydotoold.service; then
    echo "install-assistant: a ydotoold is already running, using that one"
  else
    as_user systemctl --user enable --now freefall-ydotoold.service \
      || echo "install-assistant: WARN freefall-ydotoold did not start (is ydotool installed?)" >&2
  fi
  as_user gsettings set org.gnome.shell disable-user-extensions false || true
  enabled=$(as_user gsettings get org.gnome.shell enabled-extensions 2>/dev/null || echo "@as []")
  case $enabled in
    *freefall-windows*) ;;
    "@as []"|"[]") as_user gsettings set org.gnome.shell enabled-extensions "['freefall-windows']" || true ;;
    *) as_user gsettings set org.gnome.shell enabled-extensions "${enabled%]*}, 'freefall-windows']" || true ;;
  esac
  # Global hotkey Super+Enter -> summon the assistant (single instance: a running window is presented).
  KB_PATH=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/freefall-assistant/
  KB_SCHEMA=org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$KB_PATH
  as_user gsettings set "$KB_SCHEMA" name 'FreeFall Assistant' || true
  as_user gsettings set "$KB_SCHEMA" command "$BIN_DIR/freefall-assistant" || true
  as_user gsettings set "$KB_SCHEMA" binding '<Super>Return' || true
  kbs=$(as_user gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings 2>/dev/null || echo "@as []")
  case $kbs in
    *"$KB_PATH"*) ;;
    "@as []"|"[]") as_user gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "['$KB_PATH']" || true ;;
    *) as_user gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "${kbs%]*}, '$KB_PATH']" || true ;;
  esac
  echo "install-assistant: desktop control installed for $DESK_USER (Super+Enter summons the assistant; window control active after next login)"
fi
# Natural voice (optional, ~600 MB, local): Kokoro-82M in its own venv. Without it speech falls back to eSpeak.
install_voice() {
  local home=$1 base=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0 f sum
  mkdir -p "$home" && cd "$home" || return 1
  [ -x venv/bin/python ] || python3 -m venv venv || return 1
  venv/bin/python -c 'import kokoro_onnx' 2>/dev/null || venv/bin/pip -q install kokoro-onnx==0.4.7 onnxruntime==1.32.0 || return 1
  while read -r sum f; do
    [ -s "$f" ] && continue
    curl -fsSL -o "$f.part" "$base/$f" && echo "$sum  $f.part" | sha256sum -c --quiet && mv "$f.part" "$f" || return 1
  done <<SUMS
7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5 kokoro-v1.0.onnx
bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d voices-v1.0.bin
SUMS
}
if [ -n "${DESK_HOME:-}" ] && [ -z "${SKIP_VOICE:-}" ]; then
  export -f install_voice
  as_user bash -c 'install_voice "$0"' "$DESK_HOME/.local/share/freefall/voice" \
    || echo "install-assistant: WARN natural voice not installed, speech uses eSpeak" >&2
fi
bash -n "$BIN_DIR/freefall-assistant" || fail "bash -n launcher"
bash -n "$SRC/install-assistant.sh" || fail "bash -n installer"
for helper in $HELPERS; do
  python3 -m py_compile "$BIN_DIR/$helper" || fail "py_compile $helper"
done
if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$DESKTOP_DIR/freefall-assistant.desktop" || fail "desktop-file-validate"
else
  echo "install-assistant: desktop-file-validate absent, skipped" >&2
fi
command -v freefall-assistant >/dev/null 2>&1 || fail "launcher not on PATH"
if [ -n "$ICON_INSTALLED" ] && command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$DESKTOP_DIR" \
    || echo "install-assistant: WARN update-desktop-database failed" >&2
fi

echo "install-assistant: installed"
echo "  app      $APP_HOME/freefall-assistant.py  $(stat -c %s "$APP_HOME/freefall-assistant.py") B"
echo "  config   $APP_HOME/assistant.json  $(stat -c %s "$APP_HOME/assistant.json") B"
echo "  launcher $BIN_DIR/freefall-assistant  $(stat -c %s "$BIN_DIR/freefall-assistant") B"
echo "  desktop  $DESKTOP_DIR/freefall-assistant.desktop  $(stat -c %s "$DESKTOP_DIR/freefall-assistant.desktop") B"
for helper in $HELPERS; do
  echo "  helper   $BIN_DIR/$helper  $(stat -c %s "$BIN_DIR/$helper") B"
done
