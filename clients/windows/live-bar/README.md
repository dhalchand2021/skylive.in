# Live bar for Freefall on Windows

A small glass bar and a visible cursor for the Windows preview of
[Freefall](https://github.com/walidboulanouar/freefall), in the colours of its
macOS app. It runs on top of the installed Freefall 0.3.0 and changes nothing in
Program Files.

![The bar: empty, with a task, working, done, choosing an app, a question, and the cursor's states](docs/bar-dark.png)

## What it adds

- **A bar.** Type or say a task, press Enter. Ctrl+Alt+F opens and hides it. While
  it works, the bar shows the current step and a Stop button; then the result.
- **It stays out of the way.** Drag it anywhere, on any screen. When Freefall is
  about to work under it, it moves to the other screen, or to the other end of
  this one, and comes back after the task.
- **A cursor.** The Drop flies to each target, waits in amber where Freefall has a
  question, and lands with a check mark.
- **Whole screen or one app.** The small pill under the bar says which, and that
  it is sent to OpenAI. Click it to choose.
- **Opening apps directly** on the whole screen, instead of typing in Start.
- **The ChatGPT plan** as the planner on Windows, through your signed-in Codex CLI,
  with a Windows check that nobody else could have replaced the Codex program.

## Needs

- Windows 11, the Freefall 0.3.0 MSI, and Codex CLI signed in with ChatGPT.
- `build.cmd` builds `FreefallLive.exe` with the C# compiler that comes with Windows.

## Safety

- It asks what Freefall asks, with Yes and No buttons, and also before typing into
  a password box, as far as Windows can recognise one. No answer means no.
- What Freefall refuses outright stays refused. Stop ends a task, and so does Esc
  twice, Freefall's own stop.
- One app: Freefall sees only that app, and your mouse stays yours. Whole screen:
  it uses your real mouse and keyboard and sends pictures of your main screen to
  OpenAI.
- The bar ignores clicks made by Freefall, so Freefall cannot answer its own
  questions. The cursor, and the bar during a task, are left out of its screenshots,
  and so of your own screen recordings too.

Differences from Freefall 0.3.0 on the whole screen: moving the mouse only pauses
a step, while a click or a key makes it look again and plan anew. A task may take 10
minutes and 60 looks (`FREEFALL_MAX_SECONDS`, `FREEFALL_MAX_TURNS`).

### Fewer questions

With this in `settings.json` next to the program, Start is your yes for the task:

```json
{ "ask_once_per_task": true }
```

Ordinary steps, Enter included, then run without a question. Sending, deleting and
paying are asked about once per task, not at each step. **A wrong Enter can then send
something without asking.** The setting is off unless you add it.

## The microphone

It opens Windows voice typing. If you add Whisper, the bar uses that instead: it runs
on this PC, needs no internet, and understands many languages. It needs 1.3 GB on the
disk and about 7 seconds per sentence on a six-core PC. In this folder:

```powershell
$py = "$env:ProgramFiles\Freefall\brain\python\python.exe"
py -3.13 -m pip install --target voice-lib --no-deps --only-binary :all: onnx-asr==0.13.0 onnxruntime==1.23.2 numpy==2.5.5 flatbuffers==26.12.11 protobuf==7.37.0 sympy==1.14.0 mpmath==1.3.0 coloredlogs==15.0.1 humanfriendly==10.1 packaging==26.4
& $py -I -c "from freefall.audio import local_speech as s; s.install('whisper:turbo')"
```

These are the versions that Freefall's own `local-stt` extra pins, and the model that
Freefall itself offers.

## The glass

Windows has no such material. The bar reads what is behind it with the Magnification
API, which can leave the bar itself out, and draws the glass with a pixel shader
(`Glass.cs`). The picture stays in memory. One function it needs,
`MagSetImageScalingCallback`, is marked as deprecated by Microsoft. Without it, or with
"Transparency effects" off, high contrast or a remote session, the bar is solid.

## Limits

- Tested by hand on one PC with two screens at the same scale.
- Inside one app, Freefall 0.3.0 cannot press shortcuts such as Ctrl+A, so it cannot
  replace text there. Use the whole screen for that.
- Whole-screen mode works on the main screen only.
- It replaces parts of Freefall 0.3.0 while running, so it refuses other versions.

## Credits

Colours, the Drop's shape, its flight and the pills follow Freefall's macOS source.
MIT License, like Freefall.
