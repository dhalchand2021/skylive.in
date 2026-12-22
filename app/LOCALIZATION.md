# The interface's languages

The Mac app speaks English and Korean. English is the source: every line in
`app/Sources` is written in English and its English text is also the key a
translation is filed under. Nothing else changes for an English user — a line a
language does not translate, a Mac set to any other language, and a build
without the language folders (`swift test`, `--shot`) all get the English line
back, so the English interface is byte for byte what it was.

## Where things are

| File | What it holds |
| --- | --- |
| `app/Resources/ko.lproj/Localizable.strings` | every line of the interface, in Korean |
| `app/Resources/ko.lproj/InfoPlist.strings` | the permission prompts macOS shows |
| `app/Resources/Freefall-Info.plist` | `CFBundleLocalizations` (`en`, `ko`) and the English usage strings, which stay the fallback |
| `app/Sources/FreefallCore/Localization.swift` | `L10n.string` and `L10n.format` |
| `app/scripts/bundle.sh` | copies `Resources/*.lproj` into `Freefall.app/Contents/Resources` |
| `tests/test_app_localization.py` | checks this page's rules on every pull request |

## What localizes itself, and what does not

SwiftUI's `Text("…")`, `Button("…")`, `Label("…")`, `Toggle("…")`,
`Picker("…")`, `LabeledContent("…")`, `.help("…")`, `.accessibilityLabel("…")`
and the rest take a `LocalizedStringKey` when they are given a literal, so they
look themselves up and need no code change. A **`String` value does not**: a
title built in code, an enum word, or a sentence composed in FreefallCore is
drawn as it is. Those go through `L10n`:

```swift
// A whole line, in place, where the text is a plain String.
case .dryRun: return L10n.string("Shows what it would do. Nothing is clicked.")

// A line with values in it: %@ for text, %d for whole numbers, %.1f for a
// fraction. Positional forms (%1$@) let a translation reorder them.
return L10n.format("Shared with %@ when you ask", Disclosure.list(recipients))
```

A string the brain or the model wrote (a task title, a spoken answer, an app
name) is passed through `L10n` at most, which returns it unchanged: it is never
a key.

## Adding a language

1. Copy `app/Resources/ko.lproj` to `app/Resources/<code>.lproj` and translate
   the values. Keep every key, and keep the `%` conversions of each key in its
   value (in any order, with `%1$@`, `%2$d` … to place them).
2. Add the code to `CFBundleLocalizations` in
   `app/Resources/Freefall-Info.plist`, and add its `InfoPlist.strings` for
   every `NS*UsageDescription` key the plist declares.
3. `python3 -m pytest tests/test_app_localization.py` — it fails on a missing
   key, a stray line, a duplicate key, a conversion that a translation lost, and
   a language folder `bundle.sh` would not copy.

## Rules

- English is never translated in the code. Keep the literal in the source; put
  the other language in its `.lproj`. A test that reads a line still reads
  English.
- One key, one meaning. Two places that need different words in another
  language need different English lines.
- Do not translate a value that is also an identity: a provider name
  (`ChatGPT plan`), a mode's `rawValue` (`dry-run`), a protocol label
  (`Listening`). Translate where it is shown instead.
- A sentence assembled from pieces (`why + " " + note`) translates each piece,
  not the join.
