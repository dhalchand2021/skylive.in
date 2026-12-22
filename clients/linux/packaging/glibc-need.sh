#!/usr/bin/env bash
# Print the newest glibc symbol version a binary asks for (public #1899).
#
#   clients/linux/packaging/glibc-need.sh BINARY [MAX]
#
# Prints e.g. 2.34. With MAX, exits 1 when the binary needs a newer glibc
# than MAX. Exits 1 when the binary references no versioned glibc symbol.
# It reads `GLIBC_x.y` strings anywhere in the file, so it can over-report
# (a literal in data) but never under-report; an over-report fails the build
# instead of shipping a client that does not start.
set -euo pipefail

bin=${1:?usage: glibc-need.sh BINARY [MAX]}
max=${2:-}
by_version() { sort -t. -k1,1n -k2,2n; }

need=$({ grep -aoE 'GLIBC_[0-9]+\.[0-9]+' "$bin" || true; } | sed 's/^GLIBC_//' | sort -u | by_version | tail -n1)
if [ -z "$need" ]; then
  echo "no versioned glibc symbols found in $bin" >&2
  exit 1
fi
if [ -n "$max" ] && [ "$(printf '%s\n%s\n' "$need" "$max" | by_version | tail -n1)" != "$max" ]; then
  echo "$bin needs glibc $need, newer than the supported $max; build on an older system" >&2
  exit 1
fi
echo "$need"
