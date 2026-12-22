//! OS-neutral decisions for the Windows tray app.
//!
//! The Win32 shell lives in `win::tray`; everything that decides what the app
//! says, what it persists and how it starts the bundled brain is here so it is
//! tested on any OS. Keys are not here: they live in the Windows Credential
//! Manager (`credentials`) and reach only the brain the app starts.

use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::credentials;
use crate::sharing;

use freefall_client_core::plan::PointerSpeed;
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::ConfirmPolicy;
use freefall_client_core::voice;

/// The loopback brain port the Windows CLI has always used.
pub const BRAIN_PORT: u16 = 8765;

pub const FIRST_RUN_TITLE: &str = "Welcome to Freefall";
pub const ASK_TITLE: &str = "Ask Freefall";
pub const STATUS_TITLE: &str = "Freefall status";
pub const HISTORY_TITLE: &str = "Freefall history";
pub const TRAY_TITLE: &str = "Freefall";

/// What "Play a test reply" reads out loud in setup: one short line in the
/// chosen voice, no microphone needed.
pub const TEST_REPLY_TEXT: &str = "Hi, I'm Freefall. Hold the talk keys and tell me what to do.";

/// A global keyboard shortcut: one key plus modifiers. Pure, so the rules
/// (defaults, conflicts, display) are tested without registering anything.
/// The talk shortcut is held (GetAsyncKeyState); open and stop are
/// registered as Windows hotkeys (RegisterHotKey) for press actions.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Shortcut {
    /// Canonical key name from `KEYS`: "space", "f8", "a", "1", "tab", ...
    pub key: &'static str,
    pub ctrl: bool,
    pub shift: bool,
    pub alt: bool,
    pub win: bool,
}

/// Every key a shortcut may use: its canonical name and virtual key.
const KEYS: &[(&str, u32)] = &[
    ("space", 0x20),
    ("tab", 0x09),
    ("return", 0x0D),
    ("backspace", 0x08),
    ("delete", 0x2E),
    ("insert", 0x2D),
    ("home", 0x24),
    ("end", 0x23),
    ("pageup", 0x21),
    ("pagedown", 0x22),
    ("esc", 0x1B),
    ("up", 0x26),
    ("down", 0x28),
    ("left", 0x25),
    ("right", 0x27),
    ("pause", 0x13),
    ("print", 0x2C),
    ("f1", 0x70),
    ("f2", 0x71),
    ("f3", 0x72),
    ("f4", 0x73),
    ("f5", 0x74),
    ("f6", 0x75),
    ("f7", 0x76),
    ("f8", 0x77),
    ("f9", 0x78),
    ("f10", 0x79),
    ("f11", 0x7A),
    ("f12", 0x7B),
    ("f13", 0x7C),
    ("f14", 0x7D),
    ("f15", 0x7E),
    ("f16", 0x7F),
    ("f17", 0x80),
    ("f18", 0x81),
    ("f19", 0x82),
    ("f20", 0x83),
    ("f21", 0x84),
    ("f22", 0x85),
    ("f23", 0x86),
    ("f24", 0x87),
    ("a", 0x41),
    ("b", 0x42),
    ("c", 0x43),
    ("d", 0x44),
    ("e", 0x45),
    ("f", 0x46),
    ("g", 0x47),
    ("h", 0x48),
    ("i", 0x49),
    ("j", 0x4A),
    ("k", 0x4B),
    ("l", 0x4C),
    ("m", 0x4D),
    ("n", 0x4E),
    ("o", 0x4F),
    ("p", 0x50),
    ("q", 0x51),
    ("r", 0x52),
    ("s", 0x53),
    ("t", 0x54),
    ("u", 0x55),
    ("v", 0x56),
    ("w", 0x57),
    ("x", 0x58),
    ("y", 0x59),
    ("z", 0x5A),
    ("0", 0x30),
    ("1", 0x31),
    ("2", 0x32),
    ("3", 0x33),
    ("4", 0x34),
    ("5", 0x35),
    ("6", 0x36),
    ("7", 0x37),
    ("8", 0x38),
    ("9", 0x39),
    ("comma", 0xBC),
    ("period", 0xBE),
    ("slash", 0xBF),
    ("semicolon", 0xBA),
    ("quote", 0xDE),
    ("bracketleft", 0xDB),
    ("bracketright", 0xDD),
    ("backslash", 0xDC),
    ("minus", 0xBD),
    ("equal", 0xBB),
    ("backquote", 0xC0),
];

fn key_vk(key: &str) -> Option<u32> {
    KEYS.iter().find(|(n, _)| *n == key).map(|(_, vk)| *vk)
}

fn canonical_key(token: &str) -> Option<&'static str> {
    let t = token.trim().to_ascii_lowercase();
    let alias = match t.as_str() {
        "escape" => "esc",
        "enter" => "return",
        "del" => "delete",
        "ins" => "insert",
        "pgup" | "page_up" => "pageup",
        "pgdn" | "page_down" => "pagedown",
        "arrowup" | "uparrow" => "up",
        "arrowdown" | "downarrow" => "down",
        "arrowleft" | "leftarrow" => "left",
        "arrowright" | "rightarrow" => "right",
        "spacebar" => "space",
        "," => "comma",
        "." => "period",
        "/" => "slash",
        ";" => "semicolon",
        "'" => "quote",
        "[" => "bracketleft",
        "]" => "bracketright",
        "\\" => "backslash",
        "-" => "minus",
        "=" => "equal",
        "`" => "backquote",
        other => other,
    };
    KEYS.iter().find(|(n, _)| *n == alias).map(|(n, _)| *n)
}

impl Shortcut {
    /// Push to talk: hold Ctrl+Space.
    pub const fn default_talk() -> Shortcut {
        Shortcut {
            key: "space",
            ctrl: true,
            shift: false,
            alt: false,
            win: false,
        }
    }

    /// Open the Ask window from any app: Win+Shift+Space (not Win+Space,
    /// which Windows uses to switch the keyboard input).
    pub const fn default_open() -> Shortcut {
        Shortcut {
            key: "space",
            ctrl: false,
            shift: true,
            alt: false,
            win: true,
        }
    }

    /// Every shortcut the Voice page offers as quick picks.
    pub const PRESETS: [Shortcut; 7] = [
        Shortcut::default_talk(),
        Shortcut {
            key: "space",
            ctrl: true,
            shift: true,
            alt: false,
            win: false,
        },
        Shortcut {
            key: "space",
            ctrl: false,
            shift: false,
            alt: true,
            win: false,
        },
        Shortcut {
            key: "space",
            ctrl: true,
            shift: false,
            alt: true,
            win: false,
        },
        Shortcut {
            key: "f8",
            ctrl: false,
            shift: false,
            alt: false,
            win: false,
        },
        Shortcut {
            key: "f9",
            ctrl: false,
            shift: false,
            alt: false,
            win: false,
        },
        Shortcut::default_open(),
    ];

    /// "ctrl+space" -> Shortcut; None when a key is unknown, there is no
    /// non-modifier key, or there is more than one.
    pub fn parse(combo: &str) -> Option<Shortcut> {
        let mut s = Shortcut {
            key: "",
            ctrl: false,
            shift: false,
            alt: false,
            win: false,
        };
        for raw in combo.split('+') {
            let tok = raw.trim().to_ascii_lowercase();
            match tok.as_str() {
                "control" | "ctrl" | "rightctrl" | "rightcontrol" => s.ctrl = true,
                "shift" | "rightshift" => s.shift = true,
                "alt" | "option" | "rightalt" | "rightoption" => s.alt = true,
                "win" | "windows" | "cmd" | "meta" | "super" | "rightwin" => s.win = true,
                "" => return None,
                _ => {
                    if !s.key.is_empty() {
                        return None;
                    }
                    let key = canonical_key(&tok)?;
                    key_vk(key)?;
                    s.key = key;
                }
            }
        }
        (!s.key.is_empty()).then_some(s)
    }

    /// The settings form: `ctrl+space`, `win+shift+space`, `f8`.
    pub fn as_str(self) -> String {
        let mut parts: Vec<&str> = Vec::new();
        if self.win {
            parts.push("win");
        }
        if self.ctrl {
            parts.push("ctrl");
        }
        if self.alt {
            parts.push("alt");
        }
        if self.shift {
            parts.push("shift");
        }
        parts.push(self.key);
        parts.join("+")
    }

    /// The display name: `Ctrl+Space`, `Win+Shift+Space`, `F8`.
    pub fn label(self) -> String {
        let mut parts: Vec<String> = Vec::new();
        if self.win {
            parts.push("Win".into());
        }
        if self.ctrl {
            parts.push("Ctrl".into());
        }
        if self.alt {
            parts.push("Alt".into());
        }
        if self.shift {
            parts.push("Shift".into());
        }
        parts.push(
            match self.key {
                "space" => "Space".to_string(),
                "pageup" => "Page Up".to_string(),
                "pagedown" => "Page Down".to_string(),
                k if k.len() == 1 && k.as_bytes()[0].is_ascii_lowercase() => k.to_ascii_uppercase(),
                k => {
                    let mut chars = k.chars();
                    match chars.next() {
                        Some(first) => first.to_ascii_uppercase().to_string() + chars.as_str(),
                        None => String::new(),
                    }
                }
            },
        );
        parts.join("+")
    }

