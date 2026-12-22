#!/bin/sh
# Check the app's translations against the strings in the code.
#
#   scripts/l10n.sh            every key the code uses must be in each
#                              Resources/<lang>.lproj/Localizable.strings,
#                              with the same placeholders; unused keys are listed
#   scripts/l10n.sh --keys     print the keys only (one JSON string per line),
#                              to start a new language
#
# The Swift compiler lists every localizable literal (Text("..."),
# String(localized: "..."), LocalizedStringKey) with -emit-localized-strings,
# so no Xcode is needed. It only writes them for files it compiles, so this
# builds from scratch in .build/l10n, apart from the normal build (a few minutes).
set -eu
cd "$(dirname "$0")/.."
OUT="$(pwd)/.build/l10n-strings"
rm -rf "$OUT" .build/l10n
mkdir -p "$OUT"
if ! swift build --product FreefallApp --scratch-path .build/l10n \
  -Xswiftc -emit-localized-strings -Xswiftc -emit-localized-strings-path -Xswiftc "$OUT" >"$OUT.log" 2>&1; then
  cat "$OUT.log" >&2
  exit 1
fi
exec python3 scripts/l10n_check.py "$OUT" "$@"
