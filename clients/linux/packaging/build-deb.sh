#!/usr/bin/env bash
# Build freefall_VERSION_amd64.deb: the AppImage's contents (the Linux client
# plus the brain on a standalone CPython) installed in /opt/freefall, with a
# `freefall` command and a menu entry. Builds only; never uploads or publishes.
#
#   clients/linux/packaging/build-deb.sh [--skip-build] [--no-pipewire]
#
#   --skip-build   package the AppDir the last build-appimage.sh run left
#   --no-pipewire  passed on to build-appimage.sh
#
# Linux x86_64 only. Needs what build-appimage.sh needs, plus dpkg-dev.
# The library dependencies are read from the client binary, so the package
# fits the release it was built on and newer ones.
#
# Output: .scratch/deb/freefall_VERSION_amd64.deb. VERSION is the one in
# pyproject.toml; a commit that is not its release tag adds +gitDATE.COMMIT.
set -euo pipefail
umask 022

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
APPDIR="$ROOT/.scratch/appimage/Freefall.AppDir"
OUT="$ROOT/.scratch/deb"
PKG="$OUT/root"

usage() {
  echo "usage: build-deb.sh [--skip-build] [--no-pipewire]" >&2
  exit 2
}

BUILD=1
BUILD_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --skip-build) BUILD=0 ;;
    --no-pipewire) BUILD_ARGS+=("$arg") ;;
    *) usage ;;
  esac
done
if [ "$BUILD" = 0 ] && [ "${#BUILD_ARGS[@]}" -gt 0 ]; then usage; fi

if [ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]; then
  echo "build-deb.sh runs on Linux x86_64 only" >&2
  exit 2
fi
for tool in dpkg-deb dpkg-shlibdeps; do
  command -v "$tool" >/dev/null || { echo "$tool is missing (apt install dpkg-dev)" >&2; exit 2; }
done

echo "1/5 AppDir"
if [ "$BUILD" = 1 ]; then
  "$ROOT/clients/linux/packaging/build-appimage.sh" ${BUILD_ARGS[@]+"${BUILD_ARGS[@]}"}
elif [ ! -x "$APPDIR/usr/bin/freefall-linux" ]; then
  echo "no AppDir to package; run without --skip-build" >&2
  exit 1
fi

echo "2/5 version"
VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml" | head -n 1)
[ -n "$VERSION" ] || { echo "no version in pyproject.toml" >&2; exit 1; }
if git -C "$ROOT" rev-parse --verify --quiet HEAD >/dev/null; then
  # Archive times: the commit's, not the build's.
  SOURCE_DATE_EPOCH=$(git -C "$ROOT" log -1 --format=%ct)
  export SOURCE_DATE_EPOCH
  DIRTY=$(git -C "$ROOT" status --porcelain --untracked-files=no)
  TAG=$(git -C "$ROOT" tag --points-at HEAD --list "v$VERSION")
  if [ -z "$TAG" ] || [ -n "$DIRTY" ]; then
    VERSION="$VERSION+git$(date -u -d "@$SOURCE_DATE_EPOCH" +%Y%m%d%H%M%S).$(git -C "$ROOT" rev-parse --short=8 HEAD)"
    [ -z "$DIRTY" ] || VERSION="$VERSION.dirty"
  fi
fi
echo "$VERSION"

echo "3/5 package tree"
rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt/freefall" "$PKG/usr/bin" "$PKG/usr/share/applications" \
  "$PKG/usr/share/doc/freefall" "$PKG/usr/share/icons/hicolor/scalable/apps"
cp -a "$APPDIR/AppRun" "$APPDIR/usr" "$APPDIR/python" "$PKG/opt/freefall/"
ln -s /opt/freefall/AppRun "$PKG/usr/bin/freefall"
install -m 0644 "$APPDIR/freefall.desktop" "$PKG/usr/share/applications/freefall.desktop"
install -m 0644 "$APPDIR/freefall.svg" "$PKG/usr/share/icons/hicolor/scalable/apps/freefall.svg"
install -m 0644 "$ROOT/LICENSE" "$PKG/usr/share/doc/freefall/copyright"
# pip wrote the AppDir's path into the first line of its scripts.
while IFS= read -r script; do
  sed -i "1s|$APPDIR|/opt/freefall|" "$script"
done < <(grep -rlIF -e "$APPDIR" "$PKG/opt/freefall/python/bin" || true)
# Users cannot write to /opt, so Python could never cache its bytecode there.
# -B: the compiler's own imports must not leave bytecode with this path in it.
"$PKG/opt/freefall/python/bin/python3" -I -B -m compileall -q --invalidation-mode unchecked-hash \
  -x '/(test|tests|lib2to3)/' -s "$PKG" -p / "$PKG"/opt/freefall/python/lib/python3*
chmod -R u+rwX,go+rX,go-w "$PKG"
LEAKS=$(grep -rlF --binary-files=text -e "$ROOT" "$PKG" || true)
if [ -n "$LEAKS" ]; then
  echo "build machine paths found in:" >&2
  echo "$LEAKS" >&2
  exit 1
fi

echo "4/5 control files"
# dpkg-shlibdeps wants a source package around it.
mkdir -p "$OUT/shlibdeps/debian"
printf 'Source: freefall\n\nPackage: freefall\nArchitecture: amd64\n' >"$OUT/shlibdeps/debian/control"
LIBS=$(cd "$OUT/shlibdeps" && dpkg-shlibdeps -O \
  "$PKG/opt/freefall/usr/bin/freefall-linux" 2>/dev/null | sed -n 's/^shlibs:Depends=//p')
[ -n "$LIBS" ] || { echo "dpkg-shlibdeps found no library packages" >&2; exit 1; }
cat >"$PKG/DEBIAN/control" <<CONTROL
Package: freefall
Version: $VERSION
Architecture: amd64
Maintainer: Freefall contributors <freefall@localhost>
Installed-Size: $(du -sk --apparent-size --exclude=DEBIAN "$PKG" | cut -f1)
Depends: $LIBS
Recommends: at-spi2-core, pipewire, xdg-desktop-portal
Section: utils
Priority: optional
Homepage: https://github.com/walidboulanouar/freefall
Description: open-source computer-use agent (Linux preview)
 Freefall watches the screen and works in your apps with the model you pick.
 Dry-run is the default mode: it plans every click and key and posts nothing.
 .
 The package has its own Python in /opt/freefall.
CONTROL
(cd "$PKG" && find opt usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum) >"$PKG/DEBIAN/md5sums"
chmod 0644 "$PKG/DEBIAN/control" "$PKG/DEBIAN/md5sums"

echo "5/5 package"
DEB="$OUT/freefall_${VERSION}_amd64.deb"
rm -f "$OUT"/freefall_*_amd64.deb
dpkg-deb --root-owner-group -Zxz --build "$PKG" "$DEB"
sha256sum "$DEB"
echo "built $DEB (not published)"