    /// For VoiceOver: "Ctrl and Space", "Windows, Shift and Space".
    pub fn words(self) -> String {
        let mut parts: Vec<String> = Vec::new();
        if self.win {
            parts.push("Windows".into());
        }
        if self.ctrl {
            parts.push("Control".into());
        }
        if self.alt {
            parts.push("Alt".into());
        }
        if self.shift {
            parts.push("Shift".into());
        }
        let key = match self.key {
            "space" => "Space".to_string(),
            "pageup" => "Page Up".to_string(),
            "pagedown" => "Page Down".to_string(),
            k if k.len() == 1 && k.as_bytes()[0].is_ascii_lowercase() => k.to_ascii_uppercase(),
            k => k.to_string(),
        };
        parts.push(key);
        if parts.len() == 1 {
            return parts.remove(0);
        }
        format!("{} and {}", parts[..parts.len() - 1].join(", "), parts[parts.len() - 1])
    }

    /// The virtual key that makes the chord.
    pub fn main_vk(self) -> u32 {
        key_vk(self.key).unwrap_or(0)
    }

    /// The virtual keys of the modifiers held with it.
    pub fn modifier_vks(self) -> Vec<u32> {
        let mut out = Vec::new();
        if self.ctrl {
            out.push(0x11);
        }
        if self.alt {
            out.push(0x12);
        }
        if self.shift {
            out.push(0x10);
        }
        if self.win {
            out.push(0x5B);
        }
        out
    }

    fn modifier_down(self, down: &dyn Fn(u32) -> bool) -> bool {
        (!self.ctrl || down(0x11) || down(0xA2))
            && (!self.alt || down(0x12) || down(0xA5))
            && (!self.shift || down(0x10) || down(0xA1))
            && (!self.win || down(0x5B) || down(0x5C))
    }

    /// True while the chord's keys are held (`down` reads a virtual key's
    /// current state, the high bit of GetAsyncKeyState).
    pub fn held(self, down: impl Fn(u32) -> bool) -> bool {
        self.modifier_down(&down) && down(self.main_vk())
    }

    /// F1 to F24: safe without Ctrl, Alt or Win.
    pub fn is_function_key(self) -> bool {
        self.key.starts_with('f')
            && self.key.len() >= 2
            && self.key[1..].parse::<u8>().is_ok_and(|n| (1..=24).contains(&n))
    }
}

/// A conflict that makes a shortcut unsafe (blocking) or warns about one
/// Windows itself may act on first (kept with a note).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShortcutConflict {
    pub message: String,
    pub blocking: bool,
}

/// Common Windows shortcuts Freefall refuses (or warns about).
fn known_shortcut(s: Shortcut) -> Option<(&'static str, bool)> {
    let combo = s.as_str();
    let known: &[(&str, &str, bool)] = &[
        ("alt+tab", "the app switcher", true),
        ("alt+shift+tab", "the app switcher", true),
        ("alt+f4", "closing a window", true),
        ("alt+esc", "switching windows", true),
        ("win+space", "switching the keyboard input", false),
        ("win+tab", "Task View", true),
        ("win+d", "Show Desktop", true),
        ("win+e", "File Explorer", true),
        ("win+l", "Lock", true),
        ("win+r", "Run", true),
        ("win+s", "Search", true),
        ("win+q", "Search", true),
        ("win+i", "Settings", true),
        ("win+x", "the Quick Link menu", true),
        ("win+a", "Quick Settings", true),
        ("win+shift+s", "Snipping Tool", true),
        ("win+ctrl+d", "a new virtual desktop", true),
        ("win+ctrl+left", "switching virtual desktops", true),
        ("win+ctrl+right", "switching virtual desktops", true),
        ("win+ctrl+f4", "closing a virtual desktop", true),
        ("ctrl+shift+esc", "Task Manager", true),
        ("ctrl+alt+delete", "the Windows security screen", true),
        ("ctrl+alt+tab", "the app switcher", true),
        ("ctrl+c", "Copy", true),
        ("ctrl+v", "Paste", true),
        ("ctrl+x", "Cut", true),
        ("ctrl+z", "Undo", true),
        ("ctrl+y", "Redo", true),
        ("ctrl+shift+z", "Redo", true),
        ("ctrl+a", "Select All", true),
        ("ctrl+s", "Save", true),
        ("ctrl+p", "Print", true),
        ("ctrl+f", "Find", true),
        ("ctrl+n", "New", true),
        ("ctrl+shift+n", "a new window", true),
        ("ctrl+o", "Open", true),
        ("ctrl+t", "New Tab", true),
        ("ctrl+shift+t", "Reopen Tab", true),
        ("ctrl+w", "Close Tab", true),
        ("ctrl+shift+w", "Close Window", true),
        ("ctrl+backspace", "deleting a word", true),
        ("ctrl+delete", "deleting a word", true),
        ("alt+print", "copying the window picture", true),
        ("print", "copying the screen", true),
    ];
    known.iter().find(|(c, _, _)| *c == combo).map(|(_, what, blocking)| (*what, *blocking))
}

/// Nil when `s` is fine. `others` are the other Freefall shortcuts (talk,
/// open and stop): each must be unique. Esc is kept for stopping; a plain
/// key without Ctrl, Alt or Win (other than F1-F24) would fire while typing;
/// and Windows' own shortcuts are refused (or warned about).
pub fn shortcut_conflict(s: Shortcut, others: &[Option<Shortcut>]) -> Option<ShortcutConflict> {
    let display = s.label();
    if s.key == "esc" {
        return Some(ShortcutConflict {
            message: "Esc is kept for stopping: Esc twice always stops everything.".into(),
            blocking: true,
        });
    }
    if others.iter().flatten().any(|o| *o == s) {
        return Some(ShortcutConflict {
            message: format!("{display} is already a Freefall shortcut. Each one needs its own keys."),
            blocking: true,
        });
    }
    if !s.ctrl && !s.alt && !s.win && !s.is_function_key() {
        return Some(ShortcutConflict {
            message: "Add Ctrl, Alt or Win so normal typing never triggers it.".into(),
            blocking: true,
        });
    }
    if let Some((what, blocking)) = known_shortcut(s) {
        return Some(ShortcutConflict {
            message: format!("{display} is used by Windows for {what}."),
            blocking,
        });
    }
    None
}

/// True when a shortcut may be saved: no blocking conflict.
pub fn shortcut_allowed(s: Shortcut, others: &[Option<Shortcut>]) -> bool {
    !shortcut_conflict(s, others).is_some_and(|c| c.blocking)
}

/// Replaces a saved shortcut that became unsafe (rules tightened or a
/// duplicate) with its default or none.
fn sanitize_shortcuts(s: &mut Settings) {
    if !shortcut_allowed(s.talk_key, &[]) {
        s.talk_key = Shortcut::default_talk();
    }
    if let Some(stop) = s.stop_key
        && !shortcut_allowed(stop, &[Some(s.talk_key)])
    {
        s.stop_key = None;
    }
    if let Some(open) = s.open_key
        && !shortcut_allowed(open, &[Some(s.talk_key), s.stop_key])
    {
        s.open_key = None;
    }
}

/// The reply voice: this PC's own voice (SAPI, the default: nothing leaves
/// the PC even when spoken replies are on) or OpenAI's cloud voice (needs
/// the saved OpenAI key; without one the local voice speaks).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum VoiceEngine {
    #[default]
    System,
    OpenAi,
}

impl VoiceEngine {
    pub fn as_str(self) -> &'static str {
        match self {
            VoiceEngine::System => "system",
            VoiceEngine::OpenAi => "openai",
        }
    }
    pub fn parse(s: &str) -> Option<VoiceEngine> {
        match s.trim().to_ascii_lowercase().as_str() {
            "system" | "local" => Some(VoiceEngine::System),
            "openai" | "cloud" => Some(VoiceEngine::OpenAi),
            _ => None,
        }
    }
    pub fn label(self) -> &'static str {
        match self {
            VoiceEngine::System => "On this PC",
            VoiceEngine::OpenAi => "OpenAI",
        }
    }
}

/// The Live provider the app starts unless another supported one is picked.
/// It matches the macOS app's default.
pub const LIVE_DEFAULT: &str = "gemini-live:gemini-4-live";

/// The realtime providers the app offers: Gemini Live (default) and OpenAI
/// Realtime. The Qwen Omni stub and the offline fake stay reachable from
/// `freefall-windows` and the brain, never from the tray app (as on macOS).
pub const LIVE_PROVIDERS: [LiveProvider; 2] = [
    LiveProvider {
        name: "Gemini Live",
        spec: "gemini-live:gemini-4-live",
        vendor: "gemini-live",
        key_account: Some("GEMINI_API_KEY"),
        default_model: "gemini-4-live",
        note: "Streams your voice and screen to Gemini Live. Uses your Gemini key.",
    },
    LiveProvider {
        name: "OpenAI Realtime",
        spec: "openai-realtime:gpt-realtime-2.1",
        vendor: "openai-realtime",
        key_account: Some("OPENAI_API_KEY"),
        default_model: "gpt-realtime-2.1",
        note: "Streams your voice and screen to OpenAI Realtime. Uses your OpenAI key.",
    },
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LiveProvider {
    pub name: &'static str,
    pub spec: &'static str,
    pub vendor: &'static str,
    pub key_account: Option<&'static str>,
    pub default_model: &'static str,
    pub note: &'static str,
}

/// The vendors the app may start (`LiveProviders.appVendors` on macOS).
pub const LIVE_VENDORS: [&str; 5] = ["gemini-live", "gemini", "openai-realtime", "realtime", "openai"];

/// The supported provider for `spec`, or the default when its vendor is not
/// one the app offers (an untested stub or the fake is never started here).
pub fn live_for_app(spec: Option<&str>) -> String {
    let Some(s) = spec else {
        return LIVE_DEFAULT.to_string();
    };
    let s = s.trim();
    let vendor = sharing::split_spec(s).0;
    if LIVE_VENDORS.contains(&vendor) {
        s.to_string()
    } else {
        LIVE_DEFAULT.to_string()
    }
}

/// The catalog entry for `spec`, if its vendor is one the app offers
/// (the short aliases `gemini`, `openai` and `realtime` included).
pub fn live_provider_named(spec: &str) -> Option<&'static LiveProvider> {
    let (vendor, _) = sharing::split_spec(spec);
    let canonical = match vendor {
        "gemini" => "gemini-live",
        "openai" | "realtime" => "openai-realtime",
        _ => vendor,
    };
    LIVE_PROVIDERS.iter().find(|p| p.vendor == canonical)
}

