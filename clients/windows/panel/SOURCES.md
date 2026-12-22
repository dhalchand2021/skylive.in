# Windows desktop credits

## Freefall pull requests

These changes build on the [Freefall MIT license](../../../LICENSE).
The Windows branch combines one full history with selected adaptations.

| Reviewed pull request | Head at review | Reuse in this branch |
|---|---|---|
| [#930](https://github.com/walidboulanouar/freefall/pull/930) · fiodorov9 | `0b1acf5fa9b1ed0304199353ac0f958d6ac0c1a3` | Integrated as the base, retaining the original commits. The Win32 tray, overlays, voice, task flow and packaging served as the starting point. The window now hosts a local WebView2 panel. A fresh authenticated Python child handles each task. |
| [#787](https://github.com/walidboulanouar/freefall/pull/787) · pixel-apprentice | `69ecd6f8ab1950d932a48ff5d67b977259887425` | Adapted the consent flag and runner tests for simulated Drive sessions. Real Drive requires approval in the desktop app for each task. |
| [#826](https://github.com/walidboulanouar/freefall/pull/826) · yeuzixi xiao | `bedea676f9abaa6fca0eaff2719a58a0d3c73ce1` | Adapted model ID validation, including Gemini model paths. Clear any pending key on provider changes. |
| [#1013](https://github.com/walidboulanouar/freefall/pull/1013) · hyy829119/freefall | `2ca239e361853caa7cf887ba8b2e802ba16ce064` | Adapted provider and model presets for the native settings boundary. Freefall supplies its own English panel. |

## Embedded components

[SL UI Library 1.3.1](https://github.com/SLtowl/sl-ui-library/tree/f29d0cfa8c4a604b559c478c33c489be32711341)
by SLtowl. The [MIT license](sl/LICENSE) covers the UI packages and the
[OFL](sl/copy/OFL.txt) covers Instrument Sans. Each directory in `sl/` is a
complete offline export. [SL-SHA256SUMS](SL-SHA256SUMS) records the source
bundle hashes and the license hash.

| Component ID | Export variant | Use |
|---|---|---|
| `matte-buttons-send-message-v11` | `buttons-send-message-v11` | Send a request and reflect acceptance |
| `matte-sound-toggle` | `sound-toggle` | Turn Windows speech on or off |
| `matte-password-input` | `password-input` | Enter and reveal an API key |
| `matte-copy` | `copy` | Copy the current session history |

[build.rs](../build.rs) embeds the vanilla markup, styles, icons, controllers
and one shared font. It removes demo values and page notes and supplies the
initial unchecked speech state. The panel adds task controls and application
behavior in [panel.js](panel.js) and layout rules in [panel.css](panel.css).
The React and Next.js examples remain in the exports for reference. They are
not shipped in the executable.

From this directory, verify the exports with `sha256sum -c SL-SHA256SUMS`.
The optional [panel test](../tests/panel.cjs) writes the rendered component
subtrees when an output directory is passed. Run the SL UI repository's
`node plugins/sl-ui-library/scripts/library.mjs audit <variant> <output>/<variant>.html`
for each variant. The audit checks source markers and icons. Test behavior and
layout separately.
