#!/usr/bin/env bash
# Run on an x86_64 Linux host with Docker and Freefall's pinned Rust toolchain.
# Build the x86_64 release with glibc 2.34 and recent PipeWire headers. Ubuntu
# 22.04 has glibc 2.35, but its 0.3.48 headers cannot compile the Rust bindings.
set -euo pipefail

root=$(cd "$(dirname "$0")/../../.." && pwd)
out="$root/.scratch/appimage"
mkdir -p "$out"
git -C "$root" archive HEAD | docker run --rm -i --platform linux/amd64 \
  -v "$out:/out" \
  -v "$(rustc --print sysroot):/opt/rust:ro" -w /work/checkout \
  almalinux:9@sha256:02df05719ef287ebd0df0a1eedb9172a00bd70703aed7b25660e426b8e0d6047 \
  bash -ec '
    dnf -y -q --enablerepo=crb install pipewire-devel clang pkgconf-pkg-config binutils file \
      gcc gcc-c++ make tar gzip xz findutils diffutils ca-certificates
    useradd -m freefall-build
    chown freefall-build /work/checkout
    runuser -u freefall-build -- tar -xf -
    runuser -u freefall-build -- env PATH="/opt/rust/bin:$PATH" clients/linux/packaging/build-appimage.sh
    install -m 0755 .scratch/appimage/Freefall-x86_64.AppImage /out/Freefall-x86_64.AppImage
  '

# Start both shipped programs on the reported distribution. With no task, the
# client only connects to its own brain; it needs no display, credentials or FUSE.
docker run --rm --platform linux/amd64 \
  -v "$out/Freefall-x86_64.AppImage:/tmp/Freefall.AppImage:ro" \
  ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f \
  sh -ec '
    apt-get update -qq
    apt-get install -y --no-install-recommends libpipewire-0.3-0
    FREEFALL_PROVIDER=fake:demo /tmp/Freefall.AppImage --appimage-extract-and-run --fake
  '