/// The key account a live provider spec needs; None for the offline fake.
pub fn live_key(spec: &str) -> Option<&'static str> {
    match sharing::split_spec(spec).0 {
        "gemini-live" | "gemini" => Some("GEMINI_API_KEY"),
        "openai-realtime" | "realtime" | "openai" => Some("OPENAI_API_KEY"),
        _ => None,
    }
}

pub const FIRST_RUN_TEXT: &str = "\
Freefall lets you type what you want done and plans it on this PC.

What Freefall shares
Freefall shares screen frames and the requests you type with the brain on this PC. With a real model, the brain sends those frames and requests to the model provider or local model you configured. Nothing is captured or sent before you choose Continue or Try Demo, and Freefall has not started its brain yet.
Freefall only stops a brain it started itself; a brain you started separately keeps running when Freefall quits.

Try Demo (no key, no network)
Try Demo uses a scripted model on this PC and a simulated screen. It needs no API key and makes no network connection. It dry-runs one request: it shows what it would do and clicks or types nothing in your apps.

Stop and quit
Stop in the tray stops the current task. Quit stops the brain Freefall started. Esc twice also stops a run.

Memory, notes and shortcuts
Memory is on by default: a short list of your recent tasks and stated preferences stays on this PC in ~/.freefall, readable by you alone. A short summary goes with each request to the model you pick. View or clear it in Set up…; per-app notes and your shortcuts are there too.";

/// The first-run request: the scripted Demo model plans it and posts nothing.
pub const DEMO_REQUEST: &str =
    "Find the most obvious button on screen and say what it does. Dry run: do not change anything.";

/// Settings persisted once per signed-in user (`%LOCALAPPDATA%\Freefall`).
/// Keys are never written here: they live in the Windows Credential Manager
/// (`credentials`), one generic credential per key account. The MCP tunnel
/// token is not written here either, only its address.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Settings {
    pub onboarded: bool,
    pub demo: bool,
    /// The provider picked in setup (`OpenRouter`, `OpenAI`, ...), or a
    /// `vendor:model` spec.
    pub provider: String,
    /// The model id; empty = the provider's default.
    pub model: String,
    /// The safety checker spec (`local`, `openai:gpt-6-luna`, ...).
    pub decider: String,
    /// The speech-to-text spec; empty = the brain's default.
    pub stt: String,
    /// Also speak replies; off by default.
    pub voice: bool,
    /// The shortcut held to talk; Ctrl+Space by default.
    pub talk_key: Shortcut,
    /// The shortcut that opens the Ask window (the command box) from any
    /// app; Win+Shift+Space by default, None when turned off.
    pub open_key: Option<Shortcut>,
    /// Also stop everything with this shortcut. Esc twice always stops too
    /// and cannot be turned off. None by default.
    pub stop_key: Option<Shortcut>,
    /// Remember recent tasks and stated preferences on this PC; on by
    /// default, inspectable and clearable in Set up….
    pub memory: bool,
    /// The microphone to open: a device name, empty = the system default.
    pub microphone: String,
    /// The reply voice: on this PC (SAPI, the default) or OpenAI.
    pub voice_engine: VoiceEngine,
    /// The reply voice name: a system voice id or a cloud voice name;
    /// empty = the engine's default.
    pub voice_name: String,
    /// The realtime provider Live asks for: a supported spec
    /// (`gemini-live:gemini-4-live` by default, `openai-realtime:...`).
    pub live_provider: String,
    /// Who the user agreed to receive data: None before the first
    /// acceptance, Some(empty) when accepted with nobody named.
    pub accepted: Option<Vec<String>>,
    /// The MCP tunnel address (wss://...), never the token.
    pub tunnel_url: String,
    /// The display shared in full screen (`--display`); 1 = primary.
    pub display: u32,
    /// The app shared in Private mode (its executable name); empty = whole screen.
    pub private_app: String,
    /// Apps hidden from capture (executable names).
    pub exclude: Vec<String>,
    /// The input mode of the desktop app: dry-run (default), background,
    /// drive (needs `drive_consent`) or guide (never acts).
    pub mode: Mode,
    /// The explicit opt-in for Drive mode (the real pointer and keyboard).
    pub drive_consent: bool,
    /// Ask before sending, deleting, paying or entering a password (the page
    /// shows Now and Cancel; a timeout denies). Off: never asks.
    pub confirm: bool,
    /// How long a confirmation waits, in seconds (1-10): if the user does not
    /// choose Now, it is denied.
    pub countdown: u32,
    /// How fast the agent's pointer moves in Drive mode (the user's own
    /// mouse is never paced).
    pub pointer_speed: PointerSpeed,
    /// Let Freefall draw on the screen: shapes, ink and the answer card on
    /// the click-through overlay. On by default.
    pub drawings: bool,
    /// The drawing layer reaches the model's frames (`draw.visible`, full
    /// screen only, never Private). On by default.
    pub drawings_visible: bool,
    /// Check GitHub once a day for a newer signed release (Set up… > What
    /// is sent). Off by default: until it is on, or the user clicks "Check
    /// for Updates…", Freefall makes no update request. Only tells; it
    /// never downloads by itself.
    pub update_daily: bool,
    /// When the last update check ran (unix seconds); 0 = never.
    pub update_last_check: u64,
    /// Opt-in browser and Electron perception (Set up… > What is sent):
    /// read the bound page's DOM (roles, names, ARIA text, shadow DOM and
    /// semantic locators) from a loopback Chrome DevTools endpoint already
    /// enabled for that app, or Chromium accessibility through UI
    /// Automation, for the bound tab or window only. Password fields are
    /// never read. Off by default.
    pub web_dom: bool,
    /// Local screen OCR (Set up… > What is sent): read screen text with
    /// Windows' own OCR engine when the accessibility table is empty and in
    /// full-screen sessions; OCR rows are untrusted screen text and password
    /// fields are skipped. No image or text goes to a cloud OCR service.
    /// Off by default.
    pub ocr: bool,
    /// Numbered Set-of-Mark markers (Set up… > What is sent): draw each
    /// accessibility or OCR element's table number on the copy of the
    /// screenshot sent to the model, never on the user's screen. Off by
    /// default.
    pub set_of_mark: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            onboarded: false,
            demo: false,
            provider: "OpenRouter".into(),
            model: String::new(),
            decider: "local".into(),
            stt: String::new(),
            voice: false,
            talk_key: Shortcut::default_talk(),
            open_key: Some(Shortcut::default_open()),
            stop_key: None,
            memory: true,
            microphone: String::new(),
            voice_engine: VoiceEngine::System,
            voice_name: String::new(),
            live_provider: LIVE_DEFAULT.into(),
            accepted: None,
            tunnel_url: String::new(),
            display: 1,
            private_app: String::new(),
            exclude: Vec::new(),
            mode: Mode::DryRun,
            drive_consent: false,
            confirm: true,
            countdown: 3,
            pointer_speed: PointerSpeed::Normal,
            drawings: true,
            drawings_visible: true,
            update_daily: false,
            update_last_check: 0,
            web_dom: false,
            ocr: false,
            set_of_mark: false,
        }
    }
}

impl Settings {
    /// The planner spec the brain is started with (`openrouter:...`).
    pub fn spec(&self) -> String {
        sharing::provider_spec(&self.provider, &self.model)
    }

    /// The live provider the app asks for: the supported provider picked in
    /// setup, and the offline scripted live model for Demo (no key, no
    /// network, like its planner, decider and speech).
    pub fn live_spec(&self) -> String {
        if self.demo {
            return "fake:fixture".into();
        }
        live_for_app(Some(&self.live_provider))
    }

    /// True when speech-to-text stays on this PC (whisper-local or an
    /// on-device model): Live streams the microphone, so it is refused.
    pub fn voice_stays_local(&self) -> bool {
        voice::voice_stays_local(&self.stt)
    }

