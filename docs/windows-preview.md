# Freefall on Windows

The Windows client is a preview. This page lists what works, what is refused and
why, so a refusal reads as a rule rather than a bug.

## Before a task runs

- **`--private NAME` needs the window to already exist.** It names the executable —
  `--private Notepad` — and it does not launch one. Without a window you get
  `no visible window of an app named "NAME"`, followed by the windows the client
  looked at. With more than one matching window, 0.3.0 takes the topmost visible one;
  a document title or a full path to the executable does not choose between them
  until #1671 lands, so close the extra windows first.
- **Background mode acts only inside that window.** A click whose point falls
  outside it is refused as `off_target_window`; a command that would move the
  foreground is refused as `background_focus`.
- **Consent is asked once per set of recipients.** A later run that adds a provider asks
  again. The client names every hosted service that receives
  your screen, text or audio and sends nothing before you agree. `--yes` accepts on
  the command line; the answer is kept in `~/.freefall/client-consent.json`.

## Refusals you will meet

| Message | What it means | What to do |
|---|---|---|
| `background mode acts on one app: add --private APP` (exit 2) | Background mode with no `--private`; the client stops before it can send anything | Name the window: `--private Notepad` |
| `off_target_window` | A coordinate landed outside the bound window, or on a window covering it | Keep the target **visible, not merely open**: a terminal over it makes every click land on the terminal. Ask for the control by name instead of a position |
| `background_focus` | A step would move the foreground: focusing an element is refused in Background mode whatever window is in front | Ask for a click at a point, or press the control by element; bringing the window forward does not help |
| `shortcuts with modifiers need drive mode` | `ctrl+s` and similar cannot be posted | Ask for the button or menu item instead |
| `drive mode needs the app's consent flow` | Drive mode is not available in the headless client | Use background mode |
| `confirm false … (the focused element is unknown)` | A step types into a control the accessibility layer cannot name, and the CLI has no way to answer the confirmation | Focus the field first, or use the app's own control |

## A result line is not proof the input arrived

A command that reports `ok=true` can still have changed nothing. Background mode
posts window messages, and modern controls, including Notepad's editor, ignore
posted `WM_CHAR`. This is tracked in #214 and #1966.

Until it is fixed, treat `ok=true` as "the client accepted the command". Check the
screen before trusting the result.

## Things that are macOS only

Drawing on screen, the menu-bar app, guide mode's pen, and drive mode's consent
flow. The Windows client is a terminal program: it prints a plan, asks for consent
and acts on the bound window.

## Reporting a Windows problem

Include the exact command, the result lines, and the brain's console output. If the
window matters, say which app and whether it was in front. A screenshot of the
window helps more than a description of it.
