#!/usr/bin/env sh
set -eu
target=$1
baseline=$2
cp "$baseline" "$target"
