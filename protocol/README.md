# Freefall protocol

`freefall-protocol.v1.json` is the client-brain wire contract as JSON Schema
(draft 2020-12). One WebSocket per session at `ws://127.0.0.1:8765/v1/session`.
Each text frame is one JSON envelope `{type, id, session, ts, data}` and
validates against the schema; binary frames carry media with a 13-byte header
(`x-media`).

## What the file holds

- `$defs/Envelope`: the envelope, the list of event types, and which `data`
  schema each type uses. Brain frames always carry `id`, `session` and `ts`.
- One `$defs` entry per payload, with `x-events` (the event names that use it),
  `x-direction` (`client-to-brain` or `brain-to-client`), `x-swift` (the
  Swift type) and `examples`.
- `x-media`, `x-modes` (`dry-run` is the default), `x-capabilities`,
  `x-client-errors` and `x-observed-via`: the enumerations clients share.
- `x-draw`: drawing on screen (shapes, ink, the answer card): the lines, options,
  limits and user controls. The macOS client implements it; Windows and Linux
  are marked TODO there and do not send the `draw` capability yet.

Unknown fields are rejected (`additionalProperties: false`), so a field added
on one side and not here fails the tests.

## Who checks it

| Implementation | Test |
|---|---|
| Python brain | `tests/test_protocol_spec.py`: the events the brain receives and emits match the spec, emitted keyword fields are known, every frame of a fake dry-run session validates, the media header and modes match |
| Swift client | `tests/test_protocol_spec.py` reads `Protocol.swift` (events, fields, JSON types, what may be null); `ProtocolSpecTests.swift` decodes every example into the Swift types |
| Rust clients | `clients/core/tests/spec.rs`: events, media header, modes, client payload keys, brain examples parse |
| Rust brain | `clients/protocol/tests/spec.rs`: every client example decodes for each of its events, every payload accepts all of its schema's properties and rejects unknown ones |

`make test-protocol` runs all four.

## Changing the protocol

1. Edit the schema first, with an example for any new payload.
2. Update the brain, the Swift client and `clients/protocol/src/` (`lib.rs`
   for the clients, `brain.rs` for what the brain receives).
3. `make test-protocol`. A new optional field keeps v1; removing or renaming a
   field, or changing what a field means, needs v2 at a new path.

## Rules every client keeps

- Dry-run is the default mode: plan every event, post nothing.
- Guide mode never acts: the client itself refuses every input-posting line
  (click, press, type, element lines) in a guide session, whatever the brain sends.
- `session.create.platform` (`macos`, `windows`, `linux`; absent: the brain
  assumes its own OS) tells the brain which keyboard to plan for: ctrl
  shortcuts on Windows and Linux, where `cmd` is the Windows or Super key.
- Full-screen capture is the default; Private mode binds to one app instance
  (pid plus start time) and fails closed (no window, no frame; a foreign frame
  or a reused pid stops capture for good).
- Accessibility reads only the bound target. Secure text fields and everything
  under them are never read or listed. Another app's name never goes to the
  brain (`client.state.frontmost_app` is the target's name or null).
- Esc twice stops everything (`computer.input.nack` with scope `escape`). A client
  that draws clears its drawings on one Esc and says so (`draw.event` cleared).
- Drawings never post input and are never drawn over a password field.
- A client without UI denies every `confirm.request`.
- The brain listens on loopback only unless the user opts into a remote brain.

## Local screen OCR

A client that can read screen text with its OS's own OCR engine (Windows'
`Windows.Media.Ocr` or macOS Vision) and the user turned it on advertises
`ocr` in `session.create`. OCR is local only: no image or text goes to a cloud
OCR service.

- Full-screen sessions (no bound target) send OCR-only element tables:
  every row has `source: "ocr"`, `role: "text"` and the recognised line as
  `title`, with its box in frame pixels. The brain accepts such a table
  without `target_app` only when the session advertised `ocr` and every row is
  OCR.
- Private mode uses accessibility first; when the accessibility table is
  empty the client sends an OCR-only table for the bound app instead.
- OCR text is untrusted screen content, never an app control: the prompt marks
  each row `[ocr]`. `press #N` clicks the centre of the box; `type #N`,
  `focus #N` and drawings that need a field are refused or use the box.
- Password and secure fields are skipped: in Private mode the bound app's
  fields; in full screen the fields of the app instance owning each line's
  centre. Only field frames are read, never a value.
- The optional `set_of_mark` setting (`--set-of-mark` on the command line)
  draws numbered markers for accessibility and OCR elements on the copy of
  the screenshot sent to the model, in the same numbers as the table paired
  with it; the user's screen is never marked.

## Action-level safety and observation binding

The brain's action-level policy and audit live in the brain; every client
keeps the parts it can check.

- Every acting `computer.commands` entry may carry `observation` (frame seq,
  table, URL, focus, geometry, occlusion digests, provenance and digest).
  A client refuses the line with `stale_observation` when a newer frame or a
  different table no longer matches it. The brain refuses the same line before
  posting when the observation changed, and the planner replans from a fresh
  observation.
- `confirm.request` may carry `action_key` and `observation`; `confirm.reply`
  echoes `action_key`. Now/Cancel is bound to the exact action, arguments and
  observed state: it is one-shot, invalidated when the target changed or the
  task resumed. A stale observation or a wrong key denies the action.
- The brain keeps a local, redacted action audit trail
  (`<data_dir>/action-audit.jsonl`): events, policy/budget decisions,
  approval requests and answers, in-flight actions, outcomes and
  reconciliation. After a stop, crash or uncertain outcome an in-flight action
  is reconciled from a fresh observation or by asking the user before it is
  retried; it is never replayed blindly.
- `client.state.url` optionally reports the target page URL for observation
  binding and per-domain policy.
- Clients save the user's clipboard before `copy` or Insert and restore it on
  stop/task end (`copy` puts the brain's PNG on it; Insert types through the
  safety gate).

These controls borrow from NVIDIA NOCA's Five Controls and its agent
architecture and audit guidance: explicit capability rules and budgets, a human
approval bound to the exact call, an observation-bound execution context,
reconciliation of uncertain calls, and a local redacted audit trail.

## Saved routines

A client that owns local routines advertises `routines` in `session.create`.
Wait for `session.created.routines == true` before sending `routines.set`.
That message replaces the named plans in this session only. An empty list
clears them. Registration never starts a task or reads another client's files.

In Private mode, the last `task.updated` for a successful, user-started
planner task can include a `routine` candidate. Offer it for review before
saving. A done status alone is insufficient. Each step names a role and
label, or explicitly returns control to the planner. A search step references
a one-based word in the original request. No element numbers, coordinates,
field values or raw typing commands belong in a routine. A single left click
can become a press on the named element under it. For other gestures the
element, when known, is only a hint for the planner.

The user can type or say `run <name>` in the same target app. An explicit Run
button sets `input.text.append.routine_only` to reject a missing routine
instead of treating the stale name as a new request. A unique,
enabled target in the current table goes through normal safety checks,
confirmation and client acknowledgment. An unresolved step passes the
original request and progress to the configured planner. A denial, a stop
or an uncertain acknowledgment ends the run. Guide never acts. Clients
without this capability keep the ordinary task flow.
