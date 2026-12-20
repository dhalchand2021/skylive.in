# Issue #2112 — [Linux] Background mode cannot type into Chrome web pages: `EditableText.InsertText` is UnknownMethod

- Upstream: https://github.com/walidboulanouar/freefall/issues/2112
- Status: **needs platform**

## Verdict

Linux background `type #N` into Chrome web content fails: the client
types only through `EditableText.InsertText` (atspi_dbus.rs:199-213) and
Chrome does not answer that method on web text fields (the GTK fixture,
which implements EditableText, works). press #N is unaffected. Rust
client fix needs cargo.

## Response draft

Three suggestions in your issue are all right, in order of value:
(1) probe `GetInterfaces` when building the element table and leave
untypeable fields out (or mark them) so the planner never plans a
command that cannot run - that is the fix that stops the task death; (2)
try `EditableText.SetTextContents` first on Chromium - it is the method
Chrome does implement; (3) until then, document the limitation in
clients/README.md. A Linux contributor with cargo can land (1)+(2)
together; the Xephyr + `--force-renderer-accessibility` recipe is the
test environment.
