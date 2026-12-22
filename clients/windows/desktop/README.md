# Freefall for Windows desktop preview

Extract the full ZIP and run **Freefall.exe**. The app uses the brain in
`brain\python` beside the executable, or the one installed by the Windows
MSI in Program Files. Keep the host executable and desktop.toml beside the
app. This preview leaves the existing Start menu entry and CLI alone.

## First task

1. Choose **Demo** in setup and click **Try demo now**. Alternatively, step
   through sharing, permissions and voice, then select **Try demo**.
   This uses a scripted planner and a simulated
   desktop. It needs no credentials and cannot see or control your apps.
2. Open the orange drop in the Windows notification area or press
   **Ctrl + Alt + Space**. Type a request and press Enter. In Demo every
   request runs the same example. History shows the steps and timings.
3. To use a real model, select it in Settings → Models. Local requires
   Ollama and an installed vision model. ChatGPT plan uses your Codex
   sign-in. Other hosted planners use API keys.
   Check the model ID against the models available to your account.
4. In Settings → Privacy choose one running app, or clear the app field
   for the primary display. Review the recipients before sharing. Even a
   real Dry-run sends the selected view for planning. Guide leaves clicks
   to you. Background can act in one selected app. Drive remains locked.
5. Click Stop or press Esc twice to stop. The tray menu also has Stop
   and Quit. Hiding the panel keeps Freefall running.

For speech, choose a non-demo agent and configure transcription in Voice.
Hold Ctrl + Space while speaking, release and confirm sharing, or use the
mic button and click it again to finish. The shortcut buffers up to a
minute in memory before approval. Gemini Live streams audio and the shared
view while active. Local speech models require a separate runtime and model
files. The default package includes neither. Windows can read replies aloud.

## Use a ChatGPT plan

1. Select **ChatGPT plan** during setup or in **Settings → Models**.
   The Windows preview requires the updated brain, included when using
   the portable build below, and an OpenAI-signed Windows Codex CLI.
2. If necessary, follow the [Windows installation guide](https://developers.openai.com/codex/windows/).
   Choose **Check again** or **Locate CLI** to select a signed `codex.exe`.
   The app checks common install locations, PATH and the OpenAI VS Code
   extension. Script wrappers and unsigned executables are refused.
3. Choose **Sign in with ChatGPT** and finish the Codex browser flow.
   If already signed in, check that the status says **Signed in with ChatGPT**.
   Codex manages its login. Changing the account there affects other Codex clients.
4. Keep the model ID at `default` to use your Codex settings, or specify
   a vision-capable Codex model available to your account. Start in Dry-run.
   Review the selected app or display before approving each request.

Freefall sends the prompt, selected view and available app text to OpenAI
through Codex for planning. [Plan limits and workspace rules apply](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan).
Freefall never opens Codex credential files. The Windows provider checks
the account type, uses an ephemeral read-only thread and refuses API-key
sign-ins. Only Freefall can execute the proposed commands, subject to its
normal safety checks. Switching to another planner leaves Codex signed in.
OpenAI transcription and Gemini Live need their own credentials and may
incur separate charges. You can use typed requests with both turned off.

## Privacy and scope

The GUI starts a fresh loopback brain and Rust host per request. The
existing owner handshake runs before any frame, request or audio is sent.
The host waits for the GUI's start decision. Confirmation replies must
match the current request and arrive before expiry. The Windows input,
private capture, secure-field and emergency-stop checks remain in the
shared Rust client. Run as a standard desktop user.

The app stores preferences and optional keys in
`%LOCALAPPDATA%\Freefall\Desktop\profile.dat` using Windows DPAPI for the
current user. History holds the last 100 tasks, including prompts and
answers. Enabling history saves only future tasks. Turning it off removes
saved tasks from the profile and keeps them visible until you quit.
Turning it back on never saves those earlier tasks. Session logging is off.
Settings → Privacy clears history. Removing a saved key leaves any key
supplied through the environment available.

This is a Windows implementation of the macOS panel and companion windows.
It uses Windows shortcuts and speech. Screen drawing,
the full local speech installer and automatic updates are outside this preview.

## Build and test on Windows x64

Install the repository's Rust toolchain, Windows build tools and the .NET
10 SDK. From the repository root, with the Windows brain installed, run

```powershell
.\clients\windows\desktop\build.ps1 -Test
```

For ChatGPT support with the original v0.3.0 MSI, include the updated brain
in the ZIP. Pass `-BrainDirectory` pointing to the
clean `brain` directory produced by the Windows MSI build, for example
`clients\windows\packaging\out\stage\brain`. Only use trusted build output.
The script refreshes both Codex provider modules in the staged copy.
The script builds with locked Cargo and NuGet dependencies. NAudio.WinMM
2.2.1 supplies PCM input and playback. The unsigned ZIP is written to
`dist\Freefall-Windows.zip`. The first build also leaves an extracted copy
under dist. Later builds preserve that folder and print the new build path.

`-Test` runs the published executable with `--smoke-test` in the staging
directory. It checks encrypted history across toggle changes and reloads
using a temporary profile. It renders all setup steps, each Settings tab, the panel in both
themes and History, runs an offline demo through the real brain, checks its
results and cancels a second request. It skips the user's profile, tray and
hotkeys. The PNGs and report stay in build, outside the ZIP.

```powershell
cargo test --locked --manifest-path clients/Cargo.toml -p freefall-client-core -p freefall-windows
```