    /// The key accounts the brain the app starts gets, in its environment:
    /// the selected provider's key, the Live model's key, the decider's key
    /// and the OpenAI key (speech to text and the safety check), each once.
    /// Demo gets none.
    pub fn brain_key_accounts(&self) -> Vec<&'static str> {
        let mut out: Vec<&'static str> = Vec::new();
        if self.demo {
            return out;
        }
        let mut add = |a: Option<&'static str>| {
            if let Some(a) = a
                && !out.contains(&a)
            {
                out.push(a);
            }
        };
        add(sharing::provider_named(&self.provider).and_then(|p| p.key_account));
        add(live_key(&self.live_spec()));
        add(sharing::decider_key(&self.decider));
        add(Some("OPENAI_API_KEY"));
        if !self.tunnel_url.is_empty() {
            add(Some(sharing::TUNNEL_ACCOUNT));
        }
        out
    }

    /// Who receives data with these settings: the planner's company (with
    /// the model's company when a router forwards it), the Live model's
    /// company when Live is on or asked for (or with `include_live`), the
    /// Local model's server when it is not on this PC, and OpenAI when its
    /// key is saved. Demo is scripted (fake planner, decider, speech and
    /// live): nobody.
    pub fn recipients_for(&self, include_live: bool) -> Vec<String> {
        if self.demo {
            return Vec::new();
        }
        let live = include_live.then(|| self.live_spec());
        sharing::recipients(
            &self.provider,
            Some(&self.model),
            live.as_deref(),
            self.key_accounts_saved().iter().any(|a| a == "OPENAI_API_KEY"),
            std::env::var("FREEFALL_OLLAMA_BASE_URL").ok().as_deref(),
            self.voice_stays_local(),
        )
    }

    /// Who receives data when Live is off (what first-run and Set up show).
    pub fn recipients(&self) -> Vec<String> {
        self.recipients_for(false)
    }

    /// The key accounts among the brain's that hold a saved credential.
    pub fn key_accounts_saved(&self) -> Vec<String> {
        credentials::saved(&self.brain_key_accounts())
    }

    /// What the tray shows of the active scope and recipient: "Screen →
    /// OpenAI", "Private: Safari → OpenAI", "Shared with … when you ask".
    /// While Live is on the Live model's company is named too (never while
    /// the voice stays on this PC: `sharing::recipients` drops it then).
    pub fn scope_title_for(&self, active: bool, live: bool) -> String {
        let private = (!self.private_app.trim().is_empty()).then_some(self.private_app.as_str());
        sharing::menu_bar_title(private, &self.recipients_for(live), active)
    }

    /// What the tray shows while Live is off.
    pub fn scope_title(&self, active: bool) -> String {
        self.scope_title_for(active, false)
    }

    /// The input mode of a session: Drive needs its explicit opt-in, else it
    /// is refused (never silently Dry-run).
    pub fn input_mode(&self) -> Result<Mode, String> {
        if self.mode == Mode::Drive && !self.drive_consent {
            return Err("Drive mode needs Allow Drive mode in Set up… first".into());
        }
        Ok(self.mode)
    }

    /// The confirmation policy: the page shows Now and Cancel when
    /// confirmations are on, else every confirmation is denied.
    pub fn confirm_policy(&self) -> ConfirmPolicy {
        if self.confirm {
            ConfirmPolicy::Ask
        } else {
            ConfirmPolicy::Deny
        }
    }
}

/// A spec the settings or the page may send (a model, decider or speech to
/// text, or an app name): letters, digits and `: _ - . / @`, at most 200
/// characters.
pub fn valid_spec(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 200
        && value
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, ':' | '_' | '-' | '.' | '/' | '@'))
}

/// A free-text voice setting (a microphone or voice name): at most 200
/// characters, no control characters. Empty means the default.
pub fn valid_text(value: &str) -> bool {
    value.len() <= 200 && !value.chars().any(|c| c.is_control())
}

/// `onboarded=1`, `demo=1`, `provider=...`, `model=...`, `decider=...`,
/// `stt=...`, `voice=1`, `voice_engine=...`, `voice_name=...`,
/// `live_provider=...`, `accepted=...` (line absent = never accepted,
/// `accepted=` = accepted with nobody) and `tunnel=...`. Anything else, or
/// an unknown value, is ignored.
pub fn parse_settings(text: &str) -> Settings {
    let mut s = Settings::default();
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let value = value.trim();
        match key.trim() {
            "onboarded" => s.onboarded = value == "1",
            "demo" => s.demo = value == "1",
            "provider" => {
                if let Some(p) = sharing::provider_named(value) {
                    s.provider = p.name.into();
                } else if value.contains(':') && valid_spec(value) {
                    s.provider = value.to_string();
                }
            }
            "model" => {
                if value.len() <= 200 && !value.chars().any(|c| c.is_control()) {
                    s.model = value.to_string();
                }
            }
            "decider" => {
                if value.is_empty() {
                    s.decider = "local".into();
                } else if valid_spec(value) {
                    s.decider = value.to_string();
                }
            }
            "stt" => {
                if value.is_empty() || valid_spec(value) {
                    s.stt = value.to_string();
                }
            }
            "voice" => s.voice = value == "1",
            "talk_key" => {
                if let Some(k) = Shortcut::parse(value) {
                    s.talk_key = k;
                }
            }
            "open_key" => {
                if value.is_empty() {
                    s.open_key = None;
                } else if let Some(k) = Shortcut::parse(value) {
                    s.open_key = Some(k);
                }
            }
            "stop_key" => {
                if value.is_empty() {
                    s.stop_key = None;
                } else if let Some(k) = Shortcut::parse(value) {
                    s.stop_key = Some(k);
                }
            }
            "memory" => {
                if value == "1" {
                    s.memory = true;
                } else if value == "0" {
                    s.memory = false;
                }
            }
            "microphone" => {
                let v = value.trim();
                if valid_text(v) {
                    s.microphone = v.to_string();
                }
            }
            "voice_engine" => {
                if let Some(e) = VoiceEngine::parse(value) {
                    s.voice_engine = e;
                }
            }
            "voice_name" => {
                let v = value.trim();
                if valid_text(v) {
                    s.voice_name = v.to_string();
                }
            }
            "live_provider" => {
                if value.is_empty() {
                    s.live_provider = LIVE_DEFAULT.into();
                } else if valid_spec(value) {
                    let spec = live_for_app(Some(value));
                    if LIVE_VENDORS.contains(&sharing::split_spec(&spec).0) {
                        s.live_provider = spec;
                    }
                }
            }
            "accepted" => {
                s.accepted = sharing::Consent::parse(Some(value))
                    .accepted
                    .map(|set| set.into_iter().collect());
            }
            "tunnel" if value.is_empty() || sharing::tunnel_url_issue(value).is_none() => {
                s.tunnel_url = value.to_string();
            }
            "display" => {
                if let Ok(n) = value.parse::<u32>()
                    && n >= 1
                {
                    s.display = n;
                }
            }
            "private" => {
                let v = value.trim();
                if v.len() <= 200 && !v.chars().any(|c| c.is_control()) {
                    s.private_app = if valid_spec(v) { v.to_string() } else { String::new() };
                }
            }
            "exclude" => {
                s.exclude = value
                    .split(',')
                    .map(str::trim)
                    .filter(|n| !n.is_empty() && n.len() <= 200 && valid_spec(n))
                    .map(str::to_string)
                    .collect();
            }
            "mode" => {
                if let Some(m) = Mode::parse(value) {
                    s.mode = m;
                }
            }
            "drive" => s.drive_consent = value == "1",
            "confirm" => {
                if value == "1" {
                    s.confirm = true;
                } else if value == "0" {
                    s.confirm = false;
                }
            }
            "countdown" => {
                if let Ok(n) = value.parse::<u32>()
                    && (1..=10).contains(&n)
                {
                    s.countdown = n;
                }
            }
            "pointer_speed" => {
                if let Some(p) = PointerSpeed::parse(value) {
                    s.pointer_speed = p;
                }
            }
            "drawings" => {
                if value == "1" {
                    s.drawings = true;
                } else if value == "0" {
                    s.drawings = false;
                }
            }
            "drawings_visible" => {
                if value == "1" {
                    s.drawings_visible = true;
                } else if value == "0" {
                    s.drawings_visible = false;
                }
            }
            "update_daily" => {
                if value == "1" {
                    s.update_daily = true;
                } else if value == "0" {
                    s.update_daily = false;
                }
            }
            "update_last_check" => {
                if let Ok(n) = value.parse::<u64>() {
                    s.update_last_check = n;
                }
            }
            "web_dom" => {
                if value == "1" {
                    s.web_dom = true;
                } else if value == "0" {
                    s.web_dom = false;
                }
            }
            "ocr" => {
                if value == "1" {
                    s.ocr = true;
                } else if value == "0" {
                    s.ocr = false;
                }
            }
            "set_of_mark" => {
                if value == "1" {
                    s.set_of_mark = true;
                } else if value == "0" {
                    s.set_of_mark = false;
                }
            }
            _ => {}
        }
    }
    sanitize_shortcuts(&mut s);
    s
}

