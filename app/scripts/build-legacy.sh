#!/bin/sh
# Build the Freefall binaries with swiftc directly, for Macs whose Command
# Line Tools have Swift 5.8 or 5.9 (macOS 13). `swift build` there stops with
# "unable to lookup item 'PlatformPath'" before it compiles anything, and the
# main Package.swift needs Swift 6. Prints the folder with the binaries.
#
#   scripts/build-legacy.sh [release|debug]
set -eu
cd "$(dirname "$0")/.."
CONFIG="${1:-release}"
ARCH="$(uname -m)"
OUT="$(pwd)/.build/legacy/$CONFIG"
mkdir -p "$OUT"
if [ "$CONFIG" = debug ]; then OPT="-Onone -g"; else OPT="-O"; fi
SDK="$(xcrun --sdk macosx --show-sdk-path)"
# Sources go through xargs -0: the folder holding this clone may have spaces in its path.
sources() { find "Sources/$1" -name '*.swift' -print0; }

lib() {
  echo "    $1" >&2
  sources "$1" | xargs -0 sh -c 'out="$1"; name="$2"; sdk="$3"; arch="$4"; opt="$5"; shift 5
    exec swiftc -sdk "$sdk" -target "$arch-apple-macos13.3" -swift-version 5 $opt -I "$out" -L "$out" \
      -module-name "$name" -parse-as-library -emit-module -emit-module-path "$out/$name.swiftmodule" \
      -emit-library -static -o "$out/lib$name.a" "$@"' sh "$OUT" "$1" "$SDK" "$ARCH" "$OPT" >&2
}
exe() {
  name="$1"; shift
  echo "    $name" >&2
  module="$(echo "$name" | tr - _)"
  sources "$name" | xargs -0 sh -c 'out="$1"; name="$2"; module="$3"; sdk="$4"; arch="$5"; opt="$6"; libs="$7"; shift 7
    exec swiftc -sdk "$sdk" -target "$arch-apple-macos13.3" -swift-version 5 $opt -I "$out" -L "$out" \
      -module-name "$module" -o "$out/$name" "$@" $libs' sh "$OUT" "$name" "$module" "$SDK" "$ARCH" "$OPT" "$*" >&2
}

lib FreefallCore
lib FreefallClient
exe FreefallApp -lFreefallClient -lFreefallCore
exe freefall-client -lFreefallClient -lFreefallCore
exe FixtureApp
echo "$OUT"
