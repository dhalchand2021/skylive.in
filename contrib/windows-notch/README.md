# Freefall Notch for Windows

Press **Ctrl + Alt + F**, say **“Open Calculator”**, and pause. Windows handles this command locally, even without an AI account. For more complex tasks, pick an app and ask Freefall to work inside it.

An independent Windows 11 companion for [Freefall](https://github.com/walidboulanouar/freefall), built with WPF and Windows speech recognition. Freefall supplies the agent and Windows client. This experimental project is unaffiliated with OpenAI or the Freefall maintainers.

<img src="notch-preview.png" width="408" alt="Freefall Notch with speech input, Dry-run and Background modes, and an application picker">

## Getting started

1. Install the [Freefall 0.3.0 Windows x64 MSI](https://github.com/walidboulanouar/freefall/releases/tag/v0.3.0). The upstream preview is unsigned. Check its published SHA-256 before installing. This launcher looks for Freefall under Program Files or the current user's LocalAppData Programs folder.
2. Use **Code → Download ZIP** and extract the source. Open 64-bit Windows PowerShell in the extracted folder and run the build below. It uses the Windows .NET Framework compiler, WPF and System.Speech.
3. Double-click **FreefallNotch.exe**. Click the notch at the top of the primary display to expand or collapse it. Use Settings to quit.

~~~powershell
.\build.ps1
~~~

Tested on Windows 11 x64 with the English (US) desktop recognizer. You can also type commands. If another app owns the shortcut, click **Speak**.

## Voice grid · no provider required

Click **Voice grid** to put nine numbered cells over your primary display and start the microphone. Practice on an empty part of the desktop.

1. Say **“Zoom five”** to subdivide the center. You can zoom twice.
2. Say **“Point three”** to move the pointer to the center of the upper-right cell and dismiss the grid.
3. Check where the pointer landed. Only say **“Click here”** if you want a real left click. It requires a recent point command (12 seconds) and the same pointer position. A window may change underneath it. Avoid sensitive actions and other audio sources.

**Voice session** listens again after each command. You can also say **“Show grid”** from a session. Use clear English, one phrase at a time. Review mode or an uncertain transcript interrupts the session and can close the grid. Silence ends listening. Click the top stop indicator, repeat **Ctrl + Alt + F** if registered, or say **“Stop listening”** while the microphone is active. During a Freefall task use **Esc twice**.

The grid is separate from model-driven actions. The model cannot issue local grid commands. This is a sequence of voice turns without shared model memory or simultaneous listening and acting.

## Things to try

| Command or mode | What happens |
| --- | --- |
| “Open Notepad”, “Open Calculator”, “Open File Explorer” | Launches that Windows app locally |
| “What time is it?” or “Open settings” | Shows local time or opens notch settings |
| Offline demo | Exercises the installed client and brain with a scripted model and synthetic frames |
| Dry-run | Plans a task without clicking or typing |
| Background | Allows Freefall to act inside one selected app after confirmation |

Clear voice commands submit after a pause. Turn that off in Settings to review every transcript. Lower-confidence speech always waits for review. Optional spoken replies use the local Windows voice.

For AI tasks, choose a provider in Settings, check the suggested model ID against the vision models your account supports, and supply your own key. Select an open app and start with **Dry-run**. Try asking “Where would you type a heading?” in a disposable Notepad document. Switch to **Background** to allow actions. Press **Esc twice** during a running task to stop Freefall.

The Windows preview disables Drive. Unrestricted AI desktop control is unavailable. Provider-backed tasks and real input are unverified. Model usage may cost money.

## OpenCode and screen guidance

Settings → OpenCode uses the OpenAI-compatible endpoint at opencode.ai. The suggested MiMo model is subject to free limits. The offline test checks recipient detection only. For guidance across apps, choose Dry-run and Entire display (guide only). This shares your whole display after confirmation without clicking or typing. Close private windows first. Background actions require one app.

## Privacy and removal

- Speech recognition runs on demand. Command text is passed as a process argument, which local monitoring tools may see. Keep secrets out of commands.
- Before an AI task the launcher starts the bundled service on loopback, verifies its owner proof and shows the reported recipients. Approval allows screenshots, app text and your command to be shared. Freefall targets the topmost matching instance. Close sensitive windows of that app first.
- Settings use Windows DPAPI for the signed-in user. The key reaches the local brain through its environment. Select **Offline** and save to clear the stored key.
- To remove the companion, quit, then remove the executable and %LOCALAPPDATA%\Programs\Freefall\notch.dat. The upstream installation is separate.

## Testing and contributing

Run the smoke test from a writable checkout with Freefall installed. It renders the example panel, recognizes synthetic speech and exercises the fake provider. It writes notch-test.txt and replaces notch-preview.png. It checks grid geometry and synthetic command recognition without moving or clicking the real pointer. No microphone, real screen, or API key is required.

~~~powershell
.\test.ps1
~~~

Issues and PRs are welcome. Include your Windows build, Freefall version and reproducible steps with private details removed.

## Credits

The interface draws on the [Freefall macOS popover](https://github.com/walidboulanouar/freefall/tree/main/app). Thanks to the Freefall contributors for the client, brain and design reference. The engine is installed separately. See [MIT license](LICENSE).