pub fn render_settings(s: &Settings) -> String {
    let mut out = format!("onboarded={}\ndemo={}\n", u8::from(s.onboarded), u8::from(s.demo));
    if !s.provider.is_empty() {
        out.push_str(&format!("provider={}\n", s.provider));
    }
    if !s.model.is_empty() {
        out.push_str(&format!("model={}\n", s.model));
    }
    out.push_str(&format!("decider={}\n", s.decider));
    if !s.stt.is_empty() {
        out.push_str(&format!("stt={}\n", s.stt));
    }
    out.push_str(&format!("voice={}\n", u8::from(s.voice)));
    out.push_str(&format!("talk_key={}\n", s.talk_key.as_str()));
    out.push_str(&format!(
        "open_key={}\n",
        s.open_key.map(|k| k.as_str()).unwrap_or_default()
    ));
    out.push_str(&format!(
        "stop_key={}\n",
        s.stop_key.map(|k| k.as_str()).unwrap_or_default()
    ));
    out.push_str(&format!("memory={}\n", u8::from(s.memory)));
    if !s.microphone.is_empty() {
        out.push_str(&format!("microphone={}\n", s.microphone));
    }
    out.push_str(&format!("voice_engine={}\n", s.voice_engine.as_str()));
    if !s.voice_name.is_empty() {
        out.push_str(&format!("voice_name={}\n", s.voice_name));
    }
    if s.live_provider != LIVE_DEFAULT {
        out.push_str(&format!("live_provider={}\n", s.live_provider));
    }
    if let Some(accepted) = &s.accepted {
        out.push_str(&format!("accepted={}\n", accepted.join(",")));
    }
    if !s.tunnel_url.is_empty() {
        out.push_str(&format!("tunnel={}\n", s.tunnel_url));
    }
    if s.display != 1 {
        out.push_str(&format!("display={}\n", s.display));
    }
    if !s.private_app.is_empty() {
        out.push_str(&format!("private={}\n", s.private_app));
    }
    if !s.exclude.is_empty() {
        out.push_str(&format!("exclude={}\n", s.exclude.join(",")));
    }
    out.push_str(&format!("mode={}\n", s.mode.as_str()));
    out.push_str(&format!("drive={}\n", u8::from(s.drive_consent)));
    out.push_str(&format!("confirm={}\n", u8::from(s.confirm)));
    out.push_str(&format!("countdown={}\n", s.countdown));
    out.push_str(&format!("pointer_speed={}\n", s.pointer_speed.as_str()));
    out.push_str(&format!("drawings={}\n", u8::from(s.drawings)));
    out.push_str(&format!("drawings_visible={}\n", u8::from(s.drawings_visible)));
    out.push_str(&format!("update_daily={}\n", u8::from(s.update_daily)));
    if s.update_last_check > 0 {
        out.push_str(&format!("update_last_check={}\n", s.update_last_check));
    }
    out.push_str(&format!("web_dom={}\n", u8::from(s.web_dom)));
    out.push_str(&format!("ocr={}\n", u8::from(s.ocr)));
    out.push_str(&format!("set_of_mark={}\n", u8::from(s.set_of_mark)));
    out
}

pub fn load_settings(path: &Path) -> Settings {
    std::fs::read_to_string(path)
        .map(|text| parse_settings(&text))
        .unwrap_or_default()
}

pub fn save_settings(path: &Path, s: &Settings) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    }
    std::fs::write(path, render_settings(s)).map_err(|e| format!("cannot write {}: {e}", path.display()))
}

/// What the tray app starts when the user has finished setup.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BrainCommand {
    pub program: PathBuf,
    pub args: Vec<String>,
    /// Demo removes inherited provider keys and picks `fake:demo`; no network.
    pub demo: bool,
    pub log: PathBuf,
    /// Keys from the Windows Credential Manager, for the brain the app
    /// starts only: they go into that child's environment (never into
    /// arguments or a file), with the names in FREEFALL_APP_KEYS.
    pub env: Vec<(String, String)>,
}

impl BrainCommand {
    /// For tests and the Windows launcher: the child's arguments, including
    /// the loopback host and port.
    pub fn serve_args(&self) -> &[String] {
        &self.args
    }
}

/// The bundled CPython of an installed Freefall, or a test/development
/// interpreter passed as `python_override`.
pub fn python_program(exe: &Path, python_override: Option<PathBuf>) -> Result<PathBuf, String> {
    let bundled = exe
        .parent()
        .and_then(Path::parent)
        .map(|install| install.join("brain").join("python").join("python.exe"));
    match bundled {
        Some(p) if p.is_file() => Ok(p),
        other => Ok(python_override.filter(|p| p.is_file()).ok_or_else(|| match other {
            Some(p) => format!(
                "the bundled brain is missing at {}; reinstall Freefall",
                p.display()
            ),
            None => "the bundled brain is missing; reinstall Freefall".into(),
        })?),
    }
}

/// The brain the app starts with the chosen provider, decider and speech to
/// text (`Settings::spec`), on loopback. With Demo: a scripted planner,
/// decider and speech, no key and no network. `keys` reach this child only,
/// in its environment.
pub fn brain_command(
    exe: &Path,
    port: u16,
    python_override: Option<PathBuf>,
    log: PathBuf,
    settings: &Settings,
    keys: &[(String, String)],
) -> Result<BrainCommand, String> {
    let program = python_program(exe, python_override)?;
    let mut args = vec![
        "-B".into(),
        "-m".into(),
        "freefall.cli".into(),
        "serve".into(),
        "--host".into(),
        "127.0.0.1".into(),
        "--port".into(),
        port.to_string(),
    ];
    let mut env: Vec<(String, String)> = Vec::new();
    if settings.demo {
        // Fake planner, fake decider and fake speech: no key, no network.
        args.extend(["--provider", "fake:demo", "--decider", "fake", "--stt", "fake:"].map(String::from));
    } else {
        args.extend(["--provider".to_string(), settings.spec()]);
        if !settings.decider.is_empty() {
            args.extend(["--decider".to_string(), settings.decider.clone()]);
        }
        if !settings.stt.is_empty() {
            args.extend(["--stt".to_string(), settings.stt.clone()]);
        }
        env = keys
            .iter()
            .filter(|(k, v)| credentials::valid_account(k) && !v.trim().is_empty())
            .map(|(k, v)| (k.clone(), v.trim().to_string()))
            .collect();
    }
    Ok(BrainCommand {
        program,
        args,
        demo: settings.demo,
        log,
        env,
    })
}

/// The brain's setup check: `freefall setup --json` with the chosen
/// provider, decider and speech to text, the key accounts saved in the
/// Windows Credential Manager (names only) and the tunnel address. The
/// token reaches the child only in its environment (`FREEFALL_TUNNEL_TOKEN`).
pub fn setup_command(
    exe: &Path,
    python_override: Option<PathBuf>,
    settings: &Settings,
    saved: &[String],
) -> Result<(PathBuf, Vec<String>), String> {
    let program = python_program(exe, python_override)?;
    let mut args = vec![
        "-B".into(),
        "-m".into(),
        "freefall.cli".into(),
        "setup".into(),
        "--json".into(),
        "--provider".into(),
    ];
    args.push(if settings.provider.is_empty() {
        "OpenRouter".into()
    } else {
        settings.provider.clone()
    });
    if !settings.model.is_empty() {
        args.extend(["--model".into(), settings.model.clone()]);
    }
    if !settings.decider.is_empty() {
        args.extend(["--decider".into(), settings.decider.clone()]);
    }
    if !settings.stt.is_empty() {
        args.extend(["--stt".into(), settings.stt.clone()]);
    }
    if settings.onboarded {
        // Set up… again: the disclosure names the Live model's company too
        // (the first run has Live off, so it names only who receives data
        // now). The user accepts it there before Live can be turned on.
        args.extend(["--live-provider".into(), settings.live_spec()]);
        if settings.voice_stays_local() {
            args.push("--voice-local".into());
        }
    }
    if settings.voice {
        args.push("--voice".into());
    }
    if settings.memory {
        args.push("--memory-on".into());
    }
    if !settings.tunnel_url.is_empty() {
        args.extend(["--tunnel-url".into(), settings.tunnel_url.clone()]);
    }
    for account in saved {
        if credentials::valid_account(account) {
            args.extend(["--saved".into(), account.clone()]);
        }
    }
    Ok((program, args))
}

/// The brain's per-app notes command (`freefall notes --json ...`) run by
/// the bundled brain's Python directly: listing, adding, removing and
/// clearing notes work without a brain server.
pub fn notes_command(
    exe: &Path,
    python_override: Option<PathBuf>,
    action: &str,
    app: Option<&str>,
    note: Option<&str>,
) -> Result<(PathBuf, Vec<String>), String> {
    let program = python_program(exe, python_override)?;
    Ok((program, crate::app_notes::args(action, app, note, None)))
}

/// The brain's update command run by the bundled brain's Python directly:
/// `freefall update check --json` (or `download --json --progress --to
/// DIR`), in isolated mode (`-I`) so the user's Python setup stays out.
/// `--platform windows-x64` and the installed version are passed; the
/// signed manifest and the SHA-256 are checked by the brain.
pub fn update_command(
    exe: &Path,
    python_override: Option<PathBuf>,
    current: &str,
    download_to: Option<&str>,
) -> Result<(PathBuf, Vec<String>), String> {
    let program = python_program(exe, python_override)?;
    let rest = match download_to {
        Some(dir) => crate::update::download_args(current, dir),
        None => crate::update::check_args(current),
    };
    let mut args = vec!["-I".to_string(), "-B".to_string()];
    args.extend(rest);
    Ok((program, args))
}

/// The brain's on-device speech model command: `speech-model status`,
/// `install` or `remove` one model (the recommended `parakeet:v3` by
/// default). It runs the bundled brain's Python directly, so status,
/// download and removal work without a brain server.
pub fn speech_model_command(
    exe: &Path,
    python_override: Option<PathBuf>,
    action: &str,
    model: Option<&str>,
) -> Result<(PathBuf, Vec<String>), String> {
    let program = python_program(exe, python_override)?;
    let mut args = vec![
        "-B".into(),
        "-m".into(),
        "freefall.cli".into(),
        "speech-model".into(),
        action.to_string(),
    ];
    if matches!(action, "install" | "remove") {
        args.push(
            model
                .filter(|m| !m.is_empty())
                .unwrap_or("parakeet:v3")
                .to_string(),
        );
    }
    Ok((program, args))
}

