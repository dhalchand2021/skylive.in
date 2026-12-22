"""The Windows MSI installs the tray app, its Start menu shortcut and the CLI."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WXS = ROOT / "clients/windows/packaging/Freefall.wxs"
BUILD = ROOT / "clients/windows/packaging/build-msi.ps1"
CHECK = ROOT / "clients/windows/packaging/check-msi-tray.ps1"
CI = ROOT / ".github/workflows/ci.yml"


def test_the_start_menu_shortcut_launches_the_tray_not_the_cli():
    text = WXS.read_text(encoding="utf-8")
    assert 'Id="ProgramMenuFolder"' in text
    assert 'Id="StartMenuShortcut"' in text
    assert 'Name="Freefall"' in text
    assert "freefall-tray.exe" in text
    assert "freefall-windows.exe" not in text.split("<!-- One Start menu entry")[1]
    assert 'Description="Launch Freefall from the Windows tray"' in text
    assert '<ComponentRef Id="StartMenuShortcut" />' in text


def test_the_msi_builds_and_stages_both_binaries():
    text = BUILD.read_text(encoding="utf-8")
    assert "--bin freefall-windows --bin freefall-tray" in text
    assert "freefall-tray.exe" in text
    assert 'Copy-Item -LiteralPath (Join-Path $Root "clients\\target\\release\\freefall-tray.exe")' in text


def test_the_msi_builds_the_tray_ui_with_node_and_stages_it():
    build = BUILD.read_text(encoding="utf-8")
    assert "npm.cmd ci --no-audit --no-fund" in build
    assert "npm.cmd run typecheck" in build
    assert "npm.cmd run build" in build
    assert '$Ui = Join-Path $Root "clients\\windows\\ui"' in build
    assert 'Join-Path $Stage "bin\\ui"' in build
    assert (ROOT / "clients/windows/ui/package-lock.json").is_file()
    package = json.loads((ROOT / "clients/windows/ui/package.json").read_text(encoding="utf-8"))
    assert package["dependencies"]["react"] == "19.3.1"
    assert package["devDependencies"]["tailwindcss"] == "4.3.5"
    assert package["dependencies"]["@ui-sdk/react"] == "0.1.0-beta.13"
    assert package["dependencies"]["motion"] == "15.0.3"
    lock = json.loads((ROOT / "clients/windows/ui/package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"][""]["dependencies"]["motion"] == "15.0.3"
    assert lock["packages"]["node_modules/motion"]["version"] == "15.0.3"
    assert lock["packages"]["node_modules/framer-motion"]["version"] == "15.0.3"
    assert "node_modules/" in (ROOT / ".gitignore").read_text(encoding="utf-8")


def test_the_tray_ui_moves_with_liquid_glass_springs():
    app = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    assert "from 'motion/react'" in app
    assert 'layoutId="onboarding-tab"' in app
    assert "visualDuration" in app
    assert "useReducedMotion" in app
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    assert "motion/react" in readme and "SPRINGS.slide" in readme


def test_the_tray_dialogs_are_webview2_windows_hosting_the_page():
    cargo = (ROOT / "clients/windows/Cargo.toml").read_text(encoding="utf-8")
    assert 'wry = "=0.58.2"' in cargo
    assert 'raw-window-handle = "=0.6.2"' in cargo
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    assert '"freefall".to_string()' in web
    assert "with_ipc_handler(handler)" in web
    assert "with_theme(" in web
    assert "--disable-background-networking" in web
    assert "FREEFALL_UI_BROWSER_ARGS" in web
    lock = (ROOT / "clients/Cargo.lock").read_text(encoding="utf-8")
    assert 'name = "wry"\nversion = "0.58.2"' in lock
    assert 'name = "raw-window-handle"\nversion = "0.6.2"' in lock
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    assert "WebView2" in readme and "React 19" in readme
    assert "clients/windows/ui" in readme and "bin\\ui" in readme


def test_ci_proves_the_clean_x64_msi_install():
    ci = CI.read_text(encoding="utf-8")
    assert "clients/windows/packaging/check-msi-tray.ps1" in ci
    check = CHECK.read_text(encoding="utf-8")
    for step in [
        "clean x64 MSI install",
        "Start menu launches",
        "Demo needs no key or network",
        "one instance per user",
        "Stop, Retry",
        "Quit stops only the child brain",
        "separately started brain",
        "clean uninstall",
    ]:
        assert step in check, step
    assert "msiexec.exe" in check
    assert "Get-NetTCPConnection" in check
    assert "fake:demo" in check
    assert "already running (not managed by Freefall)" in check
    assert "--fake --text" in check
    assert "ok=true" in check
    # The dialogs are WebView2 pages: the proof drives them over the loopback
    # DevTools protocol instead of Win32 edit and button controls.
    assert "FREEFALL_UI_BROWSER_ARGS" in check
    assert "$CdpPort = 9222" in check
    assert '"--remote-debugging-port=$CdpPort"' in check
    assert "Runtime.evaluate" in check
    assert "Invoke-PageClick" in check
    assert "Set-AskText" in check
    assert "EditControl" not in check
    assert "BM_CLICK" not in check
    # The proof reads the disclosure gate: Continue waits until the disclosure
    # is accepted, and a new recipient asks again.
    for needle in [
        "Data goes to OpenRouter",
        "Test-PageButton",
        "Click-Disclosure",
        "New since you last agreed: OpenAI.",
        "You agreed: Freefall may send to OpenAI.",
    ]:
        assert needle in check, needle


def test_the_windows_app_keeps_keys_in_the_credential_manager():
    creds = (ROOT / "clients/windows/src/credentials.rs").read_text(encoding="utf-8")
    assert 'TARGET_PREFIX: &str = "Freefall|"' in creds
    for call in ["CredWriteW", "CredReadW", "CredDeleteW", "CRED_TYPE_GENERIC", "CRED_PERSIST_LOCAL_MACHINE"]:
        assert call in creds, call
    cargo = (ROOT / "clients/windows/Cargo.toml").read_text(encoding="utf-8")
    assert "Win32_Security_Credentials" in cargo
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    assert "Windows Credential Manager" in readme and "Freefall|OPENAI_API_KEY" in readme
    assert "FREEFALL_APP_KEYS" in readme
    assert "an external brain" in readme or "A brain\nsomeone else started gets none of them" in readme


def test_the_windows_setup_rules_mirror_the_brain():
    sharing = (ROOT / "clients/windows/src/sharing.rs").read_text(encoding="utf-8")
    for name in ["OpenRouter", "OpenAI", "Anthropic", "Gemini", "DeepSeek", "Local", "ChatGPT plan", "Demo"]:
        assert f'name: "{name}"' in sharing, name
    for spec in ["structured:", "openai:gpt-6-luna", "jev:openrouter:typesafe/jev-1.14", "TYPESAFE_API_KEY"]:
        assert spec in sharing, spec
    assert "TUNNEL_ACCOUNT" in sharing and "FREEFALL_TUNNEL_TOKEN" in sharing
    assert "fn external_brain_note" in sharing
    setup = (ROOT / "src/freefall/setup.py").read_text(encoding="utf-8")
    for name in ["OpenRouter", "ChatGPT plan", "TYPESAFE_API_KEY"]:
        assert name in setup, name
    accounts = (ROOT / "src/freefall/accounts.py").read_text(encoding="utf-8")
    assert "MCP_AGENTS" in accounts and "cloudflared" in accounts and "tunnel_issue" in accounts


def test_the_msi_bundles_inter_for_the_tray_look():
    build = BUILD.read_text(encoding="utf-8")
    # The typeface is listed by literal path: a checkout whose path holds [ ]
    # must not be read as a wildcard.
    assert 'Get-ChildItem -LiteralPath (Join-Path $Here "fonts") -Filter "Inter-*.otf"' in build
    assert "OFL.txt" in build
    for name in ("Inter-Regular.otf", "Inter-Medium.otf", "Inter-SemiBold.otf"):
        assert (ROOT / "clients/windows/packaging/fonts" / name).is_file(), name
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    assert "Liquid Glass" in readme and "Inter" in readme


def test_windows_sharing_picks_a_display_or_private_app_and_shows_the_scope():
    sharing = (ROOT / "clients/windows/src/sharing.rs").read_text(encoding="utf-8")
    assert "pub fn menu_bar_title" in sharing
    assert '"Screen → {}"' in sharing
    assert '"Private: {a} → {}"' in sharing
    assert '"Shared with {} when you ask"' in sharing
    assert '"Private: only {a}, stays on this PC"' in sharing
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    assert "pub fn scope_title" in tray
    for line in ["display=", "private=", "exclude="]:
        assert line in tray, line
    win_tray = (ROOT / "clients/windows/src/win/tray.rs").read_text(encoding="utf-8")
    for needle in ["CMD_DISPLAY_BASE", "CMD_APP_BASE", "picker_displays", "picker_apps", "pick_scope"]:
        assert needle in win_tray, needle
    app = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in ["displays?:", "apps?:", "Whole screen", "Private: {name}", "private: privateApp"]:
        assert needle in app, needle
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    assert '"displays": displays' in web and '"apps": apps' in web
    gate = (ROOT / "clients/core/src/gate.rs").read_text(encoding="utf-8")
    assert "pub struct FrameGate" in gate and "pub const THRESHOLD: i32 = 6" in gate
    privacy = (ROOT / "clients/core/src/privacy.rs").read_text(encoding="utf-8")
    assert "pub fn plan_capture_excluding" in privacy and "ExcludedTarget" in privacy
    check = CHECK.read_text(encoding="utf-8")
    for needle in ["Whole screen", "Shares display 1", "Sharing: Stays on this PC"]:
        assert needle in check, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in ["--display N", "--exclude-app", "changed_rect", "Frame change gate", "Display 1 (1920×1080)"]:
        assert needle in readme, needle


def test_windows_input_modes_are_opt_in_and_confirmations_wait_or_deny():
    runner = (ROOT / "clients/core/src/runner.rs").read_text(encoding="utf-8")
    assert "--drive-consent" in runner
    assert "drive mode needs --drive-consent" in runner
    session = (ROOT / "clients/core/src/session.rs").read_text(encoding="utf-8")
    for needle in [
        "PendingConfirm",
        "pub fn publish_state",
        "replace_selection",
        "fn select_all",
        "ax-select-all",
        "ax-value",
        "pub fn answer_confirm",
    ]:
        assert needle in session, needle
    lines = (ROOT / "clients/core/src/lines.rs").read_text(encoding="utf-8")
    assert "Copy {" in lines and '"copy"' in lines
    backend = (ROOT / "clients/core/src/backend.rs").read_text(encoding="utf-8")
    for needle in ["pub trait Desktop", "pub trait Clipboard", "OpenKind", "resolve_open", "set_pointer_speed"]:
        assert needle in backend, needle
    safety = (ROOT / "clients/core/src/safety.rs").read_text(encoding="utf-8")
    assert "Ask," in safety and "pub fn confirm_wait" in safety
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    for needle in ["drive_consent", "pointer_speed", "pub fn input_mode", "pub fn confirm_policy"]:
        assert needle in tray, needle
    agent = (ROOT / "clients/windows/src/agent.rs").read_text(encoding="utf-8")
    for needle in ["ConfirmPrompt", "fn sync_confirm", "fn sync_state", "Background needs a target app"]:
        assert needle in agent, needle
    input_rs = (ROOT / "clients/windows/src/win/input.rs").read_text(encoding="utf-8")
    for needle in ["pointer::lane", "probe::protected", "foreground_protected", "probe::integrity"]:
        assert needle in input_rs, needle
    for name in ["open.rs", "pointer.rs", "integrity.rs", "win/desktop.rs", "win/clipboard.rs"]:
        assert (ROOT / "clients/windows/src" / name).is_file(), name
    pointer = (ROOT / "clients/windows/src/pointer.rs").read_text(encoding="utf-8")
    assert "pub fn lane" in pointer and "STEP_PT" in pointer and "pub fn pointer_points" in pointer
    integrity = (ROOT / "clients/windows/src/integrity.rs").read_text(encoding="utf-8")
    assert "pub fn protected" in integrity and "protected_target:" in integrity
    open_rs = (ROOT / "clients/windows/src/open.rs").read_text(encoding="utf-8")
    assert "ShellExecuteW" in (ROOT / "clients/windows/src/win/desktop.rs").read_text(encoding="utf-8")
    assert "pub fn resolve" in open_rs and "pub fn absolute" in open_rs
    app = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "Allow Drive mode",
        "Pointer speed",
        "Ask before acting",
        "type: 'confirm'",
        "function ConfirmBar",
        "private: privateApp",
        "pointer_speed: pointerSpeed",
    ]:
        assert needle in app, needle
    check = CHECK.read_text(encoding="utf-8")
    for needle in [
        "Input mode",
        "Allow Drive mode: Off",
        "Pointer speed",
        "Ask before acting: On",
        'Test-PageButton "onboarding" "Drive" "disabled"',
    ]:
        assert needle in check, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in [
        "--drive-consent",
        "protected_target",
        "Pointer speed",
        "Allow Drive mode",
        "client.state",
        "copy X Y W H",
        "replacement_unverified",
    ]:
        assert needle in readme, needle


def test_windows_drawings_companion_and_answer_cards():
    draw = (ROOT / "clients/core/src/draw.rs").read_text(encoding="utf-8")
    for needle in [
        "pub enum DrawShape",
        "pub struct DrawSpec",
        "pub struct DrawBoard",
        "pub fn asks_for_secret",
        "pub fn strip_links",
        "pub fn for_insert",
        "pub fn secure_covers",
        "pub fn place(",
        "pub fn check_bounds",
        "pub fn hit_test",
        "pub fn card_layout",
        "pub fn physical_rect",
        "pub fn display_for",
        "pub fn panel_local",
        "pub fn clip_to",
        "MAX_ON_SCREEN",
        "MAX_KEPT",
        "MIN_ALPHA",
    ]:
        assert needle in draw, needle
    lines = (ROOT / "clients/core/src/lines.rs").read_text(encoding="utf-8")
    for needle in ["Draw(DrawSpec)", "ClearInk", "PointElement", '"clear"', "fn parse_point"]:
        assert needle in lines, needle
    protocol = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "clients/protocol/src").glob("*.rs")))
    for needle in ["pub struct AnswerInsert", "pub struct DrawEvent", '"draw"', "CAP_DRAW_VISIBLE"]:
        assert needle in protocol, needle
    backend = (ROOT / "clients/core/src/backend.rs").read_text(encoding="utf-8")
    for needle in [
        "pub trait Overlay",
        "pub enum OverlayEvent",
        "pub struct OverlayView",
        "pub struct NoOverlay",
        "fn secure_fields",
        "fn target_at",
        "fn write_text",
    ]:
        assert needle in backend, needle
    session = (ROOT / "clients/core/src/session.rs").read_text(encoding="utf-8")
    for needle in [
        "fn run_draw",
        "fn insert_refusal",
        "pub fn insert_answer",
        "pub fn poll_overlay",
        "pub fn refresh_overlay",
        "pub fn clear_drawings",
        "off_target_app: Private mode inserts only into",
        "draw_paused: the user turned drawing off",
        "draw_secure_field: never drawn over a password field",
        "AnswerInsert",
        "DrawEvent",
        "pub fn board",
    ]:
        assert needle in session, needle
    fake = (ROOT / "clients/core/tests/session_fake.rs").read_text(encoding="utf-8")
    for needle in [
        "fn guide_draws_and_points_with_zero_posted_input",
        "fn drawings_never_cover_password_fields_and_pause_when_turned_off",
        "fn answer_copy_and_insert_go_through_the_safety_gate_and_private_target",
        "fn element_drawings_follow_the_bound_app_and_its_password_fields",
        "fn draw_capabilities_follow_full_screen_and_drawings_visibility",
        "the_board_limits_kept_and_old_drawings",
    ]:
        assert needle in fake, needle
    overlay = (ROOT / "clients/windows/src/win/overlay.rs").read_text(encoding="utf-8")
    for needle in [
        "impl Overlay for WinOverlay",
        "UpdateLayeredWindow",
        "CreateDIBSection",
        "DrawTextW",
        "SetWindowDisplayAffinity",
        "WDA_EXCLUDEFROMCAPTURE",
        "WDA_NONE",
        "WS_EX_LAYERED",
        "WS_EX_TRANSPARENT",
        "GetAsyncKeyState",
        "fn render_panel",
        "fn draw_companion",
        "fn draw_pointer",
    ]:
        assert needle in overlay, needle
    ax = (ROOT / "clients/windows/src/win/ax.rs").read_text(encoding="utf-8")
    assert "fn secure_fields" in ax and "fn secure_walk" in ax
    desktop = (ROOT / "clients/windows/src/win/desktop.rs").read_text(encoding="utf-8")
    assert "fn target_at" in desktop and "WindowFromPoint" in desktop
    clipboard = (ROOT / "clients/windows/src/win/clipboard.rs").read_text(encoding="utf-8")
    assert "fn write_text" in clipboard and "CF_UNICODETEXT" in clipboard
    agent = (ROOT / "clients/windows/src/agent.rs").read_text(encoding="utf-8")
    for needle in ["poll_overlay", "refresh_overlay", "cfg.drawings", "cfg.drawings_visible"]:
        assert needle in agent, needle
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    assert "pub drawings" in tray and "pub drawings_visible" in tray
    app = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "Let Freefall draw on my screen",
        "Let the model see its drawings",
        "drawings_visible: drawingsVisible",
    ]:
        assert needle in app, needle
    check = CHECK.read_text(encoding="utf-8")
    for needle in [
        "Let Freefall draw on my screen: On",
        "Let the model see its drawings: On",
        "drawing toggles: drawings and their visibility",
    ]:
        assert needle in check, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in [
        "Drawing, the companion and Guide",
        "draw_secure_field",
        "draw_paused",
        "draw_limit",
        "off_target_app",
        "WDA_EXCLUDEFROMCAPTURE",
        "draw.event",
        "CF_UNICODETEXT",
    ]:
        assert needle in readme, needle


def test_windows_voice_push_to_talk_spoken_replies_and_speech_models():
    voice = (ROOT / "clients/core/src/voice.rs").read_text(encoding="utf-8")
    for needle in [
        "pub fn audio_level",
        "pub fn classify_brain_error",
        "pub fn audio_line",
        "pub enum AudioStartError",
        "pub enum SpeechModelState",
        "pub struct SpeechModels",
        "LOCAL_SPEECH_MODELS",
        "CLOUD_VOICES",
        "MAX_TALK_S",
        "removal_error",
    ]:
        assert needle in voice, needle
    protocol = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "clients/protocol/src").glob("*.rs")))
    assert "pub struct InputAudioEnd" in protocol
    assert '"voice.out"' in protocol
    spec = (ROOT / "protocol/freefall-protocol.v1.json").read_text(encoding="utf-8")
    assert '"InputAudioEnd"' in spec and '"pointer"' in spec
    backend = (ROOT / "clients/core/src/backend.rs").read_text(encoding="utf-8")
    for needle in [
        "pub trait Speech",
        "pub trait AudioInput",
        "pub struct NoSpeech",
        "pub struct NoAudio",
        "pub mic_level",
    ]:
        assert needle in backend, needle
    session = (ROOT / "clients/core/src/session.rs").read_text(encoding="utf-8")
    for needle in [
        "pub fn poll_talk",
        "pub fn talking",
        "pub fn take_voice_note",
        "pub fn test_voice",
        "INPUT_AUDIO_END",
        "cfg.voice",
        "cfg.microphone",
    ]:
        assert needle in session, needle
    fake = (ROOT / "clients/core/tests/session_fake.rs").read_text(encoding="utf-8")
    for needle in [
        "fn push_to_talk_sends_audio_frames_ends_with_the_pointer_and_shows_the_level",
        "fn spoken_replies_are_off_by_default_and_speak_when_turned_on",
        "fn microphone_permission_and_missing_device_read_distinctly_and_keep_typed_ask",
        "fn an_empty_push_to_talk_still_ends_and_silence_and_failures_read_distinctly",
        "fn spoken_and_typed_requests_share_one_session_and_never_drop_a_running_task",
        "fn a_stopped_session_ignores_the_talk_key_and_stops_release_audio",
    ]:
        assert needle in fake, needle
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "pub struct Shortcut",
        "pub enum VoiceEngine",
        "pub talk_key",
        "pub microphone",
        "pub voice_engine",
        "pub voice_name",
        "pub fn speech_model_command",
        "pub const TEST_REPLY_TEXT",
        "fn voice_settings_default_off_and_round_trip",
        "fn the_speech_model_command_runs_status_install_and_remove",
    ]:
        assert needle in tray, needle
    hooks = (ROOT / "clients/windows/src/hooks.rs").read_text(encoding="utf-8")
    for needle in ["pub struct TalkFilter", "fn the_talk_chord_is_not_user_input_but_ctrl_c_and_esc_still_are"]:
        assert needle in hooks, needle
    audio = (ROOT / "clients/windows/src/win/audio.rs").read_text(encoding="utf-8")
    for needle in [
        "impl AudioInput for WinAudioInput",
        "microphone_allowed",
        "pub fn talk_held",
        "pub fn input_devices",
        "pub fn local_voices",
        "pub fn open_microphone_settings",
        "ConsentStore",
        "waveInOpen",
        "GetAsyncKeyState",
    ]:
        assert needle in audio, needle
    speech = (ROOT / "clients/windows/src/win/speech.rs").read_text(encoding="utf-8")
    for needle in [
        "impl Speech for WinSpeech",
        "pub fn play_once",
        "SPF_PURGEBEFORESPEAK",
        "WinHttpOpenRequest",
        "api.openai.com",
        "gpt-4o-mini-tts",
        "waveOutOpen",
        "waveOutReset",
    ]:
        assert needle in speech, needle
    speechmodel = (ROOT / "clients/windows/src/win/speechmodel.rs").read_text(encoding="utf-8")
    for needle in ["pub fn start", "pub fn poll", "pub fn cancel"]:
        assert needle in speechmodel, needle
    agent = (ROOT / "clients/windows/src/agent.rs").read_text(encoding="utf-8")
    for needle in ["TalkPoll", "poll_talk(held)", "fn sync_voice", "voice_note", "talk_key"]:
        assert needle in agent, needle
    wtray = (ROOT / "clients/windows/src/win/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "fn sync_speech",
        "fn start_speech_job",
        "speechCancel",
        "openMicSettings",
        "testVoice",
        "play_once",
    ]:
        assert needle in wtray, needle
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    for needle in [
        '"listening"',
        '"talk_key"',
        '"voice_note"',
        '"cloud_voices"',
        "speech.snapshot_json()",
        "pub(crate) fn speech",
    ]:
        assert needle in web, needle
    app = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "Hold to talk",
        "Microphone",
        "Speech to text",
        "Whisper on this PC",
        "Also speak replies",
        "Play a test reply",
        "Open microphone settings",
        "speechInstalled",
        "talk_key: talkKey",
        "voice_engine: voiceEngine",
        "voice_name: voiceName",
        "Hold ${status?.talk_key ?? 'Ctrl+Space'} to talk",
    ]:
        assert needle in app, needle
    setup = (ROOT / "src/freefall/setup.py").read_text(encoding="utf-8")
    for needle in ["def microphone_permission", "ConsentStore", "NonPackaged", "hold the talk key"]:
        assert needle in setup, needle
    build = (ROOT / "clients/windows/packaging/build-msi.ps1").read_text(encoding="utf-8")
    assert "import freefall, numpy, onnx_asr, onnxruntime" in build
    # The on-device speech extra (local-stt) is in the Windows lock, as in the DMG.
    tool = (ROOT / "scripts/dmg_brain.py").read_text(encoding="utf-8")
    assert '"windows": (WINDOWS_LOCK, "x86_64-pc-windows-msvc", "win32", BRAIN_EXTRAS, WINDOWS_PY_MINOR)' in tool
    check = CHECK.read_text(encoding="utf-8")
    for needle in [
        "Hold to talk",
        "Parakeet v3",
        "Whisper on this PC",
        "Open microphone settings",
        "Also speak replies",
        "Play a test reply",
        "spoken replies to turn off again",
    ]:
        assert needle in check, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in [
        "Voice: push to talk and spoken replies",
        "talk_key",
        "speech-model install",
        "voice.out",
        "TEST_REPLY_TEXT",
        "input.audio.end",
        "local-stt",
    ]:
        assert needle in readme, needle


def test_windows_live_voice_screen_benchmark_and_tray_preview():
    protocol = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "clients/protocol/src").glob("*.rs")))
    for needle in [
        "pub const CAPABILITIES: [&str; 5]",
        '"live"',
        "pub struct LiveStart",
        "pub struct LiveState",
        "pub struct LiveTranscript",
        "pub struct LiveActivity",
        "BrainEvent::LiveState",
        "BrainEvent::LiveTranscript",
        "BrainEvent::LiveActivity",
    ]:
        assert needle in protocol, needle
    core = (ROOT / "clients/core/src/session.rs").read_text(encoding="utf-8")
    for needle in [
        "CAPABILITIES[4]",
        "pub fn start_live",
        "pub fn stop_live",
        "pub fn poll_live",
        "LIVE_FRAME_S",
        "ev::LIVE_START",
        "ev::LIVE_STOP",
        "MediaKind::VoiceOut",
        "live_transcripts",
        "live microphone:",
        "live capture",
    ]:
        assert needle in core, needle
    backend = (ROOT / "clients/core/src/backend.rs").read_text(encoding="utf-8")
    for needle in [
        "pub trait AudioOutput",
        "pub struct NoAudioOutput",
        "pub audio_out",
        "fn available(&self) -> bool",
    ]:
        assert needle in backend, needle
    audio = (ROOT / "clients/windows/src/win/audio.rs").read_text(encoding="utf-8")
    for needle in ["pub struct WinAudioOutput", "impl AudioOutput for WinAudioOutput", "waveOut"]:
        assert needle in audio, needle
    agent = (ROOT / "clients/windows/src/agent.rs").read_text(encoding="utf-8")
    for needle in [
        "Command::Live",
        "fn sync_live",
        "fn start_live_now",
        "fn stop_live_now",
        "fn live_consent_missing",
        "pub fn live(&self, on: bool)",
        "Voice stays on this PC: Live is off",
        "Accept the disclosure for",
        "Microphone: on (Live)",
        "Microphone: off",
        "pub live: bool",
        "pub live_detail",
        "pub live_error",
        "pub live_note",
        "pub voice_stays_local",
        "fn live_is_refused_while_local_speech_is_selected",
        "fn live_refuses_a_company_the_disclosure_does_not_cover",
    ]:
        assert needle in agent, needle
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "pub const LIVE_DEFAULT",
        "pub const LIVE_PROVIDERS: [LiveProvider; 2]",
        '"Gemini Live"',
        '"OpenAI Realtime"',
        "LIVE_VENDORS",
        "pub fn live_for_app",
        "pub fn live_provider_named",
        "pub fn live_key",
        "pub live_provider",
        "pub fn live_spec",
        "pub fn voice_stays_local",
        "pub fn recipients_for",
        "pub fn scope_title_for",
        "pub fn brain_key_accounts",
        "fn live_provider_is_supported_and_named_only_when_live",
    ]:
        assert needle in tray, needle
    win_tray = (ROOT / "clients/windows/src/win/tray.rs").read_text(encoding="utf-8")
    for needle in ["CMD_LIVE", 'live" if kind != Kind::Onboarding', "worker.live", "live_provider"]:
        assert needle in win_tray, needle
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    for needle in ['"live"', "live_detail", "live_note", "mic_open", "voice_stays_local", "live_providers"]:
        assert needle in web, needle
    ui = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "DEFAULT_LIVE_PROVIDERS",
        "function LiveToggle",
        'aria-label="Live mode"',
        "post({ type: 'live', on: !live })",
        "Mic on",
        "Sharing:",
        "Gemini Live",
        "OpenAI Realtime",
        "setLiveProvider",
        "Voice stays on this PC: Live is off",
        "live_provider: liveProvider",
    ]:
        assert needle in ui, needle
    fake = (ROOT / "src/freefall/live/fake.py").read_text(encoding="utf-8")
    for needle in ["WINDOWS_FIXTURE_SCRIPT", 'name == "windows-fixture"']:
        assert needle in fake, needle
    bench = (ROOT / "src/freefall/bench_live.py").read_text(encoding="utf-8")
    for needle in [
        "WINDOWS_REQUEST_TEXT",
        "WINDOWS_EXPECT_PRESSED",
        "def default_paths",
        "async def calibrate_client",
        "async def fixture_stop",
        '"--stay"',
        'sys.platform == "win32"',
        '"freefall-fixture"',
    ]:
        assert needle in bench, needle
    cli = (ROOT / "src/freefall/cli.py").read_text(encoding="utf-8")
    assert "bench live requires the macOS app" not in cli
    check = CHECK.read_text(encoding="utf-8")
    for needle in [
        "Live preview",
        "Gemini Live",
        "OpenAI Realtime",
        "Mic on",
        "fixture*1 fps",
        "Microphone: off",
        "Talk while it watches and acts",
        "Live to reconnect",
    ]:
        assert needle in check, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in ["Live: voice and screen", "freefall bench live", "live_provider", "Mic on"]:
        assert needle in readme, needle


def test_the_readme_names_the_tray_lifecycle():
    text = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    assert "freefall-tray" in text
    assert "Try Demo" in text
    assert "no API key" in text and "no network" in text
    assert "instance runs per signed-in user" in text
    assert "stops only the brain child it started" in text


def test_windows_tasks_history_shortcuts_notes_and_memory():
    protocol = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "clients/protocol/src").glob("*.rs")))
    for needle in [
        "pub struct TaskUpdated",
        "pub struct ClockReport",
        "pub struct MemorySet",
        "pub struct TaskAction",
        "pub fn started_by_user",
        "pub fn id_string",
        "BrainEvent::ClockReport",
        "notes_field::deserialize",
    ]:
        assert needle in protocol, needle
    spec = (ROOT / "protocol/freefall-protocol.v1.json").read_text(encoding="utf-8")
    for needle in ['"ClockReport"', '"MemorySet"', '"TaskAction"', '"origin"', '"notes"']:
        assert needle in spec, needle

    session = (ROOT / "clients/core/src/session.rs").read_text(encoding="utf-8")
    for needle in [
        "pub const MAX_MEMORY_CHARS",
        "pub fn set_memory",
        "pub fn send_replay",
        "pub fn activate_task",
        "pub fn dismiss_task",
        "MemorySet",
        "TaskAction",
    ]:
        assert needle in session, needle
    privacy = (ROOT / "clients/core/src/privacy.rs").read_text(encoding="utf-8")
    assert "pub fn frontmost_for_wire" in privacy and "CaptureScope::FullScreen" in privacy
    backend = (ROOT / "clients/core/src/backend.rs").read_text(encoding="utf-8")
    assert "fn app_name" in backend
    fake = (ROOT / "clients/core/tests/session_fake.rs").read_text(encoding="utf-8")
    for needle in [
        "fn task_updates_carry_notes_and_origin_and_clock_reports_decode",
        "fn memory_replay_and_task_actions_go_over_the_wire",
        "fn the_whole_screen_reports_the_frontmost_app_name_for_notes",
    ]:
        assert needle in fake, needle

    history = (ROOT / "clients/windows/src/history.rs").read_text(encoding="utf-8")
    for needle in [
        "pub struct TaskBook",
        "pub struct TaskRecord",
        "pub struct Step",
        "pub struct MemoryStore",
        "pub struct MemoryContents",
        "pub fn remembers",
        "pub fn default_history_path",
        "pub fn default_memory_path",
        "MAX_MEMORY_TASKS",
        "MAX_MEMORY_ENTRY_CHARS",
        "pub fn context",
        "pub fn words",
        "fn a_restarted_brain_starts_a_new_record_for_the_same_task_id",
        "fn steps_and_clocks_ignore_stale_records_from_history",
        "fn memory_keeps_only_user_tasks_with_memory_on_and_outside_demo",
        "fn memory_records_tasks_and_preferences_newest_first_and_caps_them",
        "fn older_history_files_without_run_still_load",
    ]:
        assert needle in history, needle
    notes = (ROOT / "clients/windows/src/app_notes.rs").read_text(encoding="utf-8")
    for needle in [
        "pub struct Answer",
        "pub fn parse",
        "pub fn args",
        "pub fn choices",
        "fn reads_the_brains_answer_and_skips_warnings",
    ]:
        assert needle in notes, needle
    notes_job = (ROOT / "clients/windows/src/win/notesmodel.rs").read_text(encoding="utf-8")
    for needle in ["pub fn start", "pub fn poll", "pub fn cancel"]:
        assert needle in notes_job, needle

    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "pub struct Shortcut",
        "pub open_key",
        "pub stop_key",
        "pub memory",
        "pub fn shortcut_conflict",
        "pub fn notes_command",
        "HISTORY_TITLE",
        "pub const HISTORY_TITLE",
        "fn shortcuts_are_configurable_and_conflicts_are_refused_or_warned",
        "shortcuts_are_configurable_and_conflicts_are_refused_or_warned",
        "--memory-on",
        "Memory is on by default",
    ]:
        assert needle in tray, needle
    cli = (ROOT / "src/freefall/cli.py").read_text(encoding="utf-8")
    assert "--memory-on" in cli and "memory_on=bool" in cli
    setup = (ROOT / "src/freefall/setup.py").read_text(encoding="utf-8")
    assert "def first_run_text" in setup and "memory_on" in setup

    agent = (ROOT / "clients/windows/src/agent.rs").read_text(encoding="utf-8")
    for needle in [
        "Command::ClearMemory",
        "Command::Replay",
        "pub fn clear_memory",
        "pub fn replay",
        "set_memory",
        "send_replay",
        "fn sync_results",
        "fn sync_lists",
        "fn send_memory",
        "history::remembers",
        "BrainEvent::ClockReport",
        "pub history: Vec<TaskRecord>",
        "pub memory_on",
        "pub memory_tasks",
        "pub memory_preferences",
        "pub fn current_task",
        "pub fn recent_tasks",
        "pub fn live(&self, on: bool)",
    ]:
        assert needle in agent, needle
    wtray = (ROOT / "clients/windows/src/win/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "CMD_HISTORY",
        "HOTKEY_OPEN",
        "HOTKEY_STOP",
        "RegisterHotKey",
        "UnregisterHotKey",
        "fn apply_hotkeys",
        "fn show_history",
        "fn sync_notes",
        "fn on_web_message",
        '"history" if kind != Kind::Onboarding',
        '"replay" if kind == Kind::History',
        '"copyLog" if kind == Kind::History',
        '"notes" if kind == Kind::Onboarding',
        '"stop" if kind != Kind::Onboarding',
        "notes_command",
        "clipboard::copy_text",
        "shortcut_conflict",
        "super::web::history",
        "super::web::memory",
        "super::web::notes",
        "super::web::shortcut_notes",
    ]:
        assert needle in wtray, needle
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    for needle in [
        '"steps"',
        '"recent"',
        '"history"',
        "pub(crate) fn history",
        "pub(crate) fn memory",
        "pub(crate) fn notes",
        "pub(crate) fn shortcut_notes",
        "shortcut_notes",
        'Kind::History => "history"',
        '"open_key"',
        '"stop_key"',
    ]:
        assert needle in web, needle
    clipboard = (ROOT / "clients/windows/src/win/clipboard.rs").read_text(encoding="utf-8")
    assert "pub(crate) fn copy_text" in clipboard

    ui = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "function HistoryWindow",
        "Replay in Dry-run",
        "Copy log",
        "Search tasks",
        'role="listbox"',
        "aria-selected",
        "aria-activedescendant",
        "function ShortcutRecorder",
        "Open the command box",
        "Stop everything",
        "Also stop with",
        "Remember my recent tasks and preferences",
        "Clear memory",
        "Notes for one app",
        "Add note",
        "Remove all notes",
        "type: 'notes'",
        "type: 'replay'",
        "type: 'copyLog'",
        "type: 'memory'",
        "type: 'history'",
        "type: 'stop'",
        "function NowSection",
        "function RecentSection",
        "function TaskHistoryRow",
        "Action ${n}",
        "Active steps",
        "Recent tasks",
        "shortcutConflict",
        "shortcutWords",
    ]:
        assert needle in ui, needle
    check = CHECK.read_text(encoding="utf-8")
    for needle in [
        "Memory is on by default",
        "Open the command box",
        "Stop everything",
        "Also stop with",
        "History",
        "Recent",
    ]:
        assert needle in check, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in [
        "Task history, steps and memory",
        "Per-app notes",
        "Shortcuts",
        "History…",
        "Replay in Dry-run",
        "Copy log",
        "open_key",
        "stop_key",
        "memory=1",
    ]:
        assert needle in readme, needle
    control = (ROOT / "tests/test_windows_control.py").read_text(encoding="utf-8")
    assert 'skipif(sys.platform != "win32"' not in control
    assert "test_the_mcp_bridge_keeps_the_local_mode_and_stop_rules" in control


def test_windows_built_in_updates_match_the_parity_audit():
    """Opt-in signed update flow, explicit prompts, rollback for the x64 MSI.

    Fixture keys live in the proof (tests/fake_github.py keygen); the shipped
    update_keys.json is empty, so production updates stay unavailable until
    trusted signing is configured."""
    keys = json.loads((ROOT / "src/freefall/update_keys.json").read_text(encoding="utf-8"))
    assert keys == {"schema": 1, "keys": []}, "no production update key ships yet"
    update = (ROOT / "clients/windows/src/update.rs").read_text(encoding="utf-8")
    for needle in [
        "pub fn parse_version",
        "pub fn is_newer",
        "pub fn parse_outcome",
        "pub fn progress(",
        "pub fn check_args",
        "pub fn download_args",
        'pub const PLATFORM: &str = "windows-x64"',
        "pub enum Trigger",
        "pub fn should_check",
        "pub fn next(",
        "pub fn notice_line",
        "pub enum InstallGate",
        "pub fn install_gate",
        "pub enum Signature",
        "pub fn trust(",
        "pub enum Trust",
        "This build is not signed. Freefall checked the signed update manifest and the download's SHA-256 instead.",
        "Your installed Freefall's signature does not verify; reinstall from the releases page.",
        "Stop the current task first. Freefall restarts to install the update.",
        "pub struct State",
        "pub fn record_launch",
        "pub fn record_brain",
        "pub fn rollback_version",
        "pub struct Prompt",
        "pub fn download_prompt",
        "pub fn restart_prompt",
        "pub fn rollback_prompt",
        "pub fn tell_prompt",
        "pub fn fail_prompt",
        "pub enum Phase",
        "pub fn menu_title",
        "Check for Updates…",
        "Checking for Updates…",
        "Download Freefall {",
        "Downloading Freefall {",
        "Restart to Install Freefall {",
        "Go back to Freefall {",
        "update-state.json",
        "Freefall-previous.msi",
    ]:
        assert needle in update, needle
    win = (ROOT / "clients/windows/src/win/update.rs").read_text(encoding="utf-8")
    for needle in [
        "pub enum Job",
        "pub fn start(",
        "pub fn poll()",
        "pub fn peek_progress",
        "pub fn cancel()",
        "pub fn signature_of",
        "Get-AuthenticodeSignature",
        "SignerCertificate",
        "GetNameInfo",
        "pub fn installed_product",
        "LocalPackage",
        "DisplayVersion",
        "pub const INSTALL_SCRIPT",
        "msiexec.exe",
        "/qn /norestart",
        "pub fn spawn_helper",
        "pub fn open_url",
    ]:
        assert needle in win, needle
    wtray = (ROOT / "clients/windows/src/win/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "const CMD_UPDATE: u32",
        "const CMD_ROLLBACK: u32",
        "fn current_version()",
        "fn show_update_prompt",
        "fn close_update_prompt",
        "fn update_daily_tick",
        "fn start_check",
        "fn finish_check",
        "fn handle_check_outcome",
        "fn ask_to_download",
        "fn finish_download",
        "fn update_menu_action",
        "fn ask_to_rollback",
        "fn update_action",
        "fn update_note_action",
        "fn start_download",
        "fn install_update",
        "fn rollback_update",
        "fn brain_health",
        '"updatePrompt" if kind == Kind::Update',
        '"updateNote" if kind != Kind::Onboarding',
        "crate::update::record_launch",
        "crate::update::rollback_version",
    ]:
        assert needle in wtray, needle
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    for needle in [
        'Kind::Update => "update"',
        "pub(crate) fn update_prompt",
        "pub(crate) fn update_note",
        '"updatePrompt"',
        '"updateNote"',
        'catalog["update_daily"]',
    ]:
        assert needle in web, needle
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    for needle in [
        "pub update_daily: bool",
        "pub update_last_check: u64",
        "pub fn update_command",
        '"update_daily"',
        '"update_last_check"',
        "update_daily=",
        "update_last_check=",
    ]:
        assert needle in tray, needle
    ui = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "function UpdatePromptWindow",
        "type UpdatePromptInfo",
        "updatePrompt",
        "updateNote",
        "Check for updates once a day",
        "Asks GitHub for a newer signed release and only tells you; nothing downloads without your OK.",
        "Off: Freefall checks only when you pick Check for Updates in the tray's right-click menu.",
        "type: 'updatePrompt'",
        "type: 'updateNote'",
        "update_daily",
    ]:
        assert needle in ui, needle
    proof = (ROOT / "clients/windows/packaging/check-msi-update.ps1").read_text(encoding="utf-8")
    for needle in [
        "FREEFALL_UPDATE_TEST_FEED",
        "FREEFALL_UPDATE_TEST_KEYS",
        "tests\\fake_github.py",
        "keygen",
        "Freefall-previous.msi",
        "update-state.json",
        "msiexec.exe",
        "Go back to 0.2.0",
        "Stop the current task first. Freefall restarts to install the update.",
        "This build is not signed. Freefall checked the signed update manifest and the download's SHA-256 instead.",
    ]:
        assert needle in proof, needle
    fake = (ROOT / "tests/fake_github.py").read_text(encoding="utf-8")
    for needle in ["--publisher", "--log", '"publisher"']:
        assert needle in fake, needle
    ci = CI.read_text(encoding="utf-8")
    for needle in ["check-msi-tray.ps1", "check-msi-update.ps1", "-Version 0.3.0"]:
        assert needle in ci, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in [
        "Built-in updates",
        "Check for Updates",
        "Freefall update",
        "Freefall-previous.msi",
        "update-state.json",
        "update_keys.json",
        "FREEFALL_UPDATE_TEST_FEED",
        "msiexec",
        "rollback",
    ]:
        assert needle in readme, needle
    parity = (ROOT / "docs/windows-parity.md").read_text(encoding="utf-8")
    for needle in ["## Evidence recorded", "Built-in updates", "Windows 11 x64 desktop acceptance"]:
        assert needle in parity, needle


def test_windows_dom_perception_is_opt_in_and_bound_to_the_page():
    dom = (ROOT / "clients/core/src/dom.rs").read_text(encoding="utf-8")
    for needle in [
        "pub fn devtools_version",
        "pub fn read_viewport",
        "pub fn read_page_in",
        "pub fn nodes_from_cdp_in",
        "pub fn role_for",
        "pub fn aria_properties",
        "pub fn semantic_locator",
        "pub fn is_secure_input",
        "fn snapshot_string",
        "shadow roots included",
        '"vivaldi"',
    ]:
        assert needle in dom, needle
    win_dom = (ROOT / "clients/windows/src/win/dom.rs").read_text(encoding="utf-8")
    for needle in [
        "pub fn loopback_listeners",
        "pub fn discover(",
        "pub fn refresh(",
        "read_viewport",
        "read_page_in",
        "is_chromium_class",
    ]:
        assert needle in win_dom, needle
    ax = (ROOT / "clients/windows/src/win/ax.rs").read_text(encoding="utf-8")
    for needle in [
        "fn uia_viewport",
        "fn ask_chromium",
        "fn act_dom",
        "CHROMIUM_RENDER_CLASS",
        "dom-press",
        "dom-focus",
        "dom-insert",
    ]:
        assert needle in ax, needle
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    for needle in ["pub web_dom: bool", '"web_dom"', "web_dom="]:
        assert needle in tray, needle
    win_tray = (ROOT / "clients/windows/src/win/tray.rs").read_text(encoding="utf-8")
    assert "web_dom" in win_tray
    web = (ROOT / "clients/windows/src/win/web.rs").read_text(encoding="utf-8")
    assert 'catalog["web_dom"]' in web
    app = (ROOT / "clients/windows/ui/src/app.tsx").read_text(encoding="utf-8")
    for needle in [
        "Browser pages",
        "Read browser and Electron pages (DOM)",
        "web_dom: webDom",
        "Password and secure fields are never read.",
    ]:
        assert needle in app, needle
    fixture = (ROOT / "clients/windows/tests/web_dom_windows.rs").read_text(encoding="utf-8")
    for needle in [
        "FREEFALL_WEB_DOM_FIXTURE",
        "the_bound_browser_page_is_read_and_acted_on_through_the_dom",
        "Inside shadow",
        "Sends the report to the team",
        "hunter2",
        "Clicked send report",
    ]:
        assert needle in fixture, needle
    readme = (ROOT / "clients/windows/README.md").read_text(encoding="utf-8")
    for needle in [
        "web_dom=0",
        "Browser and Electron pages (DOM)",
        "Read browser and Electron pages (DOM)",
        "loopback Chrome DevTools endpoint",
        "shadow DOM",
        "Password and secure fields",
        "uia_viewport",
    ]:
        assert needle in readme, needle
    parity = (ROOT / "docs/windows-parity.md").read_text(encoding="utf-8")
    for needle in ["opt-in DOM perception", "web_dom_windows.rs"]:
        assert needle in parity, needle
