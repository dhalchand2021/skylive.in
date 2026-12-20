# Issue #1899 — Linux AppImage fails on Ubuntu 22.04.5 – GLIBC 2.39 required

- Upstream: https://github.com/walidboulanouar/freefall/issues/1899
- Status: **triage**

## Verdict

The v0.3.0 AppImage's native client is linked against GLIBC 2.39 and
will not start on Ubuntu 22.04 (GLIBC 2.35): a build-baseline problem -
the release was built on a newer distro than the oldest supported one.

## Response draft

Correct reading: the AppImage bundles the Python brain but the native
client still calls the host glibc, so the build host sets the floor. Two
options: build the release client on an older baseline (Ubuntu 22.04 or
an ASL/RHEL 8 container - a manylinux-style floor), or document 'Ubuntu
24.04+' for the native client with the brain-only path for older
distros. The first is the real fix; a CI job that ldd-checks the binary
against the floor glibc would stop it recurring.