/// A free loopback port for the Demo brain, so it never uses a brain someone
/// else started on 8765.
pub fn free_port() -> Result<u16, String> {
    let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| format!("cannot pick a port: {e}"))?;
    let port = listener
        .local_addr()
        .map_err(|e| format!("cannot read the picked port: {e}"))?
        .port();
    drop(listener);
    Ok(port)
}

/// Is something accepting TCP connections on the loopback port?
pub fn listening(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn has(args: &[String], a: &str, b: &str) -> bool {
        args.windows(2).any(|w| w[0].as_str() == a && w[1].as_str() == b)
    }

    #[test]
    fn settings_round_trip_and_unknown_values_are_off() {
        let s = Settings {
            onboarded: true,
            demo: true,
            provider: "OpenAI".into(),
            model: "gpt-6-luna".into(),
            decider: "openai:gpt-6-luna".into(),
            stt: "fake:".into(),
            voice: true,
            talk_key: Shortcut::parse("f9").unwrap(),
            open_key: Some(Shortcut::parse("ctrl+win+f8").unwrap()),
            stop_key: Some(Shortcut::parse("ctrl+alt+f9").unwrap()),
            memory: false,
            microphone: "Headset Microphone".into(),
            voice_engine: VoiceEngine::OpenAi,
            voice_name: "coral".into(),
            live_provider: "openai-realtime:gpt-realtime-2.1".into(),
            accepted: Some(vec!["Google".into(), "OpenAI".into()]),
            tunnel_url: "wss://abc.trycloudflare.com".into(),
            display: 2,
            private_app: "notepad".into(),
            exclude: vec!["keepass".into()],
            mode: Mode::Background,
            drive_consent: true,
            confirm: false,
            countdown: 7,
            pointer_speed: PointerSpeed::Slow,
            drawings: false,
            drawings_visible: false,
            update_daily: true,
            update_last_check: 1_800_000_000,
            web_dom: true,
            ocr: true,
            set_of_mark: true,
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        assert_eq!(parse_settings("onboarded=yes\ndemo=0\n"), Settings::default());
        assert_eq!(parse_settings(""), Settings::default());
        // An unknown provider or a bad decider is ignored, never stored.
        assert_eq!(parse_settings("provider=refused"), Settings::default());
        let s = parse_settings("provider=openai\ndecider=local;rm\naccepted=\nvoice=1\n");
        assert_eq!(s.provider, "OpenAI");
        assert_eq!(s.decider, "local");
        assert_eq!(s.accepted, Some(Vec::new())); // accepted with nobody
        assert!(s.voice);
        assert_eq!(parse_settings("tunnel=ws://evil.example").tunnel_url, "");
        assert_eq!(
            parse_settings("tunnel=wss://abc.trycloudflare.com").tunnel_url,
            "wss://abc.trycloudflare.com"
        );
        // A line that looks like a secret is never read into settings.
        assert!(!render_settings(&parse_settings("token=not-a-key\nkey=sk-1\n")).contains("sk-1"));
        // Demo is scripted, so nobody receives data and nothing is accepted.
        assert!(Settings { demo: true, ..Settings::default() }.recipients().is_empty());
        let s = Settings { provider: "Local".into(), ..Settings::default() };
        assert!(s.recipients().iter().all(|r| r != "OpenRouter" && r != "OpenAI"));
        // The sharing scope: display, Private app and excluded apps.
        let scope = parse_settings("display=2\nprivate=notepad\nexclude=keepass,1password\n");
        assert_eq!((scope.display, scope.private_app.as_str()), (2, "notepad"));
        assert_eq!(scope.exclude, vec!["keepass".to_string(), "1password".to_string()]);
        assert_eq!(parse_settings("display=0\n").display, 1);
        let bad = parse_settings("private=not a name\nexclude=keepass,bad name!,ok.exe\n");
        assert_eq!(bad.private_app, "", "an invalid app name is ignored");
        assert_eq!(bad.exclude, vec!["keepass".to_string(), "ok.exe".to_string()]);
        let screen = Settings { provider: "OpenAI".into(), ..Settings::default() };
        assert_eq!(screen.scope_title(true), "Screen → OpenAI");
        assert_eq!(screen.scope_title(false), "Shared with OpenAI when you ask");
        let private = Settings {
            provider: "OpenAI".into(),
            private_app: "Safari".into(),
            ..Settings::default()
        };
        assert_eq!(private.scope_title(true), "Private: Safari → OpenAI");
        assert_eq!(Settings { demo: true, ..Settings::default() }.scope_title(true), "Stays on this PC");
    }

    #[test]
    fn the_input_mode_is_opt_in_and_confirmations_wait_for_now_or_cancel() {
        let d = Settings::default();
        assert_eq!(
            (d.mode, d.drive_consent, d.confirm, d.countdown, d.pointer_speed),
            (Mode::DryRun, false, true, 3, PointerSpeed::Normal)
        );
        assert_eq!(d.input_mode().unwrap(), Mode::DryRun);
        // Drive is refused until the user opts in (never silently dry-run).
        let drive = Settings { mode: Mode::Drive, ..Settings::default() };
        assert!(drive.input_mode().unwrap_err().contains("Allow Drive mode"));
        let ok = Settings { mode: Mode::Drive, drive_consent: true, ..Settings::default() };
        assert_eq!(ok.input_mode().unwrap(), Mode::Drive);
        assert_eq!(ok.confirm_policy(), ConfirmPolicy::Ask);
        assert_eq!(Settings { confirm: false, ..Settings::default() }.confirm_policy(), ConfirmPolicy::Deny);
        // Guide is a valid non-acting mode and needs no consent.
        assert_eq!(Settings { mode: Mode::Guide, ..Settings::default() }.input_mode().unwrap(), Mode::Guide);
        // The file round-trip keeps mode, consent, countdown and pointer speed.
        let s = Settings {
            mode: Mode::Guide,
            drive_consent: true,
            confirm: false,
            countdown: 10,
            pointer_speed: PointerSpeed::Fast,
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        let p = parse_settings(
            "mode=background\nmode=bogus\ndrive=1\nconfirm=0\ncountdown=99\ncountdown=4\npointer_speed=slow\n",
        );
        assert_eq!(
            (p.mode, p.drive_consent, p.confirm, p.countdown, p.pointer_speed),
            (Mode::Background, true, false, 4, PointerSpeed::Slow)
        );
        // Unknown values leave the defaults alone.
        let p = parse_settings("mode=bogus\ndrive=yes\nconfirm=yes\ncountdown=0\npointer_speed=warp\n");
        assert_eq!(p, Settings::default());
    }

    #[test]
    fn drawing_settings_default_on_and_round_trip() {
        let d = Settings::default();
        assert!(d.drawings && d.drawings_visible);
        let s = Settings {
            drawings: false,
            drawings_visible: false,
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        let p = parse_settings("drawings=0\ndrawings_visible=yes\ndrawings=bogus\n");
        assert_eq!((p.drawings, p.drawings_visible), (false, true));
        let p = parse_settings("drawings=1\ndrawings_visible=0\n");
        assert_eq!((p.drawings, p.drawings_visible), (true, false));
    }

    #[test]
    fn update_settings_are_opt_in_and_round_trip() {
        let d = Settings::default();
        assert!(!d.update_daily, "the daily check is off by default");
        assert_eq!(d.update_last_check, 0, "never checked yet");
        let s = Settings {
            update_daily: true,
            update_last_check: 1_800_000_000,
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        assert!(!render_settings(&Settings::default()).contains("update_last_check"));
        let p = parse_settings("update_daily=1\nupdate_last_check=1800000000\n");
        assert_eq!((p.update_daily, p.update_last_check), (true, 1_800_000_000));
        let p = parse_settings("update_daily=yes\nupdate_last_check=soon\n");
        assert_eq!((p.update_daily, p.update_last_check), (false, 0));
        let p = parse_settings("update_daily=0\n");
        assert!(!p.update_daily);
    }

    #[test]
    fn ocr_and_set_of_mark_are_opt_in_and_round_trip() {
        let d = Settings::default();
        assert!(!d.ocr && !d.set_of_mark, "both off by default");
        assert!(render_settings(&d).contains("ocr=0\n") && render_settings(&d).contains("set_of_mark=0\n"));
        let s = Settings {
            ocr: true,
            set_of_mark: true,
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        let p = parse_settings("ocr=1\nset_of_mark=1\n");
        assert!(p.ocr && p.set_of_mark);
        let p = parse_settings("ocr=0\nset_of_mark=0\n");
        assert!(!p.ocr && !p.set_of_mark);
        // Unknown values keep the safe default (off).
        let p = parse_settings("ocr=yes\nset_of_mark=on\n");
        assert!(!p.ocr && !p.set_of_mark);
    }

    #[test]
    fn web_dom_is_opt_in_and_round_trips() {
        assert!(!Settings::default().web_dom, "off by default");
        let s = Settings {
            web_dom: true,
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        assert!(render_settings(&s).contains("web_dom=1\n"));
        assert!(parse_settings("web_dom=1\n").web_dom);
        assert!(!parse_settings("web_dom=0\n").web_dom);
        assert!(!parse_settings("web_dom=yes\n").web_dom, "unknown values are off");
    }

    #[test]
    fn the_update_command_runs_the_brains_updater() {
        let dir = std::env::temp_dir().join(format!("freefall-tray-update-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let exe = dir.join("bin").join("freefall-tray.exe");
        let py = dir.join("python.exe");
        std::fs::write(&py, b"").unwrap();
        let (_, args) = update_command(&exe, Some(py.clone()), "0.2.0", None).unwrap();
        assert_eq!(args[0], "-I");
        let head: Vec<&str> = args[1..].iter().map(String::as_str).collect();
        assert_eq!(
            head,
            [
                "-B",
                "-m",
                "freefall.cli",
                "update",
                "check",
                "--json",
                "--current",
                "0.2.0",
                "--platform",
                "windows-x64"
            ]
        );
        let (_, args) =
            update_command(&exe, Some(py.clone()), "0.2.0", Some("C:\\p\\Updates")).unwrap();
        assert!(args.windows(2).any(|w| w == ["--to", "C:\\p\\Updates"]));
        assert!(args.iter().any(|a| a == "download"));
        assert!(args.iter().any(|a| a == "--progress"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn voice_settings_default_off_and_round_trip() {
        let d = Settings::default();
        assert!(!d.voice);
        assert_eq!(
            (d.talk_key, d.microphone.as_str(), d.voice_engine, d.voice_name.as_str()),
            (Shortcut::default_talk(), "", VoiceEngine::System, "")
        );
        assert_eq!(d.talk_key.label(), "Ctrl+Space");
        assert_eq!(d.open_key.map(|k| k.label()), Some("Win+Shift+Space".into()));
        assert_eq!(d.stop_key, None);
        assert!(d.memory);
        assert_eq!(VoiceEngine::System.label(), "On this PC");
        // Every preset parses back from its wire name and label.
        for k in Shortcut::PRESETS {
            assert_eq!(Shortcut::parse(&k.as_str()), Some(k));
            assert_eq!(Shortcut::parse(&k.label()), Some(k));
        }
        assert_eq!(
            Shortcut::parse("Ctrl + Shift + Space"),
            Some(Shortcut::parse("ctrl+shift+space").unwrap())
        );
        assert_eq!(Shortcut::parse("space"), Some(Shortcut::parse("space").unwrap()));
        assert_eq!(Shortcut::parse("ctrl+shift"), None, "no non-modifier key");
        assert_eq!(Shortcut::parse("ctrl+a+b"), None, "two keys");
        assert_eq!(Shortcut::parse("ctrl+bogus"), None);
        assert_eq!(Shortcut::parse(""), None);
        assert_eq!(VoiceEngine::parse("openai"), Some(VoiceEngine::OpenAi));
        assert_eq!(VoiceEngine::parse("cloud"), Some(VoiceEngine::OpenAi));
        assert_eq!(VoiceEngine::parse("system"), Some(VoiceEngine::System));
        assert_eq!(VoiceEngine::parse("bogus"), None);
        // The talk keys: main key plus every modifier of the chord.
        let down = |held: &[u32]| {
            let held = held.to_vec();
            move |vk: u32| held.contains(&vk)
        };
        let ctrl_space = Shortcut::parse("ctrl+space").unwrap();
        let ctrl_shift_space = Shortcut::parse("ctrl+shift+space").unwrap();
        let f8 = Shortcut::parse("f8").unwrap();
        let f9 = Shortcut::parse("f9").unwrap();
        assert!(!ctrl_space.held(down(&[0x20])), "Space alone is not Ctrl+Space");
        assert!(!ctrl_space.held(down(&[0x11])));
        assert!(ctrl_space.held(down(&[0x11, 0x20])));
        assert!(ctrl_shift_space.held(down(&[0x11, 0x10, 0x20])));
        assert!(!ctrl_shift_space.held(down(&[0x11, 0x20])));
        assert!(f8.held(down(&[0x77])));
        assert!(!f9.held(down(&[0x77])));
        assert!(f9.held(down(&[0x78])));
        // Win accepts either Windows key.
        let open = Shortcut::default_open();
        assert!(open.held(down(&[0x5B, 0x10, 0x20])));
        assert!(open.held(down(&[0x5C, 0x10, 0x20])));
        assert_eq!(open.words(), "Windows, Shift and Space");
        assert!(TEST_REPLY_TEXT.contains("Hold the talk keys"));

        // The file round-trip keeps the shortcuts, memory, microphone and voices.
        let s = Settings {
            voice: true,
            talk_key: Shortcut::parse("ctrl+alt+space").unwrap(),
            open_key: Some(Shortcut::parse("ctrl+win+pause").unwrap()),
            stop_key: Some(Shortcut::parse("ctrl+alt+f9").unwrap()),
            memory: false,
            microphone: "Microphone Array (Realtek)".into(),
            voice_engine: VoiceEngine::OpenAi,
            voice_name: "shimmer".into(),
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        let p = parse_settings(
            "talk_key=f8\ntalk_key=bogus\nopen_key=\nstop_key=ctrl+alt+f9\nmemory=0\nmicrophone=  Headset  \nmicrophone=bad\u{7}name\nvoice_engine=openai\nvoice_name=coral\nvoice_name=bad\u{1}one\n",
        );
        let stop_alt_f9 = Shortcut::parse("ctrl+alt+f9").unwrap();
        assert_eq!(
            (p.talk_key, p.open_key, p.stop_key, p.memory, p.microphone.as_str(), p.voice_engine, p.voice_name.as_str()),
            (
                f8,
                None,
                Some(stop_alt_f9),
                false,
                "Headset",
                VoiceEngine::OpenAi,
                "coral"
            )
        );
        let p = parse_settings("talk_key=bogus\nopen_key=bogus\nstop_key=bogus\nmemory=yes\nvoice_engine=bogus\nvoice=yes\n");
        assert_eq!(p, Settings::default());
    }

    #[test]
    fn shortcuts_are_configurable_and_conflicts_are_refused_or_warned() {
        let talk = Shortcut::parse("ctrl+alt+k").unwrap();
        let open = Shortcut::default_open();
        let stop = Shortcut::parse("alt+f9").unwrap();
        let short = talk;
        assert!(shortcut_allowed(talk, &[Some(open), Some(stop)]));
        assert!(shortcut_allowed(stop, &[Some(talk), Some(open)]));
        // A duplicate of another Freefall shortcut is refused.
        let dup = shortcut_conflict(open, &[Some(talk), Some(open)]).unwrap();
        assert!(dup.blocking && dup.message.contains("already a Freefall shortcut"), "{}", dup.message);
        // A plain letter or Space would fire while typing.
        let plain = Shortcut::parse("space").unwrap();
        let c = shortcut_conflict(plain, &[]).unwrap();
        assert!(c.blocking && c.message.contains("Add Ctrl, Alt or Win"), "{}", c.message);
        // Function keys are fine without a modifier.
        assert!(shortcut_allowed(Shortcut::parse("f9").unwrap(), &[]));
        // Esc is kept for stopping.
        let esc = shortcut_conflict(Shortcut::parse("esc").unwrap(), &[]).unwrap();
        assert!(esc.blocking && esc.message.contains("Esc twice always stops"), "{}", esc.message);
        // Windows' own shortcuts: copy is refused, Win+Space only warns.
        assert!(!shortcut_allowed(Shortcut::parse("ctrl+c").unwrap(), &[]));
        let warn = shortcut_conflict(Shortcut::parse("win+space").unwrap(), &[]).unwrap();
        assert!(!warn.blocking && warn.message.contains("switching the keyboard input"), "{}", warn.message);
        // A saved shortcut that became unsafe (duplicate) falls back on load.
        let s = parse_settings(&render_settings(&Settings {
            talk_key: short,
            open_key: Some(short),
            stop_key: Some(short),
            ..Settings::default()
        }));
        assert_eq!(s.talk_key, short);
        assert_eq!(s.open_key, None, "a duplicate is dropped");
        assert_eq!(s.stop_key, None);
        // The open shortcut can be turned off and stays off on reload.
        let off = parse_settings(&render_settings(&Settings {
            open_key: None,
            ..Settings::default()
        }));
        assert_eq!(off.open_key, None);
        // The first-run check names memory when it is on.
        let root = std::env::temp_dir().join("freefall-tray-setup-memory");
        let exe = root.join("bin").join("freefall-windows.exe");
        let python = root.join("brain").join("python").join("python.exe");
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(&python, b"fixture").unwrap();
        let (program, args) = setup_command(&exe, None, &Settings::default(), &[]).unwrap();
        assert_eq!(program, python);
        assert!(args.contains(&"--memory-on".to_string()));
        let (_, off_args) = setup_command(
            &exe,
            None,
            &Settings {
                memory: false,
                ..Settings::default()
            },
            &[],
        )
        .unwrap();
        assert!(!off_args.contains(&"--memory-on".to_string()));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn the_speech_model_command_runs_status_install_and_remove() {
        let root = std::env::temp_dir().join("freefall-tray-speech-model");
        let exe = root.join("bin").join("freefall-windows.exe");
        let python = root.join("brain").join("python").join("python.exe");
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(&python, b"fixture").unwrap();

        let (program, args) = speech_model_command(&exe, None, "status", None).unwrap();
        assert_eq!(program, python);
        assert_eq!(&args[..5], ["-B", "-m", "freefall.cli", "speech-model", "status"]);
        assert_eq!(args.len(), 5, "status names no model");

        let (_, args) = speech_model_command(&exe, None, "install", None).unwrap();
        assert_eq!(args.last().unwrap(), "parakeet:v3");
        let (_, args) = speech_model_command(&exe, None, "install", Some("whisper:small")).unwrap();
        assert_eq!(args.last().unwrap(), "whisper:small");
        let (_, args) = speech_model_command(&exe, None, "remove", Some("whisper:turbo")).unwrap();
        assert_eq!(args[4], "remove");
        assert_eq!(args.last().unwrap(), "whisper:turbo");

        let missing = std::env::temp_dir().join("freefall-no-install-speech").join("bin").join("freefall-windows.exe");
        let err = speech_model_command(&missing, None, "status", None).unwrap_err();
        assert!(err.contains("bundled brain is missing"), "{err}");
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn the_first_run_explains_sharing_and_offers_the_safe_demo() {
        let text = FIRST_RUN_TEXT.to_lowercase();
        for word in [
            "screen frames",
            "requests you type",
            "nothing is captured or sent",
            "try demo",
            "no key, no network",
            "dry-runs",
            "clicks or types nothing",
            "quit stops the brain",
        ] {
            assert!(text.contains(word), "missing {word:?} in first-run text");
        }
        assert!(DEMO_REQUEST.contains("Dry run"));
    }

    #[test]
    fn live_provider_is_supported_and_named_only_when_live() {
        let d = Settings::default();
        assert_eq!(d.live_provider, "gemini-live:gemini-4-live");
        assert_eq!(
            live_for_app(Some("openai-realtime:gpt-realtime-2.1")),
            "openai-realtime:gpt-realtime-2.1"
        );
        assert_eq!(live_for_app(Some("gemini:gemini-4-live")), "gemini:gemini-4-live");
        for bad in ["qwen:qwen3.8-omni-flash-realtime", "dashscope:x", "fake:fixture", "nope:x"] {
            assert_eq!(live_for_app(Some(bad)), LIVE_DEFAULT, "{bad}");
        }
        assert_eq!(live_for_app(None), LIVE_DEFAULT);
        assert_eq!(
            parse_settings("live_provider=openai-realtime:gpt-realtime-2.1").live_provider,
            "openai-realtime:gpt-realtime-2.1"
        );
        assert_eq!(parse_settings("live_provider=fake:fixture").live_provider, LIVE_DEFAULT);
        let s = Settings {
            live_provider: "openai-realtime:gpt-realtime-2.1".into(),
            ..Settings::default()
        };
        assert_eq!(parse_settings(&render_settings(&s)), s);
        assert_eq!(
            live_provider_named("gemini:gemini-4-live").unwrap().name,
            "Gemini Live"
        );
        assert_eq!(
            live_provider_named("openai-realtime:gpt-realtime-2.1").unwrap().name,
            "OpenAI Realtime"
        );
        assert!(live_provider_named("fake:fixture").is_none());
        // Demo uses the scripted live model: no key and no recipient.
        let demo = Settings {
            demo: true,
            ..Settings::default()
        };
        assert_eq!(demo.live_spec(), "fake:fixture");
        assert!(!demo.voice_stays_local());
        assert!(demo.recipients_for(true).is_empty());
        assert!(demo.brain_key_accounts().is_empty());
        // Live off: recipients omit the live company; Live on names it.
        let s = Settings::default();
        assert_eq!(s.recipients_for(false), vec!["OpenRouter".to_string()]);
        assert_eq!(
            s.recipients_for(true),
            vec!["OpenRouter".to_string(), "Google".to_string()]
        );
        assert_eq!(s.scope_title_for(true, false), "Screen → OpenRouter");
        assert_eq!(s.scope_title_for(true, true), "Screen → OpenRouter, Google");
        // Local-only speech disables Live and never names its company.
        for stt in ["whisper-local", "parakeet:v3", "canary:180m-flash", "whisper:small", "whisper:turbo"] {
            let s = Settings {
                stt: stt.into(),
                accepted: Some(vec!["OpenRouter".into(), "Google".into()]),
                ..Settings::default()
            };
            assert!(s.voice_stays_local(), "{stt}");
            assert_eq!(s.scope_title_for(true, true), "Screen → OpenRouter");
            assert_eq!(s.recipients_for(true), vec!["OpenRouter".to_string()]);
        }
        let s = Settings {
            provider: "OpenAI".into(),
            decider: "local".into(),
            ..Settings::default()
        };
        assert_eq!(s.scope_title_for(true, true), "Screen → OpenAI, Google");
        assert_eq!(s.scope_title_for(true, false), "Screen → OpenAI");
    }

    #[test]
    fn the_bundled_brain_is_started_on_loopback() {
        let root = std::env::temp_dir().join("freefall-tray-command");
        let exe = root.join("bin").join("freefall-windows.exe");
        let python = root.join("brain").join("python").join("python.exe");
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(&python, b"fixture").unwrap();

        let normal =
            brain_command(&exe, BRAIN_PORT, None, root.join("brain.log"), &Settings::default(), &[]).unwrap();
        assert_eq!(normal.program, python);
        assert!(!normal.demo);
        assert!(has(&normal.args, "--host", "127.0.0.1"));
        assert!(has(&normal.args, "--port", "8765"));
        assert!(has(&normal.args, "--provider", "openrouter:google/gemini-3.1-flash-lite"));
        assert!(has(&normal.args, "--decider", "local"));
        assert!(!normal.args.iter().any(|a| a == "--stt"));
        assert!(normal.env.is_empty());

        let s = Settings {
            provider: "OpenAI".into(),
            model: "gpt-6-luna".into(),
            decider: "openai:gpt-6-luna".into(),
            stt: "fake:".into(),
            ..Settings::default()
        };
        let keys = vec![("OPENAI_API_KEY".to_string(), "sk-test".to_string())];
        let picked = brain_command(&exe, BRAIN_PORT, None, root.join("brain.log"), &s, &keys).unwrap();
        assert!(has(&picked.args, "--provider", "openai:gpt-6-luna"));
        assert!(has(&picked.args, "--decider", "openai:gpt-6-luna"));
        assert!(has(&picked.args, "--stt", "fake:"));
        // The key goes to the child's environment only, never into arguments.
        assert_eq!(picked.env, keys);
        assert!(!picked.args.iter().any(|a| a.contains("sk-test")));

        let demo_settings = Settings {
            demo: true,
            ..Settings::default()
        };
        let demo = brain_command(&exe, 4567, None, root.join("brain.log"), &demo_settings, &keys).unwrap();
        assert_eq!(demo.program, python);
        assert!(demo.demo);
        assert!(has(&demo.args, "--port", "4567"));
        assert!(has(&demo.args, "--provider", "fake:demo"));
        assert!(has(&demo.args, "--decider", "fake"));
        assert!(has(&demo.args, "--stt", "fake:"));
        assert!(demo.env.is_empty(), "Demo gets no key at all");
        assert!(!demo.args.iter().any(|a| a.contains("http")));

        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_missing_bundled_brain_is_named() {
        let exe = std::env::temp_dir().join("freefall-no-install").join("bin").join("freefall-windows.exe");
        let err =
            brain_command(&exe, BRAIN_PORT, None, exe.with_extension("log"), &Settings::default(), &[]).unwrap_err();
        assert!(err.contains("bundled brain is missing"), "{err}");
        assert!(err.contains("reinstall Freefall"), "{err}");
    }

    #[test]
    fn demo_can_pick_a_free_loopback_port() {
        let port = free_port().unwrap();
        assert_ne!(port, 0);
    }

    #[test]
    fn the_setup_check_passes_the_picked_model_and_saved_key_names() {
        let root = std::env::temp_dir().join("freefall-tray-setup");
        let exe = root.join("bin").join("freefall-windows.exe");
        let python = root.join("brain").join("python").join("python.exe");
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(&python, b"fixture").unwrap();
        let s = Settings {
            provider: "OpenRouter".into(),
            model: "google/gemini-3.1-flash-lite".into(),
            decider: "structured:openrouter:google/gemini-3.1-flash-lite".into(),
            stt: "fake:".into(),
            voice: true,
            tunnel_url: "wss://abc.trycloudflare.com".into(),
            ..Settings::default()
        };
        let saved = vec!["OPENROUTER_API_KEY".to_string(), "not valid".to_string()];
        let (program, args) = setup_command(&exe, None, &s, &saved).unwrap();
        assert_eq!(program, python);
        assert!(has(&args, "-m", "freefall.cli"));
        assert!(args.iter().any(|a| a == "setup") && args.iter().any(|a| a == "--json"));
        assert!(has(&args, "--provider", "OpenRouter"));
        assert!(has(&args, "--model", "google/gemini-3.1-flash-lite"));
        assert!(has(&args, "--decider", "structured:openrouter:google/gemini-3.1-flash-lite"));
        assert!(has(&args, "--stt", "fake:"));
        assert!(has(&args, "--tunnel-url", "wss://abc.trycloudflare.com"));
        assert!(args.contains(&"--voice".to_string()));
        assert_eq!(args.iter().filter(|a| a.as_str() == "--saved").count(), 1);
        assert!(has(&args, "--saved", "OPENROUTER_API_KEY"));
        let _ = std::fs::remove_dir_all(root);
    }
}
