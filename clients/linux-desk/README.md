# Linux desk: watch Freefall work on its own desktop

A small, see-through GNOME window that floats above your other windows. You
type or talk to it, and the agent does the job on **a desktop of its own**. You
see that desktop live inside the window, as picture in picture. Your pointer,
keyboard focus and windows are never touched, so you keep working while it
works. Click into the picture at any time and you are driving: the agent stops.

![The window: the agent's desktop live on top, a question it needs a yes for, and the input field](screenshot.png)

It is a GTK 4 app in Python for GNOME on Wayland, and it runs next to the Rust
Linux client in `../linux`, which it does not replace or change. The Rust client
acts on your real desktop through portals; this one starts a second, headless
GNOME Shell and acts only there.

```
 your desktop                          the agent's desktop (headless GNOME Shell)
+--------------------------+          +---------------------------+
| your windows             |  video   | apps, files, a browser    |
|        +---------------+ | <------- | signed in where you say   |
|        | live picture  | | PipeWire |                           |
|        | chat, input   | | -------> | pointer and keyboard      |
+--------+---------------+-+  D-Bus   +---------------------------+
                  ^                               ^
                  |  freefall-agent (MCP or command line): other agents
```

## Install

Needs GNOME on Wayland (built and tested on GNOME 50; the extension declares 46
to 50), Python 3.11 or later, GTK 4, PipeWire, Chrome for websites, and a
vision model behind an OpenAI-compatible endpoint (vLLM, Ollama, LM Studio,
llama.cpp or a hosted one).

```
cd clients/linux-desk
$EDITOR assistant.json          # chat_url and chat_model
sudo ./install-assistant.sh     # SKIP_VOICE=1 leaves out the voice, about 600 MB
```

Log out and in once, so GNOME loads the window extension. Then start **FreeFall
Assistant** from the app grid or press Super+Enter.

The default endpoint is loopback. Screenshots go only to the `chat_url` you set:
there is no telemetry and no second service.

Your requests and what was done are logged in
`~/.local/state/freefall/assistant.jsonl`, readable only by you and capped at
about 4 MB. That includes text you asked it to type, so do not dictate passwords.

## What is in the folder

| File | Job |
|---|---|
| `freefall-assistant.py` | the window: chat, voice, live picture, tool choice |
| `ff_agent.py` | the loop: screenshot, decide, act, look again |
| `ff_llm.py` | talks to the model; an answer can be broken off the moment you speak or press stop |
| `ff_gate.py` | puts `freefall.safety.SafetyGate` in front of every action |
| `ff_vdesk.py` | starts the second desktop, streams it, maps clicks from the picture |
| `ff_desktop.py` | window list, focus, pointer and keys over D-Bus |
| `ff_chrome.py` | the agent's own Chrome profile |
| `ff_mcp.py` | `freefall-agent`: the connection for other agents |
| `ff_desks.py` | which agent has which desktop: leases held by a kernel lock |
| `ff_voice.py`, `bin/ffs-say`, `bin/ffs-hear` | local speech out (Kokoro, else eSpeak) and microphone in |
| `share/gnome-shell/freefall-windows` | the GNOME extension: Wayland gives normal apps no window list or input |

## While it works

You can type or speak at any time. What you say steers the running job ("make it
blue instead"), a question is answered, and "stop" ends it at once. There is no
step limit: a job ends when it is finished, when you stop it, or when the agent
sees that it is going in circles and says so.

Before each decision the model gets a screenshot and, with `"video": true` (the
default), a short clip of what happened since the last one, so it can read a
message that came and went. Set it to false for a model that takes no video.
`"thinking": true` lets a thinking model think longer when it is stuck.

## Website logins

The agent's Chrome is a separate profile. Sign in to a site once in the picture
and it stays signed in there.

If you would rather not sign in again, set `"copy_logins": true` in
`assistant.json`. It is off by default, because it gives the agent every site
you are signed in to. When on, each start copies newer website cookies from your
Chrome, and the first start also copies site storage and the saved passwords of
that profile. Both profiles stay on this computer, readable only by you, and
Chrome encrypts cookies and passwords with the key in your own keyring.

Never copied: browsing history, saved payment cards, Chrome sync, and Google
cookies. Google ends a session it sees in two browsers at once, so a copy
would sign you out of your own. Sign in to Google once in the picture instead.

The debugging port of that Chrome listens on 127.0.0.1 only. Any program
running as you can use it, the same as it can read your own profile. Do not
install this on an account you share.

## Other agents can use it

`freefall-agent mcp` is an MCP server on stdin and stdout. Over SSH it works
from another computer without opening a port:

```json
{"command": "ssh", "args": ["you@desk", "freefall-agent", "mcp"]}
```

| Tool | Does |
|---|---|
| `freefall_task` | one job in plain words; returns what happened and a picture |
| `freefall_see` | a picture of the desktop |
| `freefall_open` | opens an app or a web page, without the model |
| `freefall_desk` | says which desktop the agent has and who else is at work; `done` gives it back |
| `freefall_logins` | with `copy_logins` on: closes that Chrome and copies your newest sign-ins |

Two more are off until you switch them on, because an agent then acts without
the model in between:

- `"agents_may_click": true` offers `freefall_act`, single clicks and keys. They
  still go through the safety gate.
- `"web_cmd": ["your-tool"]` offers `freefall_web`, which hands its arguments to a
  browser tool of your own, with the debugging port in `FREEFALL_WEB_PORT`.
  **What that tool does in the page is not checked by the safety gate.**

A slow, thinking model plans and checks; the fast vision model does the
clicking.

### Several agents at once

Each connected agent gets a desktop of its own with its first call: its own
headless GNOME Shell, pointer, keyboard, windows and browser profile. They work
side by side and cannot take the keyboard from each other, or from the main
desktop you use in the window.

- **You see all of them.** The window shows a counter such as `2/4`, with arrows
  to go through the desktops. On any of them you can watch, click in and take
  over, type a request, or stop the agent.
- `"agents": 3` under `desk` in `assistant.json` sets how many there may be,
  at least one. A further agent waits up to two minutes for a free one, and is
  then told who has them. A new desktop starts only with 4 GB of memory free,
  and each may use at most 6 GB.
- An agent gives its desktop back with `freefall_desk done`. It is also freed
  when the agent disconnects or crashes, or after `"agent_idle_minutes": 15`
  without a call. A lock in the kernel holds the claim, so a crash never leaves
  one blocked.
- Files are shared: two agents that write the same file overwrite each other.

The same from a shell: `freefall-agent do "make a folder named invoices"`.

## Safety

- **Every click, drag, key and typed text goes through the project's
  `SafetyGate`** before it is injected, with its deny rules, confirm rules and
  risk check. Sending, buying, deleting, credentials and closing windows ask in
  the window. No answer in 60 seconds is a no. A click the model does not name is
  refused, and if the gate is not installed, the client refuses to act. The one
  way around it is the optional `web_cmd` above, which is off.
- With more than eight windows open on its own desktop, it closes the oldest ones
  it opened itself before the next task, without asking. It leaves alone windows
  that were there before, windows opened while you worked in the picture, and
  titles that say "unsaved". If a window asks before closing, it answers with
  Esc and keeps it.
- Opening an app, an existing file or an http(s) address is not asked about: the
  gate checks input, and this is none. A page address can carry text, so a page
  that tricks the model could make it open one. While it works
  on the screen it opens a terminal only if your request mentions one, and it never
  types into it.
- An agent connected over MCP has nobody at the window to ask, so whatever needs
  a yes is not done, and the agent is told so.
- Stop: Esc twice in the window, the stop button, or a click into the picture.
- It acts on its own desktop, but your files are your files: both desktops run
  as you.
- It never types into a terminal. Requests to delete files, wipe drives or shut
  down are refused before a model sees them.
- It says what a tool returned. A reply that claims an action no tool performed
  is caught and sent back once.

### How it differs from the other clients

- It has its own loop and does not speak the brain's protocol yet. Making this
  desktop a backend of the Rust client is the natural next step.
- It acts by default instead of doing a dry run, because it acts only on the
  separate desktop.
- It knows elements by the name the model gives them, not from an accessibility
  table. `ff_gate.py` tracks what was clicked last to know what has the keyboard,
  and treats Return as harmless only in a short list of offline apps (text
  editor, calculator, drawing) and in a browser's address bar after Ctrl+L. A
  model that names a button wrongly can get past the name check.
- Esc twice works while FreeFall's window has the keyboard, not system-wide.
- Icon-only toolbars are its weak spot: without labels the model often picks the
  wrong tool. The second desktop therefore starts the Drawing app with labels on
  and a filled free shape selected.
- The gate cannot see which field has the keyboard, so it asks for some harmless
  Returns too, such as renaming a file.
- Tested on Ubuntu 26.04 with GNOME 50 only.

## Tests

`pytest tests/linux_desk` needs no desktop, network or model: GNOME, the model
and the clock are fakes. The files skip themselves off Linux.
