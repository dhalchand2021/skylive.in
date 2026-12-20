# Solutions

Write-ups of every issue in the sweep: what the reporter saw, what the code
does today, and the verdict - already fixed, fixed on this fork (with the
commit), needs a platform we do not have, or triage with the next step.

| Issue | Status | Title |
| --- | --- | --- |
| [42](solutions/ISSUE-42.md) | triage | Solution — upstream #42: Windows support (terminal-first) |
| [63](solutions/ISSUE-63.md) | triage | Solution — upstream #63: Windows and Linux: help wanted |
| [70](solutions/ISSUE-70.md) | triage | Issue #70 — macOS: let approved clicks run while the companion animates |
| [71](solutions/ISSUE-71.md) | triage | Issue #71 — Live mode: react sooner when a new target appears on screen |
| [72](solutions/ISSUE-72.md) | triage | Issue #72 — Benchmark screen-to-click latency and task completion in the macOS app |
| [73](solutions/ISSUE-73.md) | triage | Solution — upstream #73: Live mode fails behind a system SOCKS proxy (python-socks missing), and the error is hidden as "Invalid event or busy session" |
| [82](solutions/ISSUE-82.md) | triage | Solution — upstream #82: STT mis-detects the language on short French utterances, no way to force it |
| [85](solutions/ISSUE-85.md) | triage | Solution — upstream #85: Live can run a second action at the same time, mis-reads typed words as failure, and ignores the confirmation countdown |
| [95](solutions/ISSUE-95.md) | triage | Solution — upstream #95: Planner repeats the same actions every turn until max_turns: no repeated-step guard |
| [96](solutions/ISSUE-96.md) | triage | Solution — upstream #96: Failed tasks always show "Task ended without verification"; model errors are never shown or logged |
| [119](solutions/ISSUE-119.md) | triage | Solution — upstream #119: Live without a Gemini key drops the session; brain.log is wiped on each brain start; CLT-only build fails on the macOS 27 SDK |
| [122](solutions/ISSUE-122.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #122: Ask about a part of the screen: select an area, mark it up, then ask |
| [123](solutions/ISSUE-123.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #123: Read text on screen when an app has poor accessibility (on-device text recognition) |
| [125](solutions/ISSUE-125.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #125: Draw numbered marks on the frame so the model can pick a target by number |
| [126](solutions/ISSUE-126.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #126: See every display in one turn, with the pointer's display marked as the main one |
| [127](solutions/ISSUE-127.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #127: Rank and trim the element list by the request |
| [128](solutions/ISSUE-128.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #128: Use the selected text as context for a request |
| [129](solutions/ISSUE-129.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #129: Copy what is on screen as a table, list or JSON |
| [130](solutions/ISSUE-130.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #130: Run app menu commands by path: menu "File > Export…" |
| [131](solutions/ISSUE-131.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #131: Check the target before a send or submit, and check the evidence after |
| [132](solutions/ISSUE-132.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #132: Ask when unsure: point and ask instead of clicking at low confidence |
| [133](solutions/ISSUE-133.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #133: "Undo that": take back the last thing Freefall typed or changed |
| [134](solutions/ISSUE-134.md) | already fixed on main | Upstream #134: Open web links and new mail drafts with `open` |
| [135](solutions/ISSUE-135.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #135: Browser lane: act on web pages through the browser's DevTools protocol (opt-in) |
| [136](solutions/ISSUE-136.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #136: Keep long tasks inside the model's context window (compaction) |
| [137](solutions/ISSUE-137.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #137: Fall back to a second model when the provider fails or rate-limits |
| [138](solutions/ISSUE-138.md) | already fixed on main | Upstream #138: Save a finished task as a routine that replays without the model |
| [139](solutions/ISSUE-139.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #139: Teach by showing: record your own clicks and keys and turn them into a routine |
| [140](solutions/ISSUE-140.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #140: Run a saved routine on a schedule |
| [141](solutions/ISSUE-141.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #141: Watch for something on screen and tell me (or act) when it happens |
| [142](solutions/ISSUE-142.md) | partial on main | Upstream #142: Queue several requests and run them one after another |
| [143](solutions/ISSUE-143.md) | already fixed on main | Upstream #143: Per-app notes: instructions that apply only in one app |
| [144](solutions/ISSUE-144.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #144: Run receipt: what was asked, what ran, before and after |
| [145](solutions/ISSUE-145.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #145: Hands-free mode: talk without holding a key (opt-in) |
| [146](solutions/ISSUE-146.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #146: Custom words for speech-to-text (names, products, jargon) |
| [147](solutions/ISSUE-147.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #147: Dictation mode: a second shortcut that types what you say into the focused field |
| [148](solutions/ISSUE-148.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #148: Answer a confirmation by voice: "yes" or "no" while the countdown shows |
| [149](solutions/ISSUE-149.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #149: Spoken replies start with the first sentence, and talking cuts them off |
| [150](solutions/ISSUE-150.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #150: Never-touch apps: black out chosen apps in every frame and refuse to act in them |
| [151](solutions/ISSUE-151.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #151: Fill a saved login without the model ever seeing it |
| [152](solutions/ISSUE-152.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #152: Spend meter and a daily budget cap |
| [153](solutions/ISSUE-153.md) | already fixed on main | Upstream #153: One-click diagnostics bundle for bug reports, with secrets removed |
| [154](solutions/ISSUE-154.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #154: Send tasks and answer confirmations from your phone (local pairing) |
| [155](solutions/ISSUE-155.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #155: macOS Shortcuts actions: "Ask Freefall" and "Run routine" |
| [156](solutions/ISSUE-156.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #156: `freefall://` links that open the popover with a request filled in |
| [158](solutions/ISSUE-158.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #158: Use MCP servers as tools, through the same safety gate |
| [159](solutions/ISSUE-159.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #159: Translate the Mac app's interface (String Catalog), starting with a few languages |
| [160](solutions/ISSUE-160.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #160: Tutor walkthrough: show one step, wait until I do it, then show the next |
| [161](solutions/ISSUE-161.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #161: Speak `say` replies in the Windows and Linux clients |
| [162](solutions/ISSUE-162.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #162: Docs: what an hour of Freefall costs per provider |
| [163](solutions/ISSUE-163.md) | feature request (help-wanted enhancement) — not implemented on current main | Upstream #163: Docs: MCP setup for more clients, and an MCP registry entry |
| [165](solutions/ISSUE-165.md) | partial on main | Upstream #165: Roadmap: features contributors can build |
| [169](solutions/ISSUE-169.md) | triage | Upstream #169: Add LLMTR as a provider |
| [210](solutions/ISSUE-210.md) | triage | Issue #210 — macOS: regression coverage for reply bubble crash after text submission |
| [214](solutions/ISSUE-214.md) | needs platform | Issue #214 — Background `type` can report ok while nothing was typed |
| [264](solutions/ISSUE-264.md) | triage | Issue #264 — Push-to-talk reports “invalid event or busy session” |
| [272](solutions/ISSUE-272.md) | triage | Issue #272 — Support offline Russian and English transcription with GigaAM v4 |
| [282](solutions/ISSUE-282.md) | fixed on this branch | Issue #282 — Windows: the chatgpt: provider refuses every Codex install (trust check is POSIX-only); doctor says "not found" |
| [309](solutions/ISSUE-309.md) | already fixed | Issue #309 — Would a short PR template and a few triage labels help with reviews? |
| [371](solutions/ISSUE-371.md) | needs platform | Issue #371 — Drive mode stops itself when Karabiner-Elements is running and the task switches apps |
| [379](solutions/ISSUE-379.md) | triage | Issue #379 — [Feature] Enable hands-free computer control with voice and gaze |
| [420](solutions/ISSUE-420.md) | triage | Issue #420 — Add 0G Private Computer as a provider |
| [422](solutions/ISSUE-422.md) | already fixed | Issue #422 — Instant commands turn right-clicks and double-clicks into single left-clicks with tabs or nonbreaking spaces |
| [423](solutions/ISSUE-423.md) | triage | Issue #423 — Still not so smooth onbboarding like the original skydrive and also the gemini models are not working |
| [544](solutions/ISSUE-544.md) | triage | Issue #544 — App not running smoothly on mac |
| [747](solutions/ISSUE-747.md) | needs platform | Issue #747 — Windows: Background mode UIA actions steal foreground focus while takeover is disabled |
| [748](solutions/ISSUE-748.md) | needs platform | Issue #748 — Windows: WinCapture caches monitor layout at startup, causing stale bounds and NoTargetWindow after display rearrangement |
| [759](solutions/ISSUE-759.md) | needs platform | Issue #759 — Onboarding: "Configure manually" cannot pick DeepSeek |
| [762](solutions/ISSUE-762.md) | triage | Issue #762 — Have you considered making an iOS version for mobile phones? |
| [769](solutions/ISSUE-769.md) | triage | Issue #769 — Plan with a Cursor subscription, and refuse until tool lockdown is proven |
| [774](solutions/ISSUE-774.md) | triage | Issue #774 — Resume interrupted saved routines without repeating acknowledged actions |
| [776](solutions/ISSUE-776.md) | triage | Issue #776 — CASK: brew install not working, attempts non-existing repository |
| [793](solutions/ISSUE-793.md) | needs platform | Issue #793 — linux: a run whose first capture sent no frame exits 0 and says nothing |
| [797](solutions/ISSUE-797.md) | needs platform | Issue #797 — Windows MSI build fails when the checkout or CARGO_HOME path contains spaces |
| [800](solutions/ISSUE-800.md) | triage | Issue #800 — macOS: let the app-managed brain use the planner selected in config.toml |
| [810](solutions/ISSUE-810.md) | triage | Issue #810 — the brain is not working |
| [818](solutions/ISSUE-818.md) | triage | Issue #818 — Compare first-click accuracy and latency on the same synthetic frames across planners |
| [820](solutions/ISSUE-820.md) | needs platform | Issue #820 — Linux GNOME Wayland: background mode never starts, the GlobalShortcuts portal says "An app id is required" |
| [825](solutions/ISSUE-825.md) | triage | Issue #825 — Doubao Seed on Volcengine Ark for screen planning and push to talk |
| [829](solutions/ISSUE-829.md) | triage | Issue #829 — Use ACP agents as the planner (`acp:` provider, like `chatgpt:`) |
| [831](solutions/ISSUE-831.md) | needs platform | Issue #831 — macOS (Apple M5, 26.6.2): menu-bar popover opens in drifting position, permissions re-prompted after granting, commands never execute |
| [832](solutions/ISSUE-832.md) | triage | Issue #832 — macOS feedback: "open XXX" fails instead of falling back to browser, and non-streaming models have high latency / low success rate |
| [833](solutions/ISSUE-833.md) | needs platform | Issue #833 — Linux AppImage starts brain but native client exits without opening GUI |
| [837](solutions/ISSUE-837.md) | fixed on this branch | Issue #837 — MCP observation and task queries can hang on an unresponsive brain control connection |
| [844](solutions/ISSUE-844.md) | needs platform | Issue #844 — macOS: single-app capture stops updating after moving the window to another display |
| [845](solutions/ISSUE-845.md) | needs platform | Issue #845 — macOS onboarding can get stuck on Checking after editing an API key and report a failed save as successful |
| [848](solutions/ISSUE-848.md) | needs platform | Issue #848 — Linux: screen capture fails on Kali GNOME Wayland with “no frame from the compositor yet..... |
| [853](solutions/ISSUE-853.md) | needs platform | Issue #853 — macOS menu-bar popover can hide the command field or push the footer off screen |
| [856](solutions/ISSUE-856.md) | already fixed on main | Issue #856 — Benchmark report commands drop custom timing settings |
| [863](solutions/ISSUE-863.md) | needs platform | Issue #863 — Windows 11: Background and Private modes return off_target_window |
| [865](solutions/ISSUE-865.md) | fixed on this branch | Issue #865 — `open "Google Chrome"wait 1000` accepted as a single app name |
| [875](solutions/ISSUE-875.md) | triage | Issue #875 — macOS feature request — show only the menu-bar icon while idle |
| [883](solutions/ISSUE-883.md) | triage | Issue #883 — Apple not able to verify |
| [884](solutions/ISSUE-884.md) | triage | Issue #884 — Add GitHub Copilot as a first-class planner provider |
| [920](solutions/ISSUE-920.md) | triage | Issue #920 — Windows Installer Not Working |
| [925](solutions/ISSUE-925.md) | triage | Issue #925 — Windows installer is not working |
| [928](solutions/ISSUE-928.md) | fixed on this branch | Issue #928 — a refused line stops the task with only "command failed or denied" |
| [929](solutions/ISSUE-929.md) | fixed on this branch | Issue #929 — Instant commands: match common Simplified Chinese phrases |
| [932](solutions/ISSUE-932.md) | triage | Issue #932 — Explore ChatGPT plan sign-in for Live voice through Codex WebRTC v3 |
| [939](solutions/ISSUE-939.md) | needs platform | Issue #939 — Windows Drive `type`: one-batch `KEYEVENTF_UNICODE` `SendInput` corrupts text in Win11 Notepad while returning `ok=true` |
| [952](solutions/ISSUE-952.md) | triage | Issue #952 — Instant commands: match common Urdu and Roman Urdu phrases (scroll, browser shortcuts, click) |
| [955](solutions/ISSUE-955.md) | fixed on this branch | Issue #955 — Benchmark comparisons treat unrecorded model frame counts as zero |
| [959](solutions/ISSUE-959.md) | triage | Issue #959 — Discussion: plan and act while the user is still speaking (app sessions) |
| [965](solutions/ISSUE-965.md) | already fixed on main | Issue #965 — config: `_coerce(list[str])` preserves whitespace around commas |
| [967](solutions/ISSUE-967.md) | needs platform | Issue #967 — Linux Wayland (Hyprland): AppImage exits with "error: no frame from the compositor yet" after selecting full screen |
| [974](solutions/ISSUE-974.md) | already fixed on main | Issue #974 — Brain shutdown waits for active local control requests |
| [980](solutions/ISSUE-980.md) | fixed on this branch | Issue #980 — Remote provider requests keep using an unavailable proxy after settings change |
| [984](solutions/ISSUE-984.md) | triage | Issue #984 — freefall |
| [1000](solutions/ISSUE-1000.md) | fixed on this branch | Issue #1000 — doctor reports "All good" when a local model list has no usable IDs |
| [1004](solutions/ISSUE-1004.md) | triage | Issue #1004 — Instant commands: match common Hindi and Hinglish phrases (scroll, browser shortcuts, click) |
| [1017](solutions/ISSUE-1017.md) | triage | Issue #1017 — Continuous Mandarin input can split a single command before its negation |
| [1028](solutions/ISSUE-1028.md) | needs platform | Issue #1028 — Port #298 and #322 rules to Rust safety gate (freefall-gate) |
| [1029](solutions/ISSUE-1029.md) | triage | Issue #1029 — Attribution/license issue: 0X-42/open-skydive removes "Freefall contributors" from LICENSE |
| [1048](solutions/ISSUE-1048.md) | partially fixed on this branch | Issue #1048 — brain prints "listening" before the bind; port clash with Docker Desktop |
| [1051](solutions/ISSUE-1051.md) | triage | Issue #1051 — macOS: planner loops on open "App" + shortcut when target window is occluded (Background) or on a secondary display (Drive) |
| [1052](solutions/ISSUE-1052.md) | fixed on this branch | Issue #1052 — a second command on the same line is silently dropped for move, drag, scroll and wait |
| [1061](solutions/ISSUE-1061.md) | fixed on this branch | Issue #1061 — Windows MSI launcher (freefall.cmd): trailing backslashes corrupt --text and quote-only or blank inputs fail |
| [1063](solutions/ISSUE-1063.md) | triage — claimed by a contributor, waiting for their PR | Issue #1063 — Instant commands: match common Bangla and Roman Bangla phrases |
| [1079](solutions/ISSUE-1079.md) | triage | Issue #1079 — You can’t open the application “Freefall” because it is not responding. |
| [1084](solutions/ISSUE-1084.md) | already fixed on main | Issue #1084 — Tor Browser and Mullvad Browser are not recognised as browsers |
| [1086](solutions/ISSUE-1086.md) | fixed on this branch | Issue #1086 — sitemap.xml is missing published pages |
| [1090](solutions/ISSUE-1090.md) | fixed on this fork | Issue #1090 — gate.py secret scan hangs on long lines: quadratic EMAIL.finditer |
| [1092](solutions/ISSUE-1092.md) | fixed on this branch | Issue #1092 — instant type: curly-quoted text never matches `_quoted` |
| [1102](solutions/ISSUE-1102.md) | fixed on this branch | Issue #1102 — docs/llms.txt Pages list is missing what-leaves-your-computer and release-notes |
| [1105](solutions/ISSUE-1105.md) | triage | Issue #1105 — Cannot able to run freefall brain in CMD |
| [1112](solutions/ISSUE-1112.md) | fixed on this branch | Issue #1112 — Repo: add issue templates (bug report / feature request) encoding search-first |
| [1113](solutions/ISSUE-1113.md) | fixed on this branch | Issue #1113 — doctor --ping skips the configured Vercel AI Gateway model |
| [1117](solutions/ISSUE-1117.md) | triage | Issue #1117 — please make for window and android also. |
| [1132](solutions/ISSUE-1132.md) | triage — contributor claimed the test, page content belongs to the docs PRs | Issue #1132 — Check local documentation links in pytest |
| [1136](solutions/ISSUE-1136.md) | triage — contributor has the fix ready, waiting for their PR | Issue #1136 — test(data_dir): fresh-home test sets HOME but Windows resolves home from USERPROFILE |
| [1142](solutions/ISSUE-1142.md) | unfixed — Rust client fix, needs a Rust toolchain to verify | Issue #1142 — Linux: Background mode can't press GTK buttons under a non-English locale |
| [1147](solutions/ISSUE-1147.md) | already done (reply-only) | Issue #1147 — Release for Linux |
| [1150](solutions/ISSUE-1150.md) | triage — contributor asked to take it, waiting for maintainer reply | Issue #1150 — Instant commands: match common Brazilian Portuguese phrases |
| [1155](solutions/ISSUE-1155.md) | triage | Issue #1155 — Freefall v0.2.0 on Windows 11: no_target_app Error and Keyboard Input Not Working |
| [1156](solutions/ISSUE-1156.md) | triage | Issue #1156 — macOS keeps showing Listening when microphone audio stops arriving |
| [1159](solutions/ISSUE-1159.md) | already fixed on main | Issue #1159 — MCP status can report a stopped task as done after the brain process restarts |
| [1164](solutions/ISSUE-1164.md) | already fixed on main | Issue #1164 — MCP clients cannot tell a request for user input from a completed task |
| [1167](solutions/ISSUE-1167.md) | triage | Issue #1167 — Freefall.app crashes at launch on macOS 27.2 when built with Xcode's macOS 27.3 SDK (`Date >=` is missing at runtime) |
| [1182](solutions/ISSUE-1182.md) | triage | Issue #1182 — macOS headless Live can show Listening when the client has no microphone input |
| [1185](solutions/ISSUE-1185.md) | needs platform | Issue #1185 — Linux (Wayland): ScreenCast links by the portal's node id in a fresh PipeWire connection; with a webcam attached the stream links to the camera and the client reports "no frame from the compositor yet" |
| [1189](solutions/ISSUE-1189.md) | triage | Issue #1189 — Bringing the Complete Freefall Desktop Experience to Windows 🔥 |
| [1190](solutions/ISSUE-1190.md) | triage | Issue #1190 — windows version is not even opening |
| [1202](solutions/ISSUE-1202.md) | triage | Issue #1202 — Local Model options are very limited |
| [1207](solutions/ISSUE-1207.md) | needs platform | Issue #1207 — Mic never starts: "Failed to create tap due to format mismatch" when the input device rate differs from the output (48 kHz in, 44.1 kHz out) |
| [1213](solutions/ISSUE-1213.md) | triage | Issue #1213 — Windows v0.2.0: Cannot connect to the Brain – connection refused on port 8765 |
| [1217](solutions/ISSUE-1217.md) | needs platform | Issue #1217 — Every frame held with "can't check the focused field": system-wide AXFocusedApplication fails with -25204 while the front app answers |
| [1220](solutions/ISSUE-1220.md) | already fixed | Issue #1220 — Local AI can still send screenshots to OpenAI |
| [1225](solutions/ISSUE-1225.md) | already fixed | Issue #1225 — Linux: 1920 px screenshots time out with local Ollama models |
| [1226](solutions/ISSUE-1226.md) | triage | Issue #1226 — KeyError: 'cmd_id' kills every task on Windows with the gemini provider (0.2.0) |
| [1235](solutions/ISSUE-1235.md) | fixed on this branch | Issue #1235 — bench --provider reports FAIL for reasoning models: the 20-token ping leaves content empty |
| [1237](solutions/ISSUE-1237.md) | needs platform | Issue #1237 — macOS: "Voice stays on this Mac: Live is off" error is misleading when an on-device speech model is selected |
| [1238](solutions/ISSUE-1238.md) | triage | Issue #1238 — Support for Intel Macs (macOS x86_64) + Developer Help Wanted |
| [1240](solutions/ISSUE-1240.md) | needs platform | Issue #1240 — Freefall v0.2.0 on Windows 11: Private Mode Fails to Detect Visible Notepad Window |
| [1259](solutions/ISSUE-1259.md) | needs platform | Issue #1259 — Linux AppImage: no screen capture on Hyprland (Wayland DMA-BUF frames not handled) |
| [1260](solutions/ISSUE-1260.md) | needs platform | Issue #1260 — Windows: `freefall run --live` (Python CLI) posts macOS keycodes, mangles typed text, and confirm-gates every `type` |
| [1266](solutions/ISSUE-1266.md) | needs platform | Issue #1266 — Windows 11 launch exits with “Windows.Graphics.Capture is not supported here |
| [1276](solutions/ISSUE-1276.md) | already fixed | Issue #1276 — Add `OLLAMA_API_KEY` support: Bearer auth is implemented but not wired to the `ollama` vendor |
| [1281](solutions/ISSUE-1281.md) | triage | Issue #1281 — Add Roman Urdu and Urdu Hindi code switching voice command fixtures |
| [1286](solutions/ISSUE-1286.md) | triage | Issue #1286 — [Feature Request] Support local deployment of the decision model SingVL-S1-4B for on-premise decision-making to prevent privacy leakage |
| [1287](solutions/ISSUE-1287.md) | triage | Issue #1287 — Explore a fine-tuned decision model for speed |
| [1292](solutions/ISSUE-1292.md) | fixed on this branch | Issue #1292 — Windows launcher: set /p splits task lines longer than 1023 characters |
| [1297](solutions/ISSUE-1297.md) | needs platform | Issue #1297 — macOS, Private mode on System Settings: a sidebar click does nothing in Background (reported ok), is refused in Drive (no reason shown), and the task still ends "done" |
| [1307](solutions/ISSUE-1307.md) | needs platform | Issue #1307 — macOS: single-app frame heartbeats stall on a quiet external display without moving the window |
| [1359](solutions/ISSUE-1359.md) | needs platform | Issue #1359 — Drive mode drops the app connection; Live mode talks but never acts (v0.2.0) |
| [1374](solutions/ISSUE-1374.md) | triage | Issue #1374 — A delayed Live disconnect reports an old error after a same-provider retry stops or fails |
| [1440](solutions/ISSUE-1440.md) | already fixed | Issue #1440 — The published v0.2.0 Windows MSI is missing three files, so the install has no entry point |
| [1449](solutions/ISSUE-1449.md) | triage | Volunteer offer: turn Freefall bug reports into offline regression tests |
| [1456](solutions/ISSUE-1456.md) | triage | Volunteer offer: turn recurring Freefall reports into reproducible tests |
| [1461](solutions/ISSUE-1461.md) | triage | Issue #1461 — Decider: plug a local typed-decision model in over loopback HTTP (http: decider) |
| [1462](solutions/ISSUE-1462.md) | triage | Issue #1462 — Windows 11: v0.2.0 MSI installer closes before installation completes |
| [1479](solutions/ISSUE-1479.md) | triage | Issue #1479 — Source builds on macOS 13 (Swift 5.8 Command Line Tools) |
| [1483](solutions/ISSUE-1483.md) | already fixed | Issue #1483 — A reply cut at max_tokens runs its half-written last line |
| [1492](solutions/ISSUE-1492.md) | triage | Issue #1492 — Error: "Model not Found" |
| [1495](solutions/ISSUE-1495.md) | needs platform | Issue #1495 — Linux Wayland (niri): link fails with "no more input formats" because the format offer has no Video:modifier; DMA-BUF frames are never read |
| [1503](solutions/ISSUE-1503.md) | triage | Issue #1503 — Lines after a rejected line in the same reply still run |
| [1508](solutions/ISSUE-1508.md) | triage | Issue #1508 — Mac Permission |
| [1510](solutions/ISSUE-1510.md) | triage | Issue #1510 — MCP: `freefall_observe` has no element table, and the Linux/Windows clients cannot stay connected for MCP control |
| [1526](solutions/ISSUE-1526.md) | triage | Issue #1526 — macOS: run Parakeet v3 with Core ML (Neural Engine) instead of ONNX on the CPU |
| [1528](solutions/ISSUE-1528.md) | triage | Issue #1528 — Feedback and Feature Suggestions for Freefall |
| [1533](solutions/ISSUE-1533.md) | already fixed | Issue #1533 — ChatGPT plan: `codex login` is ignored until the brain restarts |
| [1546](solutions/ISSUE-1546.md) | triage | Issue #1546 — Feature request: Support Gemini Decision 2 as a decision/pre-screening model |
| [1565](solutions/ISSUE-1565.md) | triage | Issue #1565 — Contributor coordination: how do we avoid duplicate PRs? |
| [1573](solutions/ISSUE-1573.md) | triage | Issue #1573 — Direct commands (`act` / MCP `freefall_act`) press Send and Confirm without asking when the decider is `local` |
| [1578](solutions/ISSUE-1578.md) | triage | Issue #1578 — Windows Version installed but its Not in Apps? Is this Malware? Sorry i am really confused now |
| [1594](solutions/ISSUE-1594.md) | fixed on this branch | Issue #1594 — A Linux brain treats itself as macOS unless the client names a platform |
| [1597](solutions/ISSUE-1597.md) | needs platform | Issue #1597 — macOS: fix Swift 6 concurrency warnings in Capture.swift and SpeechModel.swift |
| [1598](solutions/ISSUE-1598.md) | triage | Issue #1598 — Custom voice and transcription engines: plug in the app you already use, plus a "give this to your agent" button |
| [1600](solutions/ISSUE-1600.md) | triage | Issue #1600 — macOS: configure a local HTTP proxy for ChatGPT plan users |
| [1609](solutions/ISSUE-1609.md) | triage | Issue #1609 — feat: optional outbound webhook/callback tool (as MCP client) in Live mode to wake external agents |
| [1611](solutions/ISSUE-1611.md) | triage | Issue #1611 — bench live sends audio before capture would finish and pads a short final packet |
| [1612](solutions/ISSUE-1612.md) | needs platform | Issue #1612 — macOS logs a switch to the on-device voice even when it skips fallback after a partial reply |
| [1617](solutions/ISSUE-1617.md) | triage | Issue #1617 — mac 桌面 ui 显示有问题 |
| [1620](solutions/ISSUE-1620.md) | triage | Issue #1620 — 前排围观 |
| [1626](solutions/ISSUE-1626.md) | triage | Issue #1626 — Windows MSI: bundled Python 3.13.17 is the last 3.13 build python.org ships for Windows |
| [1634](solutions/ISSUE-1634.md) | triage | Issue #1634 — OpenAI Realtime Live mode sends unconditional response.create while a response may still be active |
| [1637](solutions/ISSUE-1637.md) | triage | Issue #1637 — Brain drops the current turn's command count when the planner stream fails |
| [1642](solutions/ISSUE-1642.md) | needs platform | Issue #1642 — macOS: No speech heard even if microphone is connected. |
| [1654](solutions/ISSUE-1654.md) | triage | Issue #1654 — The error popup when I run the command in CMD |
| [1661](solutions/ISSUE-1661.md) | triage | Issue #1661 — Action-linked Evidence Selector for planner vision input |
| [1662](solutions/ISSUE-1662.md) | needs platform | Issue #1662 — macOS: Drive clicks in scoped Chrome fail with "command failed or denied" |
| [1663](solutions/ISSUE-1663.md) | needs platform | Issue #1663 — macOS: Page Up reported twice but scoped Chrome README did not move |
| [1665](solutions/ISSUE-1665.md) | triage | Issue #1665 — Windows: can't install the MSI file |
| [1673](solutions/ISSUE-1673.md) | triage | Issue #1673 — brain: resolve mypy type errors in src/freefall/ toward gating make ci-types |
| [1679](solutions/ISSUE-1679.md) | triage | Issue #1679 — lagging |
| [1688](solutions/ISSUE-1688.md) | triage | Issue #1688 — Open sky dive in rust! |
| [1712](solutions/ISSUE-1712.md) | triage | Issue #1712 — main issue |
| [1713](solutions/ISSUE-1713.md) | fixed on this branch | Issue #1713 — v0.3.0 leak-scan flags the example path in the Windows prompt test |
| [1720](solutions/ISSUE-1720.md) | fixed on this branch | Issue #1720 — Parakeet v3 download fails: pinned Hugging Face revision 36f28a2 no longer exists (404) |
| [1726](solutions/ISSUE-1726.md) | triage | Issue #1726 — macOS: element tree (ax.elements) is silently coupled to Private mode — Background-mode users get blind pixel-clicks with no signal |
| [1727](solutions/ISSUE-1727.md) | fixed on this branch | Issue #1727 — macOS: using claude: instead of anthropic: makes the app override the configured model |
| [1729](solutions/ISSUE-1729.md) | needs platform | Issue #1729 — Linux: --max-width 7680 can leave the brain without a frame on a 7680×2160 display |
| [1731](solutions/ISSUE-1731.md) | triage | Issue #1731 — macOS: speech fallback can send a recording that was rejected as busy |
| [1732](solutions/ISSUE-1732.md) | needs platform | Issue #1732 — macOS: a second request submitted while connecting disappears from the Ask field and never runs |
| [1733](solutions/ISSUE-1733.md) | needs platform | Issue #1733 — Windows and Wayland: a frame queued before a click can count as a change after it |
| [1734](solutions/ISSUE-1734.md) | fixed on this branch | Issue #1734 — Gemini Live skips the fallback model when the model name starts with models/ |
| [1758](solutions/ISSUE-1758.md) | fixed on this branch | Issue #1758 — A mistyped true/false environment variable silently turns the option off |
| [1760](solutions/ISSUE-1760.md) | fixed on this branch | Issue #1760 — tasks.sqlite is world-readable, and the data folder can start out as 0755 |
| [1763](solutions/ISSUE-1763.md) | partially fixed | Issue #1763 — freefall desktop (MacOS, Windows, Linux): glued multi-command lines: `move 100 200 click 300 40`, `wait 500 click 10 20`, `press enter tab` (only presses Return) |
| [1765](solutions/ISSUE-1765.md) | triage | Issue #1765 — Typing a Windows path turns `\n` and `\t` into Return and Tab |
| [1768](solutions/ISSUE-1768.md) | triage | Issue #1768 — Curly quotes inside type text get flattened: `type "It's „gut“"` types straight quotes |
| [1774](solutions/ISSUE-1774.md) | needs platform | Issue #1774 — Talk shortcut goes back to ⌃Space after a relaunch when ⌃Space switches input sources |
| [1775](solutions/ISSUE-1775.md) | triage | Issue #1775 — Don't publish a tag release while CI on the tagged commit is red (v0.3.0 went out with 10 failing tests) |
| [1776](solutions/ISSUE-1776.md) | triage | Issue #1776 — install.sh verifies a checksum fetched from the same release, then strips Gatekeeper quarantine |
| [1778](solutions/ISSUE-1778.md) | fixed on this branch | Issue #1778 — Disclosure and consent treat gemini-decision and gemini-duplex as unknown vendors instead of Google |
| [1783](solutions/ISSUE-1783.md) | needs platform | Issue #1783 — Windows v0.3.0: GraphicsCaptureSession.IsSupported fails with 0x80070005 (Access Denied) |
| [1789](solutions/ISSUE-1789.md) | triage | Issue #1789 — Planner retries the same turn twice when a parse error comes back as HTTP 500 |
| [1791](solutions/ISSUE-1791.md) | fixed on this branch | Issue #1791 — write_wav truncates an existing recording when the PCM byte rate overflows |
| [1795](solutions/ISSUE-1795.md) | triage | Issue #1795 — Proposal: remove the separate decider model from the default loop |
| [1796](solutions/ISSUE-1796.md) | triage | Issue #1796 — Question: Should Python release_all report failed input releases? |
| [1797](solutions/ISSUE-1797.md) | triage | Issue #1797 — Windows Defender safety gate misses quoted service names, sc server targets, and service display names |
| [1799](solutions/ISSUE-1799.md) | triage | Issue #1799 — Gemini Live Interactions backend ignores interaction.requires_reconnection and leaves step.start tool arguments unparsed |
| [1804](solutions/ISSUE-1804.md) | needs platform | Issue #1804 — macOS: confirmation pill overflows on long summaries and clicking Now can trigger takeover (Paused) |
| [1806](solutions/ISSUE-1806.md) | triage | Issue #1806 — macOS first launch can pick gemma3:1b over gemma3:4b for screen tasks |
| [1807](solutions/ISSUE-1807.md) | triage | Issue #1807 — Gemini Live drops the start of the user’s caption when the last chunk arrives |
| [1808](solutions/ISSUE-1808.md) | triage | Issue #1808 — freefall replay prints a blank error even when the log has the failure reason |
| [1812](solutions/ISSUE-1812.md) | triage | Issue #1812 — macOS push to talk: ignore an on-device transcript that finishes after Stop |
| [1826](solutions/ISSUE-1826.md) | triage | Issue #1826 — Windows v0.3.0: Start menu entry fails with exit code 1073751882 because Smart App Control blocks the unsigned freefall-windows.exe |
| [1834](solutions/ISSUE-1834.md) | needs platform | Issue #1834 — Windows CLI live: answering the terminal confirmation moves focus to the terminal, so the confirmed `type` lands there, and the run still ends "done" |
| [1838](solutions/ISSUE-1838.md) | fixed on this branch | Issue #1838 — doctor: 0.5s probe timeout falsely reports Ollama as not running on large model libraries (+ Windows localhost IPv6 delay) |
| [1851](solutions/ISSUE-1851.md) | triage | Issue #1851 — Wo |
| [1853](solutions/ISSUE-1853.md) | needs platform | Issue #1853 — Linux Wayland (niri): 0.3.0 drops every DMA-BUF frame because it treats maxsize as the buffer size |
| [1855](solutions/ISSUE-1855.md) | needs platform | Issue #1855 — macOS 14: main-thread deadlock in SecureFieldMask, unstoppable stale task, answer card replays |
| [1861](solutions/ISSUE-1861.md) | triage | Issue #1861 — Windows: add microphone input for voice conversations |
| [1876](solutions/ISSUE-1876.md) | needs platform | Issue #1876 — Intel-compatible build for mac |
| [1884](solutions/ISSUE-1884.md) | needs platform | Issue #1884 — clients/core: use freefall-lines instead of a duplicate command parser |
| [1889](solutions/ISSUE-1889.md) | fixed on this branch | Issue #1889 — Dry run: steps and summary say "Clicked" / "I clicked" though nothing was clicked |
| [1896](solutions/ISSUE-1896.md) | triage | Issue #1896 — Written routines: save a plain-English request and run it by name |
| [1898](solutions/ISSUE-1898.md) | triage | Issue #1898 — We want a Windows 11 app |
| [1899](solutions/ISSUE-1899.md) | triage | Issue #1899 — Linux AppImage fails on Ubuntu 22.04.5 – GLIBC 2.39 required |
| [1902](solutions/ISSUE-1902.md) | triage | Issue #1902 — Please Add Antigravity Models |
| [1931](solutions/ISSUE-1931.md) | fixed on this branch | Issue #1931 — macOS: quitting or restarting the app kills the brain with SIGTERM before it cleans up |
| [1935](solutions/ISSUE-1935.md) | partially fixed | Issue #1935 — speech-model install fails for parakeet:v3 and canary:180m-flash — pinned HF revisions return 404 |
| [1949](solutions/ISSUE-1949.md) | triage | Issue #1949 — Proposal: centralize frame freshness and capture-hold state |
| [1955](solutions/ISSUE-1955.md) | fixed on this branch | Issue #1955 — Avoid blocking file I/O and subprocess calls inside async functions |
| [1959](solutions/ISSUE-1959.md) | partially fixed | Issue #1959 — v0.3.0: parakeet:v3 and canary:180m-flash downloads fail (pinned revisions 404, Parakeet SHA-256 pins don't match) |
| [1966](solutions/ISSUE-1966.md) | needs platform | Issue #1966 — Windows: a command returns ok=true and delivers no input |
| [1973](solutions/ISSUE-1973.md) | triage | Issue #1973 — macOS: optionally duck system output while push-to-talk is active |
| [1977](solutions/ISSUE-1977.md) | needs platform | Issue #1977 — Freefall v0.3.0: PipeWire capture fails on Pop!_OS COSMIC Wayland with "no more output formats" |
| [1981](solutions/ISSUE-1981.md) | fixed on this branch | Issue #1981 — Background can report “nothing ran” after an acknowledged action, and count refusals across a wait |
| [1982](solutions/ISSUE-1982.md) | fixed on this branch | Issue #1982 — Linux Background: instant commands plan pointer/key lines the client always refuses |
| [1994](solutions/ISSUE-1994.md) | triage | Issue #1994 — italian |
| [1995](solutions/ISSUE-1995.md) | triage | Issue #1995 — Freefall v0.3.0 repeatedly stops mid-task, freezes screen capture, and disconnects from brain on macOS |
| [1996](solutions/ISSUE-1996.md) | partially fixed | Issue #1996 — macOS: resolve Swift compiler warnings in Draw.swift, DrawLayer.swift, BuddyModel.swift, and FixtureApp |
| [2000](solutions/ISSUE-2000.md) | fixed on this branch | Issue #2000 — CLI voice exits can leave the run log and task store open when _run_async returns |
| [2018](solutions/ISSUE-2018.md) | needs platform | Issue #2018 — macOS Background mode stops before typing into YouTube search in Brave |
| [2033](solutions/ISSUE-2033.md) | triage | Issue #2033 — After a scroll, early completion can discard a fully parsed answer or question |
| [2034](solutions/ISSUE-2034.md) | needs platform | Issue #2034 — macOS can reuse an element table after the list changes from complete to truncated |
| [2045](solutions/ISSUE-2045.md) | needs platform | Issue #2045 — macOS shows the same sharing message for cloud planning and cloud transcription alone |
| [2047](solutions/ISSUE-2047.md) | needs platform | Issue #2047 — Speak replies is silent for Guide responses although voice test works |
| [2048](solutions/ISSUE-2048.md) | triage | Issue #2048 — Return after `type` always asks for confirmation, even in Chrome's address bar |
| [2049](solutions/ISSUE-2049.md) | fixed on this branch | Issue #2049 — A TLS error on the model call (`ssl.SSLError`) ends the task with no retry |
| [2050](solutions/ISSUE-2050.md) | needs platform | Issue #2050 — Switching to Anthropic and saving the key leaves the brain stopped until Freefall is relaunched |
| [2051](solutions/ISSUE-2051.md) | fixed | ISSUE-2051: `open "/System/Applications/TextEdit.app"` fails with `open_not_found` and a misleading hint |
| [2059](solutions/ISSUE-2059.md) | partially fixed | Issue #2059 — Parakeet v3 and Canary downloads fail: pinned Hugging Face revisions return 404 |
| [2067](solutions/ISSUE-2067.md) | triage | Issue #2067 — 能不能支持自定义API来源 |
| [2069](solutions/ISSUE-2069.md) | needs platform | Issue #2069 — Windows: the UIA readback reports type_not_delivered after the text has arrived |
| [2070](solutions/ISSUE-2070.md) | fixed on this branch | Issue #2070 — Boolean env vars silently turn safety settings off on a typo |
| [2071](solutions/ISSUE-2071.md) | fixed on this branch | Issue #2071 — TOML config accepts nan/inf floats, risk_threshold = nan disables confirmations |
| [2072](solutions/ISSUE-2072.md) | fixed on this branch | Issue #2072 — Catalog 16 MB limit checked after the whole body is downloaded |
| [2073](solutions/ISSUE-2073.md) | fixed on this branch | Issue #2073 — post_json raises raw JSONDecodeError on a 2xx non-JSON response |
| [2074](solutions/ISSUE-2074.md) | fixed on this branch | Issue #2074 — Short proxy passwords are not scrubbed outside URL form |
| [2082](solutions/ISSUE-2082.md) | triage | Issue #2082 — An instant scroll can report done on a pre-input frame when its metadata arrives late |
| [2088](solutions/ISSUE-2088.md) | fixed | ISSUE-2088: Everyday benchmark counts opening another app or folder as a correct TextEdit refusal |
| [2091](solutions/ISSUE-2091.md) | triage | Issue #2091 — Every task fails in ~1–2 s with 0 actions, brain never receives it (macOS 27.0.1) |
| [2100](solutions/ISSUE-2100.md) | needs platform | Issue #2100 — macOS Settings pane headings overlap controls while scrolling |
| [2101](solutions/ISSUE-2101.md) | triage | Issue #2101 — macOS: Let users change the push-to-talk shortcut from Voice settings |
| [2106](solutions/ISSUE-2106.md) | triage | Issue #2106 — 可以加入中文简体的汉化吗,完全看不懂界面上的意思 |
| [2112](solutions/ISSUE-2112.md) | needs platform | Issue #2112 — [Linux] Background mode cannot type into Chrome web pages: `EditableText.InsertText` is UnknownMethod |
| [2113](solutions/ISSUE-2113.md) | fixed on this branch | Issue #2113 — [Linux] Background-mode prompt asks for clicks and key presses, which the Linux client refuses, and the first refusal ends the task |
| [2114](solutions/ISSUE-2114.md) | fixed | ISSUE-2114: [bug] Linux install script fails because of a false positive in its own leak check |
| [2124](solutions/ISSUE-2124.md) | fixed | ISSUE-2124: [bug] ChatGPT provider sign-in fails on macOS with nvm-installed Codex CLI |
| [2125](solutions/ISSUE-2125.md) | triage | ISSUE-2125: Azure provider |
| [2131](solutions/ISSUE-2131.md) | needs-platform | ISSUE-2131: Windows voice confirm dialog does not close |
| [2137](solutions/ISSUE-2137.md) | needs-platform | ISSUE-2137: [bug] macOS: clicks on sidebar and buttons don't work; navigation via hotkey works |
| [2156](solutions/ISSUE-2156.md) | triage | ISSUE-2156: huggingface.co connectivity breaks chatgpt: (parakeet) — every request raises |
| [2161](solutions/ISSUE-2161.md) | fixed | ISSUE-2161: Right-side modifier keys accepted by the brain, rejected by the macOS client |
| [2164](solutions/ISSUE-2164.md) | community | ISSUE-2164: Windows: new architecture and UIA-based sidecar for input injection |
| [2165](solutions/ISSUE-2165.md) | community | ISSUE-2165: gvxvx |
| [2171](solutions/ISSUE-2171.md) | needs-platform | ISSUE-2171: Only the first word of a voice prompt reaches the brain in Live mode on macOS |
| [2173](solutions/ISSUE-2173.md) | needs-platform | ISSUE-2173: Freefall Windows crashes with KeyError 'cmd_id' when a plan ends with draw/stroke lines |
| [2178](solutions/ISSUE-2178.md) | needs-platform | ISSUE-2178: Windows typing action interrupted when it reaches the end of a text input |
| [2179](solutions/ISSUE-2179.md) | needs-platform | ISSUE-2179: [bug] Black screen with cursor but no controls (CachyOS, Wayland) |
| [2180](solutions/ISSUE-2180.md) | question | ISSUE-2180: Turkish language support? |
| [2194](solutions/ISSUE-2194.md) | fixed | ISSUE-2194: [bug] ChatGPT provider fails on Windows: `ownership_issue()` rejects `os.getuid()` and discovery misses `codex.cmd` |
| [2200](solutions/ISSUE-2200.md) | fixed | ISSUE-2200: Warnings-as-errors run fails: unclosed `sqlite3.Connection` in `test_mcp_task_outcome` |
| [2206](solutions/ISSUE-2206.md) | fixed | ISSUE-2206: [bug] README: roadmap is outdated |
| [2210](solutions/ISSUE-2210.md) | needs-info | ISSUE-2210: Can't open Freefall after installing |
| [2231](solutions/ISSUE-2231.md) | triage | Option to change delay between typed characters, add recommended superhuman but safe option |
| [2234](solutions/ISSUE-2234.md) | triage | Option to force background mode to bring recognized terminal apps to the front and refuse input unless the terminal is frontmost with an on-screen window |
| [2251](solutions/ISSUE-2251.md) | fixed on this fork | Gemini Computer Use: magnitude_in_pixels is rescaled as if it were a 0-999 value |
| [2252](solutions/ISSUE-2252.md) | fixed on this fork | Fast path: a camelCase element name hides both the risk words and the sensitive field words |
| [2253](solutions/ISSUE-2253.md) | fixed on this fork | test_gate_backtracking: the 10 ms absolute cap fails on commodity hardware while every linearity check passes |
| [2268](solutions/ISSUE-2268.md) | fixed on this fork | run_task(mode=...) changes the session mode permanently, with no idle check and nothing told to the app |
| [2269](solutions/ISSUE-2269.md) | already fixed on main | A Linux `freefall run` is gated and planned as macOS, so ctrl+w and ctrl+q are allowed without a confirmation |
| [2273](solutions/ISSUE-2273.md) | triage | Shift+Delete is confirmed only when the brain itself runs on Windows, not when the session is Windows |
| [2274](solutions/ISSUE-2274.md) | needs a platform | ax.query honours the brain's `app` in a session without a target, which its own comment and the schema both say it does not |
| [2275](solutions/ISSUE-2275.md) | needs a platform | The brain's owner token stays readable in its environment block after take_owner_token pops it |
| [2279](solutions/ISSUE-2279.md) | triage | Consider adding more collaborators to help review PRs |
| [2280](solutions/ISSUE-2280.md) | fixed on this fork | test_acting_lock: on Windows the lock is released a moment after the holder dies, not at once, so a clean checkout fails |
| [2283](solutions/ISSUE-2283.md) | triage | The everyday requests bench loses a different case most runs on Windows, so the default suite is red about half the time |
| [2285](solutions/ISSUE-2285.md) | needs a platform | macOS: Freefall.app crashes (SIGSEGV in CoreAudio IO thread) in MicStreamer.stop() when the talk key is released |
| [2286](solutions/ISSUE-2286.md) | fixed on this fork | Separate brain can hide a remote self-hosted endpoint from disclosure and consent |
| [2288](solutions/ISSUE-2288.md) | needs info | MCP Drive unavailable and Background typing denied with foreground TextEdit (macOS) |
| [2290](solutions/ISSUE-2290.md) | fixed on this fork | The confirmation floor covers send, delete and pay but not credentials, though its own comment says it does |
| [2291](solutions/ISSUE-2291.md) | needs info | Freefall v0.3.0: Return/Enter blocked by safety gate in Drive and Background modes |
| [2294](solutions/ISSUE-2294.md) | triage | macOS 0.3.0: Background mode failed 5 of 5 simple tasks with claude-haiku-5-5 (Calculator, TextEdit) |
| [2297](solutions/ISSUE-2297.md) | needs a platform | [Linux/Wayland] Background mode fails on Hyprland: An app id is required |
| [2298](solutions/ISSUE-2298.md) | fixed on this fork | Change gate: a control-sized change is never reported, so a click that worked is fed back as doing nothing |
| [2301](solutions/ISSUE-2301.md) | triage | A carriage return in a planner line rewrites the confirmation prompt the user reads |
| [2311](solutions/ISSUE-2311.md) | fixed on this fork | Close the temporary timing log in the doctor data-folder test |
| [2315](solutions/ISSUE-2315.md) | fixed on this fork | Everyday requests can score an unfinished calculation as correct |
| [2321](solutions/ISSUE-2321.md) | fixed on this fork | serve --only-named-hosted: a downloaded speech model is used only as a silent fallback |
| [2323](solutions/ISSUE-2323.md) | triage | RFC: Opt in to confirmation when the configured risk decider is unavailable |
| [2328](solutions/ISSUE-2328.md) | needs info | Drive click/focus failure on macOS |
| [2331](solutions/ISSUE-2331.md) | needs info | Not opening |
| [2333](solutions/ISSUE-2333.md) | fixed on this fork | EnergyVAD can count a 60 ms tone as 90 ms of speech depending on PCM chunk boundaries |
| [2334](solutions/ISSUE-2334.md) | fixed on this fork | Text I/O without encoding= fails on a non-UTF-8 Windows locale (GBK): inventory |
| [2342](solutions/ISSUE-2342.md) | triage | Read-only event stream for local programs (captions, overlays, avatars) |
| [2343](solutions/ISSUE-2343.md) | triage | Notes for every app: per-app notes that apply in any app |
| [2344](solutions/ISSUE-2344.md) | needs a platform | Speak replies with the Default voice is silent for a reply in another language than the Mac's |
| [2350](solutions/ISSUE-2350.md) | needs a platform | macOS: no way back from "Stopped" after Esc twice except talking or typing a request |
| [2351](solutions/ISSUE-2351.md) | needs a platform | macOS: screen picture stays frozen after locking and unlocking the Mac |
| [2353](solutions/ISSUE-2353.md) | triage | Linux preview: local model (Ollama) times out on non-instant commands; no GUI/app visible |
| [2357](solutions/ISSUE-2357.md) | needs a platform | Windows MSI installer has no option to choose the installation directory |
| [2361](solutions/ISSUE-2361.md) | needs info | open |
| [2365](solutions/ISSUE-2365.md) | triage | Use the Grok subscription the way ChatGPT plan works |
| [2371](solutions/ISSUE-2371.md) | needs a platform | Free Fall not working for Catchyos niri |
| [2379](solutions/ISSUE-2379.md) | needs a platform | Drive mode unavailable on macOS 26/27 — CGPreflightPostEventAccess() stays false (app never calls CGRequestPostEventAccess) |
| [2387](solutions/ISSUE-2387.md) | needs info | Freefall |
| [2389](solutions/ISSUE-2389.md) | triage | Support Live mode with text/vision-only models via an on-device voice bridge (e.g. OpenCode Go + DeepSeek) |
| [2392](solutions/ISSUE-2392.md) | triage | [Linux/Hyprland] Background mode: Hyprland ignores preferred_trigger, stop-shortcut never binds (root cause confirmed, hyprwm#312) |
| [2393](solutions/ISSUE-2393.md) | needs a platform | Windows Installation Process Is Slow and Lacks Clear System Requirements |
| [2398](solutions/ISSUE-2398.md) | needs info | free fall |
| [2399](solutions/ISSUE-2399.md) | fixed on this fork | [Windows] Brain aborts task on stale / UIA element errors instead of re-observing (Firefox heavily affected) |
| [2404](solutions/ISSUE-2404.md) | needs a platform | Windows: Background mode type does nothing in Windows 11 Notepad (agent loops until "stuck") |
| [2406](solutions/ISSUE-2406.md) | fixed on this fork | Task events can finish the wrong task by truncating fractional IDs, and oversized IDs reach SQLite |
| [2412](solutions/ISSUE-2412.md) | triage | Question: Timeline for full Windows and Linux support? |
| [2417](solutions/ISSUE-2417.md) | needs a platform | [Linux/Wayland] Background mode fails on Ubuntu GNOME (no Xorg session): "An app id is required" |
| [2418](solutions/ISSUE-2418.md) | needs a platform | Linux: background mode gets an empty element table for GTK4 apps (gnome-calculator) on X11 |
| [2419](solutions/ISSUE-2419.md) | fixed on this fork | Close the two in-memory task stores in the cross-session ID test |
| [2453](solutions/ISSUE-2453.md) | fixed on this fork | doctor: false "No model is reachable" for keyless openai-compatible: planner |
| [2470](solutions/ISSUE-2470.md) | already fixed | parakeet v3 Download fails |
| [2476](solutions/ISSUE-2476.md) | fixed on this fork | StreamGuard.feed falsely diverges or counts repeats on empty Delta chunks |
| [2487](solutions/ISSUE-2487.md) | triage | [Windows] v0.3.0 immediately fails with `bad_event: Invalid event or busy session` using Gemini (even with `--fake`) |
| [2488](solutions/ISSUE-2488.md) | needs platform | macOS: Freefall crashes while acting on its own settings in Background mode |
| [2497](solutions/ISSUE-2497.md) | needs platform | Windows MSI: bundle the `local-stt` extra so on-device speech models can run |
| [2500](solutions/ISSUE-2500.md) | triage | VoiceOver and screen reader accessibility |
| [2511](solutions/ISSUE-2511.md) | fixed on this fork | bench live can count a result first observed after the verification deadline |
| [2513](solutions/ISSUE-2513.md) | fixed on this fork | Gate silent audio in LiveAgent._audio() with existing EnergyVAD |
| [2516](solutions/ISSUE-2516.md) | needs info | saxifani pasta rusher |
| [2524](solutions/ISSUE-2524.md) | fixed on this fork | OpenAI Live can replace the current caption with the previous utterance |
| [2525](solutions/ISSUE-2525.md) | triage | how to become contributer |
| [2526](solutions/ISSUE-2526.md) | needs platform | Clicks reported as "Clicked" but never reach Chrome (Background mode, and Drive mode after `box`) |
| [2527](solutions/ISSUE-2527.md) | fixed on this fork | Gemini retry keeps the smaller output budget after dropping thinkingConfig |
| [2528](solutions/ISSUE-2528.md) | fixed on this fork | Cross-loop HTTP pool test can exit 1 after both loopback requests pass |
