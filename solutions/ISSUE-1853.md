# Issue #1853 — Linux Wayland (niri): 0.3.0 drops every DMA-BUF frame because it treats maxsize as the buffer size

- Upstream: https://github.com/walidboulanouar/freefall/issues/1853
- Status: **needs platform**

## Verdict

Linux niri/Wayland: PipeWire negotiation now succeeds (0.3.0) but the
first frame times out after 5 s. The reporter traced it: `read_dmabuf` in
`clients/linux/src/pw.rs` refuses buffers larger than `maxsize`, and niri
reports `maxsize` as 1 - so every frame is dropped as 'too large'. Rust
client fix needs cargo, which this environment does not have.

## Response draft

Excellent trace - `maxsize` is a per-plane metadata field niri fills
with a sentinel (1), not an actual byte cap, so comparing `map_len > max`
rejects everything. The fix is to treat `max <= 1` as 'no limit' (or use
the plane's real stride*height when present) in `read_dmabuf`. Please open
the PR with a niri note in the test description; the same path serves
other wlroots compositors, so a regression test with a fake metadata
struct carrying `maxsize=1` would pin it.
