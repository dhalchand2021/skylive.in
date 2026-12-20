//! The first-run window, matching the macOS 7-screen (Welcome + 6 steps)
//! onboarding 1:1: Welcome, 1 Model, 2 What is sent, 3 Permissions, 4 Voice,
//! 5 Modes, 6 First try. Each step has a full-bleed sky-to-peach hero band,
//! 6-segment progress indicator, big type, and WCAG AA colours.
//!
//! The order and gates are [`Flow`], a pure state machine: Skip never passes
//! the disclosure (`Share`) or `Permissions`, nothing may be sent before the
//! disclosure is accepted for every company that would receive data, and Done
//! needs both consent and the permissions page shown.

use freefall_client_core::protocol::Mode;

use super::brain::{self, ChatGptSignIn};
use super::choice;
use super::disclosure;
use super::draw::{Align, FieldId, Glyph, Hit, Input, Measure, Op, Paint, Rect, Scene, Setting};
use super::keycheck::{Draft, Phase, Verdict};
use super::store::{CaptureMode, VoiceEngine};
use super::theme::{Appearance, BuddyState, Font, Rgba, hex};

pub const WIDTH: f32 = 720.0;
pub const HEIGHT: f32 = 700.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Step {
    Welcome,
    Model,
    Share,
    Permissions,
    Voice,
    Modes,
    FirstTry,
}

impl Step {
    pub const ALL: [Step; 7] = [
        Step::Welcome,
        Step::Model,
        Step::Share,
        Step::Permissions,
        Step::Voice,
        Step::Modes,
        Step::FirstTry,
    ];

    /// Total numbered steps after Welcome (`1 of 6` .. `6 of 6`).
    pub const NUMBERED_COUNT: usize = 6;

    pub fn name(self) -> &'static str {
        match self {
            Step::Welcome => "Welcome",
            Step::Model => "Model",
            Step::Share => "What is sent",
            Step::Permissions => "Permissions",
            Step::Voice => "Voice",
            Step::Modes => "Modes",
            Step::FirstTry => "First try",
        }
    }

    /// 1..=6 for the numbered steps; None for Welcome.
    pub fn number(self) -> Option<usize> {
        let i = self as usize;
        (i > 0).then_some(i)
    }

    /// Saved between launches: stable words, not positions.
    pub fn key(self) -> &'static str {
        match self {
            Step::Welcome => "welcome",
            Step::Model => "model",
            Step::Share => "share",
            Step::Permissions => "permissions",
            Step::Voice => "voice",
            Step::Modes => "modes",
            Step::FirstTry => "firstTry",
        }
    }

    /// Parses current keys and legacy 3-step keys (`agent` -> `Model`, `practice` -> `FirstTry`).
    pub fn from_key(k: &str) -> Option<Step> {
        match k {
            "agent" => Some(Step::Model),
            "practice" => Some(Step::FirstTry),
            _ => Step::ALL.into_iter().find(|s| s.key() == k),
        }
    }

    /// Skip never moves past a gate.
    pub fn is_gate(self) -> bool {
        self == Step::Share || self == Step::Permissions
    }

    fn next(self) -> Option<Step> {
        Step::ALL.get(self as usize + 1).copied()
    }

    fn previous(self) -> Option<Step> {
        (self as usize).checked_sub(1).map(|i| Step::ALL[i])
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Flow {
    pub step: Step,
    seen: Vec<Step>,
    pub finished: bool,
}

impl Default for Flow {
    fn default() -> Self {
        Flow {
            step: Step::Welcome,
            seen: vec![Step::Welcome],
            finished: false,
        }
    }
}

impl Flow {
    pub fn seen(&self, s: Step) -> bool {
        self.seen.contains(&s)
    }

    pub fn can_go_back(&self) -> bool {
        self.step != Step::Welcome && !self.finished
    }

    /// Skip is offered on every step except Welcome, gates (`Share`,
    /// `Permissions`), and `FirstTry` (Done already finishes).
    pub fn can_skip(&self) -> bool {
        !self.step.is_gate() && !matches!(self.step, Step::Welcome | Step::FirstTry) && !self.finished
    }

    /// `consent`: the accepted disclosure covers everyone who would receive data.
    pub fn can_continue(&self, consent: bool) -> bool {
        !self.finished
            && match self.step {
                Step::Share => consent,
                Step::FirstTry => self.can_finish(consent),
                _ => true,
            }
    }

    /// May anything be sent (a frame, audio, a request to the model)? Only
    /// after the disclosure was shown and accepted for everyone.
    pub fn may_send(&self, consent: bool) -> bool {
        consent && self.seen(Step::Share) && self.step > Step::Share
    }

    /// Done needs the consent and the permissions page shown.
    pub fn can_finish(&self, consent: bool) -> bool {
        consent && self.seen(Step::Share) && self.seen(Step::Permissions)
    }

    pub fn can_enter(&self, s: Step, consent: bool) -> bool {
        s <= Step::Share || (consent && self.seen(Step::Share))
    }

    fn go(&mut self, s: Step) {
        self.step = s;
        if !self.seen.contains(&s) {
            self.seen.push(s);
        }
    }

    /// Continue; on the last page it finishes. False when refused.
    pub fn next(&mut self, consent: bool) -> bool {
        if !self.can_continue(consent) {
            return false;
        }
        let Some(n) = self.step.next() else {
            self.finished = true;
            return true;
        };
        if !self.can_enter(n, consent) {
            return false;
        }
        self.go(n);
        true
    }

    pub fn back(&mut self) -> bool {
        match self.step.previous().filter(|_| self.can_go_back()) {
            Some(p) => {
                self.go(p);
                true
            }
            None => false,
        }
    }

    /// Where Skip goes: the next gate, else `FirstTry`. Never past a gate.
    pub fn skip_target(&self) -> Option<Step> {
        if !self.can_skip() {
            return None;
        }
        Step::ALL
            .into_iter()
            .find(|s| *s > self.step && s.is_gate())
            .or(Some(Step::FirstTry))
    }

    pub fn skip(&mut self, consent: bool) -> bool {
        match self.skip_target().filter(|t| self.can_enter(*t, consent)) {
            Some(t) => {
                self.go(t);
                true
            }
            None => false,
        }
    }

    /// Where a first run left off, reached through the same moves and gates
    /// as by hand: without the consent it stops at the disclosure.
    pub fn resume(saved: Option<&str>, consent: bool) -> Flow {
        let mut f = Flow::default();
        if let Some(target) = saved.and_then(Step::from_key) {
            while f.step < target && f.next(consent) {}
        }
        f
    }

    /// Walk straight to `step` with consent given (tests & previews).
    pub fn walked(to: Step) -> Flow {
        let mut f = Flow::default();
        while f.step < to && f.next(true) {}
        f
    }
}

/// The four top-level model categories on step 1 (matching Screenshot 2).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ModelKind {
    ChatGpt,
    OpenAi,
    Other,
    Local,
    Demo,
}

/// Providers under the "Other providers" card.
pub const OTHER_PROVIDERS: [&str; 5] = ["OpenRouter", "Anthropic", "Gemini", "DeepSeek", brain::CUSTOM_PROVIDER];

pub fn model_kind(provider: &str) -> ModelKind {
    if provider.eq_ignore_ascii_case(brain::CHATGPT_PROVIDER) {
        ModelKind::ChatGpt
    } else if provider.eq_ignore_ascii_case("OpenAI") {
        ModelKind::OpenAi
    } else if provider.eq_ignore_ascii_case("Local") {
        ModelKind::Local
    } else if provider.eq_ignore_ascii_case("Demo") {
        ModelKind::Demo
    } else {
        ModelKind::Other
    }
}

/// The scripted first try: Background mode on a practice directory drawn
/// in the window. No model, no capture, no input is sent anywhere.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Guide {
    #[default]
    Idle,
    Asked,
    ClickField,
    Typing,
    PressSearch,
    Done,
}

impl Guide {
    pub const SCRIPT: [Guide; 5] = [
        Guide::Asked,
        Guide::ClickField,
        Guide::Typing,
        Guide::PressSearch,
        Guide::Done,
    ];

    pub fn running(self) -> bool {
        !matches!(self, Guide::Idle | Guide::Done)
    }

    pub fn caption(self) -> &'static str {
        match self {
            Guide::Idle => "Watch it search a practice app.",
            Guide::Asked => "You said: search the directory for Jev.",
            Guide::ClickField => "Clicking the search field",
            Guide::Typing => "Typing Jev",
            Guide::PressSearch => "Pressing Search",
            Guide::Done => "Done. Your pointer never moved.",
        }
    }

    /// The phase `t` seconds after Show me (1.1 s each, as on macOS).
    pub fn at(t: f64) -> Guide {
        if t < 0.0 {
            return Guide::Idle;
        }
        let i = (t / 1.1) as usize;
        Guide::SCRIPT[i.min(Guide::SCRIPT.len() - 1)]
    }
}

/// The practice dry run on your own screen.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub enum Demo {
    #[default]
    Idle,
    Running,
    Done {
        planned: usize,
    },
    Failed(String),
}

pub const INSTANT_DEMO: &str = "scroll down";
pub const DRY_RUN_TEXT: &str =
    "Find the most obvious button on screen and say what it does. Dry run: do not change anything.";

/// The first-run colours (every text pair at least WCAG AA, matching macOS `OnboardingStyle.swift`).
#[derive(Debug, Clone, Copy)]
pub struct Ob {
    pub ink: Rgba,
    pub ink2: Rgba,
    pub surface: Rgba,
    pub card: Rgba,
    pub card_on: Rgba,
    pub action: Rgba,
    pub action_text: Rgba,
    pub accent_text: Rgba,
    pub ok: Rgba,
    pub line: Rgba,
    pub hero_ink: Rgba,
    pub sky: [Rgba; 4],
}

impl Ob {
    pub fn new(a: Appearance) -> Ob {
        let dark = a == Appearance::Dark;
        let c = |l: u32, d: u32| hex(if dark { d } else { l }, 1.0);
        Ob {
            ink: c(0x15171C, 0xF3F4F7),
            ink2: c(0x50555F, 0xB4B9C4),
            surface: c(0xFFFFFF, 0x17191F),
            card: c(0xF6F7F9, 0x22252D),
            card_on: c(0xFFF3EE, 0x3A2620),
            action: hex(0xC93C12, 1.0),
            action_text: Rgba::WHITE,
            accent_text: c(0xB33A10, 0xFF9A78),
            ok: c(0x137A50, 0x4FD39A),
            line: c(0xD5D8DE, 0x3A3E48),
            hero_ink: c(0x15171C, 0xFFFFFF),
            sky: if dark {
                [
                    hex(0x121A33, 1.0),
                    hex(0x1E2747, 1.0),
                    hex(0x3B2E4A, 1.0),
                    hex(0x5A3542, 1.0),
                ]
            } else {
                [
                    hex(0xA9C6F2, 1.0),
                    hex(0xD3DCEF, 1.0),
                    hex(0xF8D9C2, 1.0),
                    hex(0xF6BE9E, 1.0),
                ]
            },
        }
    }
}

/// Everything a page shows.
pub struct Setup<'a> {
    pub flow: &'a Flow,
    pub provider: &'a str,
    pub model: &'a str,
    pub custom_model_url: &'a str,
    pub custom_model_alias: &'a str,
    pub custom_allow_http: bool,
    pub custom_url_error: Option<&'a str>,
    pub key_saved: &'a dyn Fn(&str) -> bool,
    pub chatgpt_sign_in: ChatGptSignIn,
    pub local_base_url: Option<&'a str>,
    /// Who receives data with the selected model.
    pub recipients: &'a [String],
    pub disclosure: &'a str,
    pub disclosure_new: Option<&'a str>,
    pub consent: bool,
    pub capture_mode: CaptureMode,
    pub private_app: &'a str,
    pub sending_text: &'a str,
    pub draft: &'a Draft,
    /// Acting in apps, screen capture, microphone (`PERMISSIONS` order).
    pub grants: [bool; 3],
    pub check: Phase,
    pub mode: Mode,
    pub confirm_risky: bool,
    pub voice_local: bool,
    pub voice_on: bool,
    pub voice_engine: VoiceEngine,
    pub talk_hotkey: &'a str,
    pub open_at_sign_in: bool,
    pub memory_enabled: bool,
    pub hotkey: &'a str,
    pub hotkey_note: Option<&'a str>,
    pub guide: Guide,
    pub demo: &'a Demo,
    pub demo_note: Option<&'a str>,
    pub clock: f64,
    pub hover: Option<Hit>,
    pub scroll: f32,
    /// The window's height (shorter screens scroll the middle).
    pub height: f32,
}

impl Setup<'_> {
    fn chosen(&self) -> brain::Provider {
        brain::provider(self.provider)
    }

    fn has_key(&self) -> bool {
        let p = self.chosen();
        if p.vendor == "chatgpt" {
            return self.chatgpt_sign_in.usable();
        }
        if p.vendor == "openai-compatible" {
            return !self.custom_model_url.trim().is_empty() && !self.model.trim().is_empty();
        }
        p.key_account.is_none_or(|a| (self.key_saved)(a))
    }

    fn data_line(&self, provider: &str) -> String {
        let model = if provider.eq_ignore_ascii_case(self.provider) {
            self.model
        } else {
            brain::provider(provider).default_model
        };
        let (custom_url, custom_alias) = if brain::is_custom_provider(provider) {
            let valid_url = self.custom_url_error.is_none()
                && brain::validate_custom_model_url(self.custom_model_url, self.custom_allow_http)
                    .is_ok_and(|u| !u.is_empty());
            if !valid_url {
                return "Set an API URL to see where data goes".into();
            }
            (
                Some(self.custom_model_url),
                (!self.custom_model_alias.trim().is_empty()).then_some(self.custom_model_alias),
            )
        } else {
            (None, None)
        };
        let r = disclosure::recipients_with_custom(
            provider,
            model,
            None,
            (self.key_saved)("OPENAI_API_KEY"),
            self.local_base_url,
            custom_url,
            custom_alias,
            self.voice_local,
            None,
        );
        disclosure::data_line(&r)
    }

    pub fn primary_title(&self) -> &'static str {
        match self.flow.step {
            Step::Welcome => "Get started",
            Step::Share => "I understand",
            Step::FirstTry => "Done",
            _ => "Continue",
        }
    }

    pub fn primary_enabled(&self) -> bool {
        match self.flow.step {
            Step::Share => !(self.capture_mode == CaptureMode::App && self.private_app.trim().is_empty()),
            Step::FirstTry => self.flow.can_finish(self.consent),
            _ => true,
        }
    }

    pub fn demo_line(&self) -> Option<String> {
        match self.demo {
            Demo::Idle => None,
            Demo::Running => Some(self.demo_note.unwrap_or("Planning on your screen").to_string()),
            Demo::Done { planned } => Some(if self.demo_note == Some("instant") {
                "Ran instantly. Dry run, nothing moved.".into()
            } else {
                format!(
                    "Planned {planned} step{}. Nothing was clicked.",
                    if *planned == 1 { "" } else { "s" }
                )
            }),
            Demo::Failed(why) => Some(why.clone()),
        }
    }

    pub fn real_demo(&self) -> bool {
        self.has_key() && !self.chosen().scripted()
    }
}

/// One row of the permissions page.
pub struct Permission {
    pub glyph: Glyph,
    pub name: &'static str,
    pub why: &'static str,
    pub word: &'static str,
    /// The Windows Settings page that controls it (`ms-settings:`), if any.
    pub settings: Option<&'static str>,
}

pub const PERMISSIONS: [Permission; 3] = [
    Permission {
        glyph: Glyph::Hand,
        name: "Accessibility",
        why: "Press buttons and type for you. Stops the moment you touch the mouse.",
        word: "Act",
        settings: None,
    },
    Permission {
        glyph: Glyph::Screen,
        name: "Screen Recording",
        why: "See your screen, so it knows where to click.",
        word: "See",
        settings: Some("ms-settings:privacy-graphicscaptureprogrammatic"),
    },
    Permission {
        glyph: Glyph::Mic,
        name: "Microphone",
        why: "Hear you while you hold the talk keys.",
        word: "Hear",
        settings: Some("ms-settings:privacy-microphone"),
    },
];

fn copy(u: &Setup) -> (&'static str, &'static str) {
    match u.flow.step {
        Step::Welcome => ("Freefall", ""),
        Step::Model => (
            "Pick your model",
            "It plans every step. Each option says who gets your data.",
        ),
        Step::Share => ("What is sent, and to whom", "Nothing leaves your PC until you agree."),
        Step::Permissions => (
            "Let Freefall see, hear and act",
            "Each one opens the right page in Windows Settings.",
        ),
        Step::Voice => (
            "Talk to it",
            "Answers appear written on screen. Speaking them is up to you.",
        ),
        Step::Modes => (
            "How it works with you",
            "Background is the default. You can stop it any time.",
        ),
        Step::FirstTry => (
            "Try it safely",
            "A practice app, right here. Nothing on your PC is touched.",
        ),
    }
}

fn hero_height(step: Step) -> f32 {
    match step {
        Step::Welcome => 0.0,
        Step::Model => 124.0,
        _ => 168.0,
    }
}

const WELCOME_TITLE: Font = Font::ui(52.0, 700);
const WELCOME_SUB: Font = Font::ui(20.0, 500);
const TITLE: Font = Font::ui(30.0, 700);
const SUBTITLE: Font = Font::ui(15.0, 400);
const BODY_MEDIUM: Font = Font::ui(13.0, 500);
const BODY_SEMI: Font = Font::ui(13.0, 600);
const BODY_BOLD: Font = Font::ui(13.0, 700);
const CALLOUT: Font = Font::ui(12.0, 400);
const CALLOUT_SEMI: Font = Font::ui(12.0, 600);
const TITLE3: Font = Font::ui(15.0, 500);
const TITLE3_SEMI: Font = Font::ui(15.0, 600);
const MONO_SMALL: Font = Font {
    size: 12.0,
    weight: 400,
    mono: true,
};

struct Pen<'a> {
    s: Scene,
    o: Ob,
    ms: &'a dyn Measure,
    hover: Option<Hit>,
}

impl Pen<'_> {
    fn hovered(&self, h: Hit) -> bool {
        self.hover == Some(h)
    }

    fn text_h(&self, text: &str, font: Font, w: f32) -> f32 {
        self.ms.height(text, font, w).ceil()
    }

    fn width(&self, text: &str, font: Font) -> f32 {
        self.ms.width(text, font).ceil() + 1.0
    }

    fn para(&mut self, x: f32, y: f32, w: f32, text: &str, font: Font, color: Rgba) -> f32 {
        let h = self.text_h(text, font, w);
        self.s.wrapped(Rect::new(x, y, w, h), text, font, color);
        y + h
    }

    fn primary(&mut self, right: f32, cy: f32, title: &str, enabled: bool) -> Rect {
        let w = self.width(title, BODY_BOLD) + 40.0;
        let r = Rect::new(right - w, cy - 19.0, w, 38.0);
        let a = if enabled { 1.0 } else { 0.45 };
        let fill = if enabled && self.hovered(Hit::Primary) {
            self.o.action.opacity(0.9)
        } else {
            self.o.action.opacity(a)
        };
        self.s.fill(r, 10.0, fill);
        self.s.text(
            r,
            title,
            BODY_BOLD,
            self.o.action_text.opacity(a.max(0.8)),
            Align::Center,
        );
        if enabled {
            self.s.hit_area(r, Hit::Primary);
        }
        r
    }

    fn primary_centered(&mut self, cx: f32, cy: f32, title: &str, enabled: bool) -> Rect {
        let w = self.width(title, BODY_BOLD) + 40.0;
        self.primary(cx + w / 2.0, cy, title, enabled)
    }

    fn secondary(&mut self, x: f32, cy: f32, title: &str, glyph: Option<Glyph>, hit: Hit, enabled: bool) -> Rect {
        let gw = if glyph.is_some() { 16.0 } else { 0.0 };
        let w = self.width(title, BODY_SEMI) + 32.0 + gw;
        let r = Rect::new(x, cy - 18.0, w, 36.0);
        let a = if enabled { 1.0 } else { 0.45 };
        let fill = if enabled && self.hovered(hit) {
            self.o.line.opacity(0.5).over(self.o.card)
        } else {
            self.o.card
        };
        self.s.fill(r, 10.0, fill.opacity(a));
        self.s.stroke(r.inset(0.5, 0.5), 10.0, self.o.line.opacity(a), 1.0);
        if let Some(g) = glyph {
            self.s.glyph(g, r.x + 16.0 + 5.0, cy, 10.0, self.o.ink.opacity(a));
        }
        self.s.text(
            Rect::new(r.x + 16.0 + gw, r.y, w - 32.0 - gw + 2.0, r.h),
            title,
            BODY_SEMI,
            self.o.ink.opacity(a),
            Align::Leading,
        );
        if enabled {
            self.s.hit_area(r, hit);
        }
        r
    }

    fn text_button(&mut self, x: f32, cy: f32, title: &str, accent: bool, hit: Hit, enabled: bool) -> Rect {
        let w = self.width(title, BODY_MEDIUM) + 8.0;
        let r = Rect::new(x, cy - 13.0, w, 26.0);
        let base = if accent { self.o.accent_text } else { self.o.ink2 };
        let c = if !enabled {
            base.opacity(0.45)
        } else if self.hovered(hit) {
            if accent { base.opacity(0.75) } else { self.o.ink }
        } else {
            base
        };
        self.s.text(r.inset(4.0, 0.0), title, BODY_MEDIUM, c, Align::Leading);
        if enabled {
            self.s.hit_area(r, hit);
        }
        r
    }

    fn segments_xy(&mut self, x: f32, y: f32, options: &[(&str, bool, Hit)]) -> (f32, f32) {
        let mut cx = x;
        for (title, on, hit) in options {
            let font = if *on { CALLOUT_SEMI } else { CALLOUT };
            let gw = if *on { 15.0 } else { 0.0 };
            let w = self.width(title, font) + 24.0 + gw;
            let r = Rect::new(cx, y, w, 30.0);
            if *on {
                self.s.fill(r, 15.0, self.o.action);
                self.s
                    .glyph(Glyph::Check, r.x + 12.0 + 5.0, r.mid_y(), 9.0, self.o.action_text);
            } else {
                let fill = if self.hovered(*hit) {
                    self.o.card
                } else {
                    self.o.surface
                };
                self.s.fill(r, 15.0, fill);
                self.s.stroke(r.inset(0.5, 0.5), 14.5, self.o.line, 1.0);
            }
            self.s.text(
                Rect::new(r.x + 12.0 + gw, r.y, w - 24.0 - gw + 2.0, r.h),
                *title,
                font,
                if *on { self.o.action_text } else { self.o.ink },
                Align::Leading,
            );
            self.s.hit_area(r, *hit);
            cx += w + 4.0;
        }
        (cx, y + 30.0)
    }

    fn segments(&mut self, x: f32, y: f32, options: &[(&str, bool, Hit)]) -> f32 {
        self.segments_xy(x, y, options).1
    }

    fn status_tag(&mut self, x: f32, cy: f32, on: bool, text: &str) -> Rect {
        let w = self.width(text, CALLOUT_SEMI) + 20.0 + 18.0;
        let r = Rect::new(x, cy - 13.0, w, 26.0);
        let c = if on { self.o.ok } else { self.o.ink2 };
        self.s.fill(r, 13.0, self.o.surface);
        self.s
            .stroke(r.inset(0.5, 0.5), 12.5, if on { self.o.ok } else { self.o.line }, 1.0);
        self.check_circle(r.x + 10.0 + 6.5, cy, on, c);
        self.s.text(
            Rect::new(r.x + 10.0 + 18.0, r.y, w - 28.0, r.h),
            text,
            CALLOUT_SEMI,
            c,
            Align::Leading,
        );
        r
    }

    fn check_circle(&mut self, cx: f32, cy: f32, on: bool, c: Rgba) {
        if on {
            self.s.circle(cx, cy, 6.5, Some(c), None);
            self.s.glyph(Glyph::Check, cx, cy, 6.5, self.o.surface);
        } else {
            self.s.circle(cx, cy, 6.0, None, Some((c, 1.3)));
        }
    }

    fn keycap(&mut self, x: f32, cy: f32, text: &str, small: bool) -> f32 {
        let font = if small { CALLOUT_SEMI } else { TITLE3_SEMI };
        let (pad, min_w, h) = if small { (7.0, 32.0, 26.0) } else { (12.0, 44.0, 40.0) };
        let w = (self.width(text, font) + 2.0 * pad).max(min_w);
        let r = Rect::new(x, cy - h / 2.0, w, h);
        self.s.fill(r.offset(0.0, 2.0), 9.0, Rgba::BLACK.opacity(0.08));
        self.s.fill(r, 9.0, self.o.surface);
        self.s.stroke(r.inset(0.5, 0.5), 9.0, self.o.line, 1.0);
        self.s.text(r, text, font, self.o.ink, Align::Center);
        w
    }

    fn field(&mut self, r: Rect, id: FieldId, secret: bool, mono: bool, placeholder: &str, value: &str) {
        self.s.fill(r, 6.0, self.o.surface);
        self.s.stroke(r.inset(0.5, 0.5), 6.0, self.o.line, 1.0);
        self.s.hit_area(r, Hit::Input(id));
        self.s.inputs.push(Input {
            id,
            rect: r,
            secret,
            mono,
            placeholder: placeholder.to_string(),
            value: value.to_string(),
        });
    }

    fn popup_button(&mut self, r: Rect, text: &str, placeholder: bool, hit: Hit) {
        let fill = if self.hovered(hit) { self.o.card } else { self.o.surface };
        self.s.fill(r, 6.0, fill);
        self.s.stroke(r.inset(0.5, 0.5), 6.0, self.o.line, 1.0);
        self.s.text(
            Rect::new(r.x + 10.0, r.y, r.w - 30.0, r.h),
            text,
            BODY_MEDIUM,
            if placeholder { self.o.ink2 } else { self.o.ink },
            Align::Leading,
        );
        self.s
            .glyph(Glyph::Updown, r.right() - 12.0, r.mid_y(), 9.0, self.o.ink2);
        self.s.hit_area(r, hit);
    }

    #[allow(clippy::too_many_arguments)]
    fn switch(&mut self, x: f32, y: f32, w: f32, title: &str, detail: Option<&str>, on: bool, s: Setting) -> f32 {
        let tw = w - 38.0 - 12.0 - 30.0;
        let mut bottom = y + 17.0;
        self.s
            .text(Rect::new(x, y, tw, 17.0), title, BODY_SEMI, self.o.ink, Align::Leading);
        if let Some(d) = detail {
            bottom = self.para(x, y + 19.0, tw, d, CALLOUT, self.o.ink2);
        }
        let cy = (y + bottom) / 2.0;
        let track = Rect::new(x + w - 38.0, cy - 11.0, 38.0, 22.0);
        self.s.text(
            Rect::new(track.x - 34.0, track.y, 28.0, 22.0),
            if on { "On" } else { "Off" },
            CALLOUT_SEMI,
            self.o.ink2,
            Align::Trailing,
        );
        self.s.fill(track, 11.0, if on { self.o.action } else { self.o.line });
        let kx = if on { track.right() - 11.0 } else { track.x + 11.0 };
        self.s.push(Op::Shadow {
            rect: Rect::new(kx - 9.0, cy - 9.0, 18.0, 18.0),
            radius: 9.0,
            color: Rgba::BLACK.opacity(0.2),
            blur: 1.0,
            dy: 0.5,
        });
        self.s.circle(kx, cy, 9.0, Some(Rgba::WHITE), None);
        self.s
            .hit_area(Rect::new(x, y - 4.0, w, bottom - y + 8.0), Hit::Toggle(s));
        bottom
    }

    /// Measure how tall a choice card needs to be at width `w`.
    fn choice_card_height(&self, w: f32, line: &str, footnote: Option<&str>) -> f32 {
        let iw = w - 24.0;
        let lh = self.text_h(line, CALLOUT, iw);
        let fh = footnote.map_or(0.0, |f| 5.0 + self.text_h(f, CALLOUT_SEMI, iw));
        (12.0 + 30.0 + 6.0 + lh + fh + 12.0).max(96.0)
    }

    /// Selectable card matching `OBChoiceCard`: 30×30 icon badge, title,
    /// optional "Selected" badge, body line, bold footnote, thick border when selected.
    #[allow(clippy::too_many_arguments)]
    fn choice_card(
        &mut self,
        r: Rect,
        glyph: Glyph,
        title: &str,
        line: &str,
        footnote: Option<&str>,
        selected: bool,
        enabled: bool,
        hit: Hit,
    ) {
        let a = if enabled { 1.0 } else { 0.55 };
        let fill = if selected {
            self.o.card_on
        } else if enabled && self.hovered(hit) {
            self.o.line.opacity(0.25).over(self.o.card)
        } else {
            self.o.card
        };
        self.s.fill(r, 14.0, fill.opacity(a));
        if selected {
            self.s.stroke(r.inset(1.25, 1.25), 12.75, self.o.action, 2.5);
        } else {
            self.s.stroke(r.inset(0.5, 0.5), 13.5, self.o.line.opacity(a), 1.0);
        }
        let icon = Rect::new(r.x + 12.0, r.y + 12.0, 30.0, 30.0);
        self.s.fill(
            icon,
            8.0,
            if selected {
                self.o.action
            } else {
                self.o.surface.opacity(a)
            },
        );
        self.s.glyph(
            glyph,
            icon.mid_x(),
            icon.mid_y(),
            14.0,
            if selected {
                self.o.action_text
            } else {
                self.o.ink.opacity(a)
            },
        );
        let sel_w = if selected {
            self.width("Selected", CALLOUT_SEMI) + 18.0
        } else {
            0.0
        };
        let tx = icon.right() + 10.0;
        let tw = (r.right() - 12.0 - sel_w - tx).max(40.0);
        self.s.text(
            Rect::new(tx, r.y + 12.0, tw, 30.0),
            title,
            TITLE3_SEMI,
            self.o.ink.opacity(a),
            Align::Leading,
        );
        if selected {
            let sx = r.right() - 12.0 - sel_w;
            let sy = icon.mid_y();
            self.s.circle(sx + 6.5, sy, 6.5, Some(self.o.accent_text), None);
            self.s.glyph(Glyph::Check, sx + 6.5, sy, 6.5, self.o.surface);
            self.s.text(
                Rect::new(sx + 17.0, r.y + 12.0, sel_w - 17.0, 30.0),
                "Selected",
                CALLOUT_SEMI,
                self.o.accent_text,
                Align::Leading,
            );
        }
        let mut cy = self.para(
            r.x + 12.0,
            icon.bottom() + 6.0,
            r.w - 24.0,
            line,
            CALLOUT,
            self.o.ink2.opacity(a),
        );
        if let Some(f) = footnote {
            cy += 5.0;
            self.para(r.x + 12.0, cy, r.w - 24.0, f, CALLOUT_SEMI, self.o.ink.opacity(a));
        }
        if enabled {
            self.s.hit_area(r, hit);
        }
    }
}

/// Lay out the page `u.flow.step`. Returns the scene and max scroll distance.
pub fn layout(u: &Setup, o: Ob, ms: &dyn Measure) -> (Scene, f32) {
    let height = u.height.max(460.0);
    let mut pen = Pen {
        s: Scene {
            width: WIDTH,
            height,
            ..Scene::default()
        },
        o,
        ms,
        hover: u.hover,
    };
    if u.flow.step == Step::Welcome {
        welcome_page(&mut pen, u, height);
        return (pen.s, 0.0);
    }
    pen.s.fill(Rect::new(0.0, 0.0, WIDTH, height), 0.0, o.surface);
    let hero_h = hero_height(u.flow.step);
    let band = Rect::new(0.0, 0.0, WIDTH, hero_h);
    pen.s.push(Op::RoundRect {
        rect: band,
        radius: 0.0,
        fill: Some(Paint::Stops(o.sky)),
        stroke: None,
    });
    pen.s.push(Op::Clip(Some(band)));
    match u.flow.step {
        Step::Model => model_art(&mut pen, band, u.provider, u.custom_model_alias),
        Step::Share => {
            let private = (u.capture_mode == CaptureMode::App).then(|| {
                if u.private_app.trim().is_empty() {
                    "One app"
                } else {
                    u.private_app.trim()
                }
            });
            share_art(&mut pen, band, u.recipients, private);
        }
        Step::Permissions => permissions_art(&mut pen, band, u.grants),
        Step::Voice => voice_art(&mut pen, band),
        Step::Modes => modes_art(&mut pen, band),
        Step::FirstTry => practice_stage(&mut pen, band, u.guide),
        Step::Welcome => {}
    }
    pen.s.push(Op::Clip(None));

    // 6-segment progress indicator right below the hero band.
    let prog_bottom = progress_bar(&mut pen, u.flow.step, hero_h + 16.0);

    let footer_h = 66.0;
    let view = Rect::new(0.0, prog_bottom + 4.0, WIDTH, height - footer_h - (prog_bottom + 4.0));
    let first_hit = pen.s.hits.len();
    let first_input = pen.s.inputs.len();
    pen.s.push(Op::Clip(Some(view)));
    let x = 40.0;
    let w = WIDTH - 80.0;
    let mut y = view.y + 8.0 - u.scroll;
    let (title, subtitle) = copy(u);
    y = pen.para(x, y, w, title, TITLE, o.ink) + 6.0;
    y = pen.para(x, y, w, subtitle, SUBTITLE, o.ink2) + 16.0;
    y = match u.flow.step {
        Step::Model => model_page(&mut pen, u, x, y, w),
        Step::Share => share_page(&mut pen, u, x, y, w),
        Step::Permissions => permissions_page(&mut pen, u, x, y, w),
        Step::Voice => voice_page(&mut pen, u, x, y, w),
        Step::Modes => modes_page(&mut pen, u, x, y, w),
        Step::FirstTry => first_try_page(&mut pen, u, x, y, w),
        Step::Welcome => y,
    } + 12.0;
    pen.s.push(Op::Clip(None));
    let content = y + u.scroll - view.y;
    let max_scroll = (content - view.h).max(0.0);
    // Nothing outside the visible scrollable middle can be clicked or typed into.
    let mut i = first_hit;
    while i < pen.s.hits.len() {
        let r = pen.s.hits[i].0;
        if r.bottom() <= view.y || r.y >= view.bottom() {
            pen.s.hits.remove(i);
        } else {
            i += 1;
        }
    }
    let mut i = first_input;
    while i < pen.s.inputs.len() {
        let r = pen.s.inputs[i].rect;
        if r.y < view.y || r.bottom() > view.bottom() {
            pen.s.inputs.remove(i);
        } else {
            i += 1;
        }
    }
    footer(&mut pen, u, height - footer_h);
    (pen.s, max_scroll)
}

// ---- 0. Welcome (Screenshot 1) ----

fn welcome_page(pen: &mut Pen, u: &Setup, height: f32) {
    let o = pen.o;
    pen.s.push(Op::RoundRect {
        rect: Rect::new(0.0, 0.0, WIDTH, height),
        radius: 0.0,
        fill: Some(Paint::Stops(o.sky)),
        stroke: None,
    });
    let cx = WIDTH / 2.0;
    let cy = (height * 0.30).max(165.0);
    for (i, d) in [150.0f32, 220.0, 290.0].iter().enumerate() {
        let alpha = 0.35 - i as f32 * 0.10;
        pen.s
            .circle(cx, cy, d / 2.0, None, Some((Rgba::WHITE.opacity(alpha), 1.5)));
    }
    let float_y = 6.0 * (u.clock * 2.6).sin() as f32;
    let drop_size = 28.0 * 3.4;
    // Soft glow under the large welcome Drop.
    pen.s.push(Op::Shadow {
        rect: Rect::new(cx - 28.0, cy + float_y - 28.0, 56.0, 56.0),
        radius: 28.0,
        color: hex(0xFF6233, 0.35),
        blur: 18.0,
        dy: 8.0,
    });
    pen.s.push(Op::Drop {
        x: cx - drop_size * (16.0 / 28.0),
        y: cy + float_y - drop_size * (16.0 / 28.0),
        size: drop_size,
        state: BuddyState::Idle,
        shimmer: None,
    });

    let title_y = cy + 104.0;
    pen.s.text(
        Rect::new(48.0, title_y, WIDTH - 96.0, 62.0),
        "Freefall",
        WELCOME_TITLE,
        o.hero_ink,
        Align::Center,
    );
    let sub1_y = title_y + 72.0;
    pen.s.text(
        Rect::new(48.0, sub1_y, WIDTH - 96.0, 28.0),
        "Say what you want done.",
        WELCOME_SUB,
        o.hero_ink,
        Align::Center,
    );
    pen.s.text(
        Rect::new(48.0, sub1_y + 28.0, WIDTH - 96.0, 28.0),
        "Freefall sees your screen and does it.",
        WELCOME_SUB,
        o.hero_ink,
        Align::Center,
    );
    pen.primary_centered(cx, sub1_y + 28.0 + 28.0 + 36.0, u.primary_title(), true);
    pen.s.text(
        Rect::new(48.0, height - 46.0, WIDTH - 96.0, 20.0),
        "Six short steps. Change anything later in Settings.",
        Font::ui(12.5, 500),
        o.hero_ink,
        Align::Center,
    );
}

// ---- Progress bar (6 segments + "N of 6  ·  Name") ----

fn progress_bar(pen: &mut Pen, step: Step, y: f32) -> f32 {
    let o = pen.o;
    let mut x = 40.0;
    let current = step.number().unwrap_or(1);
    for n in 1..=Step::NUMBERED_COUNT {
        let w = if n == current { 28.0 } else { 14.0 };
        let fill = if n <= current { o.action } else { o.line };
        pen.s.fill(Rect::new(x, y + 6.0, w, 5.0), 2.5, fill);
        x += w + 5.0;
    }
    let label = format!("{current} of {}  \u{b7}  {}", Step::NUMBERED_COUNT, step.name());
    pen.s.text(
        Rect::new(x + 7.0, y, WIDTH - x - 47.0, 17.0),
        label,
        CALLOUT_SEMI,
        o.ink2,
        Align::Leading,
    );
    y + 17.0
}

fn footer(pen: &mut Pen, u: &Setup, top: f32) {
    let o = pen.o;
    pen.s.hline(top, 0.0, WIDTH, o.line);
    let cy = top + 33.0;
    if u.flow.can_go_back() {
        let r = pen.text_button(40.0, cy, "   Back", false, Hit::Back, true);
        let c = if pen.hovered(Hit::Back) { o.ink } else { o.ink2 };
        pen.s.glyph(Glyph::ChevronLeft, r.x + 8.0, cy, 9.0, c);
    }
    let mut right = WIDTH - 40.0;
    let p = pen.primary(right, cy, u.primary_title(), u.primary_enabled());
    right = p.x - 14.0;
    if u.flow.can_skip() {
        let w = pen.width("Skip", BODY_MEDIUM) + 8.0;
        let r = pen.text_button(right - w, cy, "Skip", false, Hit::Skip, true);
        right = r.x - 14.0;
    }
    let note = match u.flow.step {
        Step::Permissions => Some(format!("{} of 3 allowed", u.grants.iter().filter(|g| **g).count())),
        Step::FirstTry if !u.flow.can_finish(u.consent) => Some("Agree to what is sent first".to_string()),
        _ => None,
    };
    if let Some(t) = note {
        let w = pen.width(&t, Font::ui(12.0, 500));
        pen.s.text(
            Rect::new(right - w, cy - 10.0, w, 20.0),
            t,
            Font::ui(12.0, 500),
            o.ink2,
            Align::Trailing,
        );
    }
}

// ---- 1. Model (Screenshot 2) ----

fn model_page(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let kind = model_kind(u.provider);
    let other_name = if kind == ModelKind::Other {
        u.provider
    } else {
        "OpenRouter"
    };
    let chatgpt_line = if u.chatgpt_sign_in.usable() || kind == ModelKind::ChatGpt {
        "Your ChatGPT subscription, through the Codex CLI. No API key."
    } else {
        u.chatgpt_sign_in.summary()
    };
    let chatgpt_foot = u.data_line(brain::CHATGPT_PROVIDER);
    let openai_foot = u.data_line("OpenAI");
    let other_foot = u.data_line(other_name);
    let local_foot = u.data_line("Local");

    let gap = 12.0;
    let cw = (w - gap) / 2.0;

    let r1_h = pen
        .choice_card_height(cw, chatgpt_line, Some(&chatgpt_foot))
        .max(pen.choice_card_height(
            cw,
            "Your own API key, kept in Windows Credential Manager.",
            Some(&openai_foot),
        ));
    pen.choice_card(
        Rect::new(x, y, cw, r1_h),
        Glyph::Chat,
        "ChatGPT plan",
        chatgpt_line,
        Some(&chatgpt_foot),
        kind == ModelKind::ChatGpt,
        kind == ModelKind::ChatGpt || u.chatgpt_sign_in.usable(),
        Hit::ModelCard(0),
    );
    pen.choice_card(
        Rect::new(x + cw + gap, y, cw, r1_h),
        Glyph::Key,
        "OpenAI key",
        "Your own API key, kept in Windows Credential Manager.",
        Some(&openai_foot),
        kind == ModelKind::OpenAi,
        true,
        Hit::ModelCard(1),
    );

    let y2 = y + r1_h + gap;
    let other_desc = "OpenRouter, Anthropic, Gemini, DeepSeek or a custom private model.";
    let r2_h = pen
        .choice_card_height(cw, other_desc, Some(&other_foot))
        .max(pen.choice_card_height(cw, "Ollama on this PC. No key, no cloud.", Some(&local_foot)));
    pen.choice_card(
        Rect::new(x, y2, cw, r2_h),
        Glyph::Grid,
        "Other providers",
        other_desc,
        Some(&other_foot),
        kind == ModelKind::Other,
        true,
        Hit::ModelCard(2),
    );
    pen.choice_card(
        Rect::new(x + cw + gap, y2, cw, r2_h),
        Glyph::Screen,
        "Fully local",
        "Ollama on this PC. No key, no cloud.",
        Some(&local_foot),
        kind == ModelKind::Local,
        true,
        Hit::ModelCard(3),
    );

    let mut cy = y2 + r2_h + 14.0;
    match kind {
        ModelKind::ChatGpt => {
            let tag = pen.status_tag(
                x,
                cy + 13.0,
                u.chatgpt_sign_in.usable(),
                if u.chatgpt_sign_in.usable() {
                    "Signed in"
                } else {
                    "Not signed in"
                },
            );
            let cw_btn = pen.width("Check again", BODY_MEDIUM) + 12.0;
            let tw = (w - tag.w - 10.0 - cw_btn - 8.0).max(80.0);
            let bottom = pen.para(
                tag.right() + 10.0,
                cy + 4.0,
                tw,
                u.chatgpt_sign_in.summary(),
                CALLOUT,
                o.ink2,
            );
            pen.text_button(x + w - cw_btn, cy + 13.0, "Check again", true, Hit::CheckChatGpt, true);
            cy = bottom.max(cy + 28.0) + 10.0;
        }
        ModelKind::OpenAi => {
            cy = key_row(pen, u, x, cy, w) + 10.0;
        }
        ModelKind::Other => {
            let opts: Vec<(&str, bool, Hit)> = OTHER_PROVIDERS
                .iter()
                .enumerate()
                .map(|(i, p)| (*p, p.eq_ignore_ascii_case(u.provider), Hit::Provider(i)))
                .collect();
            cy = pen.segments(x, cy, &opts) + 10.0;
            if brain::is_custom_provider(u.provider) {
                cy = custom_model_block(pen, u, x, cy, w) + 10.0;
            } else {
                cy = key_row(pen, u, x, cy, w) + 10.0;
            }
        }
        ModelKind::Local => {
            cy = pen.para(
                x,
                cy,
                w,
                "Install Ollama and pull the model once. Freefall never downloads it for you.",
                CALLOUT,
                o.ink2,
            ) + 10.0;
        }
        ModelKind::Demo => {
            let tag = pen.status_tag(x, cy + 13.0, true, "Demo model");
            let bottom = pen.para(
                tag.right() + 10.0,
                cy + 4.0,
                w - tag.w - 10.0,
                choice::DEMO_LINE,
                CALLOUT,
                o.ink2,
            );
            cy = bottom.max(cy + 28.0) + 10.0;
        }
    }

    // Bottom row: Model field on the left (for non-Demo, non-ChatGPT, non-Custom), Demo link on the right.
    let show_model = matches!(kind, ModelKind::OpenAi | ModelKind::Local)
        || (kind == ModelKind::Other && !brain::is_custom_provider(u.provider));
    if show_model {
        pen.s.text(
            Rect::new(x, cy, 60.0, 28.0),
            "Model",
            CALLOUT_SEMI,
            o.ink2,
            Align::Leading,
        );
        let lw = pen.width("Model", CALLOUT_SEMI) + 10.0;
        pen.field(
            Rect::new(x + lw, cy, 220.0, 28.0),
            FieldId::Model,
            false,
            true,
            "Model",
            u.model,
        );
    }
    if kind != ModelKind::Demo {
        let label = "Just looking? Use the Demo model";
        let dw = pen.width(label, BODY_MEDIUM) + 8.0;
        pen.text_button(x + w - dw, cy + 14.0, label, true, Hit::UseDemo, true);
    }
    cy + 30.0
}

fn custom_model_block(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let mut y = y;
    pen.s.text(
        Rect::new(x, y, w, 16.0),
        "API URL",
        CALLOUT_SEMI,
        o.ink2,
        Align::Leading,
    );
    y += 18.0;
    pen.field(
        Rect::new(x, y, w, 28.0),
        FieldId::CustomModelUrl,
        false,
        true,
        "https://api.example.com/v1",
        u.custom_model_url,
    );
    y += 34.0;
    if let Some(err) = u.custom_url_error {
        pen.s.glyph(Glyph::Warning, x + 6.5, y + 8.0, 12.0, o.accent_text);
        y = pen.para(x + 20.0, y, w - 20.0, err, CALLOUT, o.accent_text) + 8.0;
    }
    y = pen.switch(
        x,
        y,
        w,
        "Allow HTTP (unencrypted)",
        Some("For private or LAN servers without HTTPS."),
        u.custom_allow_http,
        Setting::CustomAllowHttp,
    ) + 12.0;
    let col_gap = 12.0;
    let col_w = (w - col_gap) / 2.0;
    pen.s.text(
        Rect::new(x, y, col_w, 16.0),
        "Model alias",
        CALLOUT_SEMI,
        o.ink2,
        Align::Leading,
    );
    pen.s.text(
        Rect::new(x + col_w + col_gap, y, col_w, 16.0),
        "Model name",
        CALLOUT_SEMI,
        o.ink2,
        Align::Leading,
    );
    y += 18.0;
    pen.field(
        Rect::new(x, y, col_w, 28.0),
        FieldId::CustomModelAlias,
        false,
        false,
        "Display name (optional)",
        u.custom_model_alias,
    );
    pen.field(
        Rect::new(x + col_w + col_gap, y, col_w, 28.0),
        FieldId::Model,
        false,
        true,
        "Model ID (required)",
        u.model,
    );
    y += 38.0;
    pen.s.text(
        Rect::new(x, y, w, 16.0),
        "Password / API key",
        CALLOUT_SEMI,
        o.ink2,
        Align::Leading,
    );
    y += 18.0;
    key_row(pen, u, x, y, w)
}

fn key_row(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let chosen = u.chosen();
    let Some(account) = chosen.key_account else {
        return y;
    };
    let is_custom = chosen.vendor == "openai-compatible";
    let mut y = y;
    let has_key = (u.key_saved)(account);
    if has_key && !u.draft.replacing {
        let text = if u.check == Phase::Done(Verdict::NotVerified) {
            "Key saved, not verified"
        } else {
            "Key saved in Credential Manager"
        };
        let tag = pen.status_tag(x, y + 15.0, true, text);
        let rep = pen.text_button(tag.right() + 6.0, y + 15.0, "Replace", true, Hit::ReplaceKey, true);
        if is_custom {
            pen.text_button(rep.right() + 8.0, y + 15.0, "Remove", false, Hit::RemoveCustomKey, true);
        }
    } else {
        let checking = u.check == Phase::Checking;
        let title = if checking { "Checking" } else { "Save key" };
        let bw = pen.width(title, BODY_SEMI) + 32.0;
        let field = Rect::new(x, y + 1.0, w - bw - 10.0, 28.0);
        let placeholder = if is_custom {
            "Paste API key or password (optional)".to_string()
        } else {
            format!("Paste your {} key", chosen.name)
        };
        pen.field(field, FieldId::Key, true, false, &placeholder, &u.draft.value);
        pen.secondary(
            field.right() + 10.0,
            y + 15.0,
            title,
            None,
            Hit::CheckKey,
            u.draft.can_save() && !checking,
        );
    }
    y += 32.0;
    if let Phase::Done(v) = u.check {
        y += 6.0;
        let can_skip_check = matches!(v, Verdict::Unreachable | Verdict::Refused) && u.draft.can_save();
        let lw = if can_skip_check {
            pen.width("Save without checking", BODY_MEDIUM) + 18.0
        } else {
            0.0
        };
        if v.saves() {
            pen.check_circle(x + 6.5, y + 8.0, true, o.ok);
        } else {
            pen.s.glyph(Glyph::Warning, x + 6.5, y + 8.0, 12.0, o.ink);
        }
        let bottom = pen.para(
            x + 20.0,
            y,
            w - 20.0 - lw,
            v.message(),
            CALLOUT,
            if v.saves() { o.ok } else { o.ink },
        );
        if can_skip_check {
            pen.text_button(
                x + w - lw + 6.0,
                y + 8.0,
                "Save without checking",
                true,
                Hit::SaveUnchecked,
                true,
            );
        }
        y = bottom;
    }
    if u.draft.save_failed {
        y += 6.0;
        pen.s.glyph(Glyph::Warning, x + 6.5, y + 8.0, 12.0, o.ink);
        y = pen.para(
            x + 20.0,
            y,
            w - 20.0,
            "Could not save to Credential Manager. Try again.",
            CALLOUT,
            o.ink,
        );
    }
    y += 6.0;
    let hint = if is_custom {
        "Optional for keyless servers. Kept as OPENAI_COMPATIBLE_API_KEY in Windows Credential Manager.".to_string()
    } else {
        format!(
            "Get one at {}. Kept as {account} in Windows Credential Manager.",
            chosen.key_hint
        )
    };
    pen.para(x, y, w, &hint, CALLOUT, o.ink2)
}

fn model_art(pen: &mut Pen, band: Rect, selected: &str, custom_alias: &str) {
    let cx = band.mid_x();
    let cy = band.mid_y();
    let is = |name: &str| selected.eq_ignore_ascii_case(name);
    sky_chip_centered(
        pen,
        cx - 205.0,
        cy - 24.0,
        "ChatGPT plan",
        Some(Glyph::Chat),
        is(brain::CHATGPT_PROVIDER),
    );
    sky_chip_centered(
        pen,
        cx - 255.0,
        cy + 28.0,
        "Ollama, on this PC",
        Some(Glyph::Screen),
        is("Local"),
    );
    sky_chip_centered(pen, cx - 95.0, cy + 22.0, "OpenAI", Some(Glyph::Key), is("OpenAI"));
    sky_chip_centered(pen, cx + 118.0, cy - 26.0, "OpenRouter", None, is("OpenRouter"));
    sky_chip_centered(pen, cx + 235.0, cy + 10.0, "Anthropic", None, is("Anthropic"));
    let custom_on = is(brain::CUSTOM_PROVIDER);
    let last_label = if custom_on {
        brain::provider_display_name(selected, custom_alias)
    } else {
        "Gemini"
    };
    sky_chip_centered(pen, cx + 112.0, cy + 30.0, last_label, None, is("Gemini") || custom_on);
    let size = 56.0;
    pen.s.push(Op::Drop {
        x: cx - size * (16.0 / 28.0),
        y: cy - size * (16.0 / 28.0),
        size,
        state: BuddyState::Thinking,
        shimmer: None,
    });
}

// ---- 2. What is sent (Screenshot 3) ----

fn share_page(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let th = pen.text_h(u.disclosure, TITLE3, w - 32.0);
    let card = Rect::new(x, y, w, th + 32.0);
    pen.s.fill(card, 14.0, o.card);
    pen.s
        .fill(Rect::new(card.x, card.y + 14.0, 4.0, card.h - 28.0), 2.0, o.action);
    pen.s
        .wrapped(Rect::new(x + 16.0, y + 16.0, w - 32.0, th), u.disclosure, TITLE3, o.ink);
    let mut y = card.bottom() + 14.0;
    if let Some(new) = u.disclosure_new {
        pen.s.circle(x + 7.0, y + 9.0, 7.0, Some(o.ink), None);
        pen.s.glyph(Glyph::Exclaim, x + 7.0, y + 9.0, 8.0, o.surface);
        y = pen.para(x + 22.0, y, w - 22.0, new, BODY_SEMI, o.ink) + 14.0;
    }
    let sw = pen.width("Share", CALLOUT_SEMI);
    pen.s.text(
        Rect::new(x, y, sw + 4.0, 30.0),
        "Share",
        CALLOUT_SEMI,
        o.ink2,
        Align::Leading,
    );
    pen.segments(
        x + sw + 12.0,
        y,
        &[
            (
                "Whole screen",
                u.capture_mode == CaptureMode::Screen,
                Hit::CaptureScope(false),
            ),
            (
                "Private mode: one app",
                u.capture_mode == CaptureMode::App,
                Hit::CaptureScope(true),
            ),
        ],
    );
    y += 30.0 + 12.0;
    if u.capture_mode == CaptureMode::App {
        y = private_app_row(pen, u.private_app, x, y) + 10.0;
        let line = if u.private_app.trim().is_empty() {
            "Private mode: pick an app to share.".to_string()
        } else {
            format!("{}.", u.sending_text.trim_end_matches('.'))
        };
        pen.para(x, y, w, &line, CALLOUT, o.ink2)
    } else {
        pen.para(
            x,
            y,
            w,
            &format!(
                "{} Turn it on here or later in Settings > Privacy.",
                disclosure::PRIVATE_MODE_HINT
            ),
            CALLOUT,
            o.ink2,
        )
    }
}

fn private_app_row(pen: &mut Pen, private_app: &str, x: f32, y: f32) -> f32 {
    let lw = pen.width("App to share", CALLOUT_SEMI);
    pen.s.text(
        Rect::new(x, y, lw + 4.0, 28.0),
        "App to share",
        CALLOUT_SEMI,
        pen.o.ink2,
        Align::Leading,
    );
    let empty = private_app.trim().is_empty();
    let label = if empty { "Pick an app" } else { private_app };
    pen.popup_button(
        Rect::new(x + lw + 12.0, y, 220.0, 28.0),
        label,
        empty,
        Hit::PickPrivateApp,
    );
    y + 28.0
}

fn share_art(pen: &mut Pen, band: Rect, recipients: &[String], private_app: Option<&str>) {
    let chips: Vec<String> = if recipients.is_empty() {
        vec!["This PC only".into()]
    } else {
        recipients.iter().take(3).cloned().collect()
    };
    let font = Font::ui(13.0, 600);
    let chip_w = chips
        .iter()
        .map(|c| pen.width(c, font) + 26.0 + 18.0 + if recipients.is_empty() { 18.0 } else { 0.0 })
        .fold(0.0, f32::max);
    let arrow_w = 5.0 * 5.0 + 5.0 * 6.0 + 10.0;
    let total = 190.0 + 22.0 + arrow_w + 22.0 + chip_w;
    let x0 = (WIDTH - total) / 2.0;
    let cy = band.mid_y();
    let win = Rect::new(x0, cy - 56.0 - 8.0, 190.0, 112.0);
    if private_app.is_some() {
        // Every other window is blacked out before anything is sent (Screenshot 3).
        pen.s.fill(
            Rect::new(win.mid_x() - 46.0 - 75.0, win.mid_y() - 18.0 - 48.0, 150.0, 96.0),
            10.0,
            Rgba::BLACK.opacity(0.82),
        );
        pen.s.fill(
            Rect::new(win.mid_x() + 62.0 - 60.0, win.mid_y() + 26.0 - 40.0, 120.0, 80.0),
            10.0,
            Rgba::BLACK.opacity(0.82),
        );
    }
    let content = mini_window(pen, win);
    let tile = Rect::new(content.x + 10.0, content.y + 4.0, 56.0, 72.0);
    pen.s.fill(tile, 5.0, Rgba::BLACK.opacity(0.06));
    for (i, lw) in [96.0, 80.0, 104.0, 60.0].iter().enumerate() {
        pen.s.fill(
            Rect::new(tile.right() + 8.0, content.y + 8.0 + i as f32 * 12.0, *lw, 5.0),
            2.5,
            Rgba::BLACK.opacity(0.10),
        );
    }
    let label = private_app.map_or_else(|| "Your screen".to_string(), |a| format!("Only {a}"));
    let lf = Font::ui(12.0, 700);
    let lw = pen.width(&label, lf) + 18.0;
    let pill = Rect::new(win.mid_x() - lw / 2.0, win.bottom() - 4.0, lw, 22.0);
    pen.s.fill(pill, 11.0, Rgba::WHITE);
    pen.s.stroke(pill.inset(0.5, 0.5), 10.5, hex(0xD5D8DE, 1.0), 1.0);
    pen.s.text(pill, label, lf, hex(0x15171C, 1.0), Align::Center);

    let mut ax = win.right() + 22.0;
    for _ in 0..5 {
        pen.s.circle(ax + 2.5, cy, 2.5, Some(Rgba::WHITE.opacity(0.9)), None);
        ax += 11.0;
    }
    pen.s.glyph(Glyph::Play, ax + 4.0, cy, 11.0, Rgba::WHITE);
    let cx = win.right() + 22.0 + arrow_w + 22.0;
    let n = chips.len() as f32;
    let top = cy - (n * 32.0 + (n - 1.0) * 8.0) / 2.0 + 16.0;
    let icon = if recipients.is_empty() {
        Some(Glyph::Screen)
    } else {
        Some(Glyph::Building)
    };
    for (i, c) in chips.iter().enumerate() {
        sky_chip(pen, cx, top + i as f32 * 40.0, c, icon, recipients.is_empty());
    }
}

// ---- 3. Permissions (Screenshot 4) ----

fn permissions_page(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let mut y = y;
    for (i, p) in PERMISSIONS.iter().enumerate() {
        let granted = u.grants[i];
        let button = "Open Settings";
        let show_btn = !granted && p.settings.is_some();
        let bw = if show_btn {
            pen.width(button, BODY_SEMI) + 32.0
        } else {
            0.0
        };
        let tag_text = if granted { "Allowed" } else { "Not yet" };
        let tw = pen.width(tag_text, CALLOUT_SEMI) + 38.0;
        let text_w = (w - 28.0 - 54.0 - tw - bw - if show_btn { 22.0 } else { 12.0 }).max(140.0);
        let wh = pen.text_h(p.why, CALLOUT, text_w);
        let h = (14.0 + 20.0 + 3.0 + wh + 14.0).max(74.0);
        let r = Rect::new(x, y, w, h);
        pen.s.fill(r, 14.0, o.card);
        pen.s.stroke(
            r.inset(0.5, 0.5),
            13.5,
            if granted { o.ok } else { o.line },
            if granted { 1.5 } else { 1.0 },
        );
        let icon = Rect::new(x + 14.0, r.mid_y() - 20.0, 40.0, 40.0);
        pen.s.fill(icon, 10.0, o.surface);
        pen.s.glyph(p.glyph, icon.mid_x(), icon.mid_y(), 17.0, o.ink);
        let tx = icon.right() + 14.0;
        pen.s.text(
            Rect::new(tx, y + 14.0, text_w, 20.0),
            p.name,
            TITLE3_SEMI,
            o.ink,
            Align::Leading,
        );
        pen.s
            .wrapped(Rect::new(tx, y + 37.0, text_w, wh), p.why, CALLOUT, o.ink2);
        let bx = r.right() - 14.0 - bw;
        if show_btn {
            pen.secondary(bx, r.mid_y(), button, None, Hit::OpenPermission(i), true);
        }
        let tag_x = if show_btn {
            bx - 10.0 - tw
        } else {
            r.right() - 14.0 - tw
        };
        pen.status_tag(tag_x, r.mid_y(), granted, tag_text);
        y = r.bottom() + 10.0;
    }
    pen.para(
        x,
        y + 4.0,
        w,
        "Not now? Continue, and turn them on later in Settings > Privacy.",
        CALLOUT,
        o.ink2,
    )
}

fn permissions_art(pen: &mut Pen, band: Rect, granted: [bool; 3]) {
    let paper = Rgba::WHITE;
    let ink = hex(0x15171C, 1.0);
    let ink2 = hex(0x50555F, 1.0);
    let green = hex(0x137A50, 1.0);
    let tile = 78.0;
    let gap = 26.0;
    let total = tile * 3.0 + gap * 2.0;
    let mut x = band.mid_x() - total / 2.0;
    let top = band.y + 30.0;
    for (i, p) in PERMISSIONS.iter().enumerate() {
        let r = Rect::new(x, top, tile, tile);
        pen.s.push(Op::Shadow {
            rect: r.offset(0.0, 5.0),
            radius: 20.0,
            color: Rgba::BLACK.opacity(0.14),
            blur: 10.0,
            dy: 0.0,
        });
        pen.s.fill(r, 20.0, paper);
        pen.s.glyph(p.glyph, r.mid_x(), r.mid_y(), 30.0, ink);
        let (bx, by) = (r.right() - 1.0, r.y + 1.0);
        pen.s.circle(bx, by, 11.0, Some(paper), None);
        if granted[i] {
            pen.s.circle(bx, by, 9.5, Some(green), None);
            pen.s.glyph(Glyph::Check, bx, by, 9.0, Rgba::WHITE);
        } else {
            pen.s.glyph(Glyph::DashedCircle, bx, by, 18.0, ink2);
        }
        let font = Font::ui(13.0, 700);
        let ww = pen.width(p.word, font) + 18.0;
        let c = Rect::new(r.mid_x() - ww / 2.0, r.bottom() + 8.0, ww, 22.0);
        pen.s.fill(c, 11.0, paper.opacity(0.9));
        pen.s.text(c, p.word, font, ink, Align::Center);
        x += tile + gap;
    }
}

// ---- 4. Voice (Screenshots 5 & 6) ----

fn voice_page(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let mut y = y;
    // Hold [Ctrl] + [Space] to talk, in any app.
    let row_h = 40.0;
    let cy = y + row_h / 2.0;
    let mut kx = x;
    let hold_w = pen.width("Hold", TITLE3_SEMI);
    pen.s.text(
        Rect::new(kx, y, hold_w + 2.0, row_h),
        "Hold",
        TITLE3_SEMI,
        o.ink,
        Align::Leading,
    );
    kx += hold_w + 10.0;
    let parts: Vec<&str> = u.talk_hotkey.split('+').collect();
    for (i, part) in parts.iter().enumerate() {
        if i > 0 {
            let pw = pen.width("+", TITLE3);
            pen.s
                .text(Rect::new(kx, y, pw + 2.0, row_h), "+", TITLE3, o.ink2, Align::Center);
            kx += pw + 8.0;
        }
        kx += pen.keycap(kx, cy, part.trim(), false) + 8.0;
    }
    pen.s.text(
        Rect::new(kx + 2.0, y, (x + w - kx - 2.0).max(60.0), row_h),
        "to talk, in any app.",
        TITLE3_SEMI,
        o.ink,
        Align::Leading,
    );
    y += row_h + 18.0;

    // Speech to text: [On this PC] [Cloud]
    let lw = 130.0;
    pen.s.text(
        Rect::new(x, y, lw, 30.0),
        "Speech to text",
        BODY_SEMI,
        o.ink,
        Align::Leading,
    );
    pen.segments(
        x + lw + 12.0,
        y,
        &[
            ("On this PC", u.voice_local, Hit::VoiceLocal(true)),
            ("Cloud", !u.voice_local, Hit::VoiceLocal(false)),
        ],
    );
    y += 30.0 + 8.0;
    let stt_note = if u.voice_local {
        "Speech turns into text on this PC (local Whisper or on-device model). Live stays off."
    } else {
        "Your voice is sent with your request, to the companies on the previous screen."
    };
    y = pen.para(x, y, w, stt_note, CALLOUT, o.ink2) + 18.0;

    // Also speak replies
    y = pen.switch(
        x,
        y,
        w,
        "Also speak replies",
        Some("Off by default. Answers are always written on screen; this reads them out loud too."),
        u.voice_on,
        Setting::VoiceOn,
    );
    if u.voice_on {
        y += 12.0;
        let (seg_end_x, _) = pen.segments_xy(
            x,
            y,
            &[
                (
                    "On this PC",
                    u.voice_engine == VoiceEngine::System,
                    Hit::VoiceEngine(false),
                ),
                ("OpenAI", u.voice_engine == VoiceEngine::OpenAI, Hit::VoiceEngine(true)),
            ],
        );
        pen.secondary(
            seg_end_x + 10.0,
            y + 15.0,
            "Play a test reply",
            Some(Glyph::Speaker),
            Hit::TestVoice,
            true,
        );
        y += 36.0 + 8.0;
        let vnote = if u.voice_engine == VoiceEngine::System {
            "Spoken on this PC. Nothing leaves it."
        } else if (u.key_saved)("OPENAI_API_KEY") {
            "Each reply's text goes to OpenAI."
        } else {
            "Needs an OpenAI key. Until then it speaks on this PC."
        };
        y = pen.para(x, y, w, vnote, CALLOUT, o.ink2);
    }
    y
}

fn voice_art(pen: &mut Pen, band: Rect) {
    let cx = band.mid_x();
    let cy = band.mid_y();
    let paper = Rgba::WHITE;
    let ink = hex(0x15171C, 1.0);
    let ink2 = hex(0x50555F, 1.0);
    let canopy = hex(0xFF6233, 1.0);
    // Concentric rings around the listening Drop.
    for (i, d) in [84.0f32, 122.0, 160.0].iter().enumerate() {
        let a = 0.50 - i as f32 * 0.14;
        pen.s.circle(cx, cy, d / 2.0, None, Some((paper.opacity(a), 2.0)));
    }
    // Canopy listening waves.
    pen.s.circle(cx, cy, 40.0, None, Some((canopy.opacity(0.45), 3.0)));
    pen.s.circle(cx, cy, 52.0, None, Some((canopy.opacity(0.22), 2.0)));
    let size = 28.0 * 2.4;
    pen.s.push(Op::Drop {
        x: cx - size * (16.0 / 28.0),
        y: cy - size * (16.0 / 28.0),
        size,
        state: BuddyState::Listening,
        shimmer: None,
    });
    // Left waveform bars.
    let bars = [10.0f32, 22.0, 34.0, 18.0, 28.0, 12.0, 24.0];
    let total_w = bars.len() as f32 * 5.0 + (bars.len() - 1) as f32 * 4.0;
    let mut bx = cx - 190.0 - total_w / 2.0;
    for h in bars {
        pen.s
            .fill(Rect::new(bx, cy - h / 2.0, 5.0, h), 2.5, paper.opacity(0.95));
        bx += 9.0;
    }
    // Right result card ("Found one result").
    let card = Rect::new(cx + 205.0 - 105.0, cy - 52.0, 210.0, 104.0);
    pen.s.push(Op::Shadow {
        rect: card.offset(0.0, 5.0),
        radius: 12.0,
        color: Rgba::BLACK.opacity(0.14),
        blur: 10.0,
        dy: 0.0,
    });
    pen.s.fill(card, 12.0, paper);
    pen.s.text(
        Rect::new(card.x + 12.0, card.y + 12.0, card.w - 24.0, 18.0),
        "Found one result",
        Font::ui(14.0, 700),
        ink,
        Align::Leading,
    );
    pen.s.wrapped(
        Rect::new(card.x + 12.0, card.y + 34.0, card.w - 24.0, 34.0),
        "Jev Lindqvist, Design. Opened in Directory.",
        Font::ui(12.0, 400),
        ink2,
    );
    pen.s.fill(
        Rect::new(card.x + 12.0, card.y + 74.0, 150.0, 5.0),
        2.5,
        Rgba::BLACK.opacity(0.10),
    );
    pen.s.fill(
        Rect::new(card.x + 12.0, card.y + 85.0, 110.0, 5.0),
        2.5,
        Rgba::BLACK.opacity(0.10),
    );
}

// ---- 5. Modes ----

fn modes_page(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let gap = 12.0;
    let cw = (w - gap) / 2.0;
    let ch = pen
        .choice_card_height(
            cw,
            "Acts in your apps while you keep working. Your pointer stays put.",
            Some("Default"),
        )
        .max(pen.choice_card_height(
            cw,
            "Explains, points and draws. You do the clicking.",
            Some("Never acts"),
        ));
    pen.choice_card(
        Rect::new(x, y, cw, ch),
        Glyph::Sparkle,
        "Background",
        "Acts in your apps while you keep working. Your pointer stays put.",
        Some("Default"),
        u.mode == Mode::Background,
        true,
        Hit::Mode(Mode::Background),
    );
    pen.choice_card(
        Rect::new(x + cw + gap, y, cw, ch),
        Glyph::Hand,
        "Guide",
        "Explains, points and draws. You do the clicking.",
        Some("Never acts"),
        u.mode == Mode::Guide,
        true,
        Hit::Mode(Mode::Guide),
    );
    let mut y = y + ch + 14.0;

    // Private mode card.
    let card_top = y;
    let first = pen.s.ops.len();
    let mut sy = pen.switch(
        x + 14.0,
        card_top + 14.0,
        w - 28.0,
        "Private mode",
        Some("Shares one app you pick. Everything else is blacked out."),
        u.capture_mode == CaptureMode::App,
        Setting::PrivateMode,
    );
    if u.capture_mode == CaptureMode::App {
        sy = private_app_row(pen, u.private_app, x + 14.0, sy + 10.0);
    }
    let card = Rect::new(x, card_top, w, sy + 14.0 - card_top);
    pen.s.ops.insert(
        first,
        Op::RoundRect {
            rect: card,
            radius: 14.0,
            fill: Some(Paint::Solid(o.card)),
            stroke: None,
        },
    );
    y = card.bottom() + 14.0;

    // Safety rows.
    let lead = 108.0;
    let k1 = pen.keycap(x, y + 20.0, "esc", false);
    pen.keycap(x + k1 + 6.0, y + 20.0, "esc", false);
    pen.s.text(
        Rect::new(x + lead + 14.0, y, w - lead - 14.0, 40.0),
        "Press Esc twice to stop everything, any time.",
        BODY_SEMI,
        o.ink,
        Align::Leading,
    );
    y += 40.0 + 10.0;
    pen.s.glyph(Glyph::Hand, x + lead / 2.0, y + 12.0, 20.0, o.ink);
    let safety_line = if u.confirm_risky {
        "It asks first only before sends, deletes, purchases, payments and passwords."
    } else {
        "Asking first is off. Turn it on in Settings > Safety."
    };
    pen.para(x + lead + 14.0, y + 2.0, w - lead - 14.0, safety_line, BODY_SEMI, o.ink)
        .max(y + 24.0)
}

fn modes_art(pen: &mut Pen, band: Rect) {
    let paper = Rgba::WHITE;
    let ink = hex(0x15171C, 1.0);
    let orange = hex(0xC93C12, 1.0);
    let total = 170.0 + 44.0 + 170.0 + 44.0 + 114.0;
    let x0 = band.mid_x() - total / 2.0;
    let cy = band.mid_y();

    // Left: Background mini-window + Working Drop.
    let w1 = Rect::new(x0, cy - 52.0, 170.0, 104.0);
    let c1 = mini_window(pen, w1);
    for (i, lw) in [110.0, 80.0, 120.0].iter().enumerate() {
        pen.s.fill(
            Rect::new(c1.x + 12.0, c1.y + 10.0 + i as f32 * 12.0, *lw, 5.0),
            2.5,
            Rgba::BLACK.opacity(0.10),
        );
    }
    pen.s.push(Op::Drop {
        x: w1.x + 116.0,
        y: w1.y + 56.0,
        size: 47.6,
        state: BuddyState::Working,
        shimmer: None,
    });

    // Middle: Guide mini-window with highlighted Search button + Idle Drop.
    let w2 = Rect::new(w1.right() + 44.0, cy - 52.0, 170.0, 104.0);
    let c2 = mini_window(pen, w2);
    let btn = Rect::new(c2.x + 16.0, c2.y + 14.0, 68.0, 24.0);
    pen.s.fill(btn, 6.0, Rgba::BLACK.opacity(0.06));
    pen.s.text(btn, "Search", Font::ui(12.0, 600), ink, Align::Center);
    pen.s.stroke(btn.inset(-5.0, -5.0), 9.0, orange, 2.0);
    pen.s.push(Op::Drop {
        x: w2.x + 88.0,
        y: w2.y + 58.0,
        size: 47.6,
        state: BuddyState::Idle,
        shimmer: None,
    });

    // Right: two 3D esc keycaps.
    let kx = w2.right() + 44.0;
    for i in 0..2 {
        let kr = Rect::new(kx + i as f32 * 60.0, cy - 23.0, 54.0, 46.0);
        pen.s.fill(kr.offset(0.0, 3.0), 10.0, Rgba::BLACK.opacity(0.16));
        pen.s.fill(kr, 10.0, paper);
        pen.s.text(kr, "esc", Font::ui(17.0, 600), ink, Align::Center);
    }
}

// ---- 6. First try (Screenshot 7) ----

fn first_try_page(pen: &mut Pen, u: &Setup, x: f32, y: f32, w: f32) -> f32 {
    let o = pen.o;
    let mut y = y;
    let title = if u.guide == Guide::Idle { "Show me" } else { "Run again" };
    let b = pen.secondary(x, y + 18.0, title, Some(Glyph::Play), Hit::ShowMe, !u.guide.running());
    pen.s.text(
        Rect::new(b.right() + 12.0, y, w - b.w - 12.0, 36.0),
        u.guide.caption(),
        BODY_MEDIUM,
        o.ink2,
        Align::Leading,
    );
    y += 36.0 + 14.0;

    let label = if u.real_demo() {
        "Or try a dry run on your own screen".to_string()
    } else {
        format!("Or try \u{201C}{INSTANT_DEMO}\u{201D} on your screen")
    };
    let enabled = u.flow.may_send(u.consent) && *u.demo != Demo::Running;
    let r = pen.text_button(x - 4.0, y + 13.0, &label, true, Hit::TryDryRun, enabled);
    if let Some(line) = u.demo_line() {
        pen.s.text(
            Rect::new(r.right() + 10.0, y, (w - r.w - 10.0).max(80.0), 26.0),
            line,
            CALLOUT,
            o.ink2,
            Align::Leading,
        );
    }
    y += 26.0 + 14.0;

    // Switches on a card (Screenshot 7: Open at sign-in + Remember my recent tasks).
    let top = y;
    let first = pen.s.ops.len();
    let mut sy = pen.switch(
        x + 14.0,
        top + 14.0,
        w - 28.0,
        "Open Freefall at sign-in",
        Some("Starts Freefall automatically when you sign in to Windows."),
        u.open_at_sign_in,
        Setting::OpenAtSignIn,
    );
    sy = pen.switch(
        x + 14.0,
        sy + 12.0,
        w - 28.0,
        "Remember my recent tasks",
        Some("Kept on this PC. A short summary goes with each request."),
        u.memory_enabled,
        Setting::Memory,
    );
    let card = Rect::new(x, top, w, sy + 14.0 - top);
    pen.s.ops.insert(
        first,
        Op::RoundRect {
            rect: card,
            radius: 14.0,
            fill: Some(Paint::Solid(o.card)),
            stroke: None,
        },
    );
    y = card.bottom() + 14.0;

    // Shortcut keycap row.
    let kw = pen.keycap(x, y + 20.0, u.hotkey, false);
    let text = "opens Freefall from any app, even when its taskbar icon is hidden.";
    let bottom = pen.para(x + kw + 10.0, y + 11.0, w - kw - 10.0, text, BODY_SEMI, o.ink);
    y = bottom.max(y + 40.0);
    if let Some(note) = u.hotkey_note {
        y += 6.0;
        pen.s.glyph(Glyph::Warning, x + 6.5, y + 8.0, 12.0, o.ink);
        y = pen.para(x + 20.0, y, w - 20.0, note, CALLOUT, o.ink);
    }
    y += 12.0;
    pen.s.glyph(Glyph::Gear, x + 7.0, y + 8.0, 12.0, o.ink2);
    pen.s.text(
        Rect::new(x + 20.0, y, w - 20.0, 16.0),
        "You can change all of this in Settings.",
        CALLOUT,
        o.ink2,
        Align::Leading,
    );
    y + 18.0
}

// ---- Shared hero art helpers ----

fn mini_window(pen: &mut Pen, r: Rect) -> Rect {
    let paper = Rgba::WHITE;
    pen.s.push(Op::Shadow {
        rect: r.offset(0.0, 6.0),
        radius: 10.0,
        color: Rgba::BLACK.opacity(0.16),
        blur: 12.0,
        dy: 2.0,
    });
    pen.s.fill(r, 10.0, paper);
    // Three signature window dots matching the onboarding artwork.
    for (i, c) in [0xFF5F57u32, 0xFEBC2E, 0x28C840].iter().enumerate() {
        pen.s
            .circle(r.x + 14.0 + i as f32 * 13.0, r.y + 13.0, 4.0, Some(hex(*c, 1.0)), None);
    }
    Rect::new(r.x, r.y + 22.0, r.w, r.h - 22.0)
}

fn sky_chip(pen: &mut Pen, x: f32, cy: f32, text: &str, icon: Option<Glyph>, on: bool) -> f32 {
    let orange = hex(0xC93C12, 1.0);
    let ink = hex(0x15171C, 1.0);
    let font = Font::ui(13.0, 600);
    let iw = if icon.is_some() { 18.0 } else { 0.0 };
    let cw = if on { 18.0 } else { 0.0 };
    let w = pen.width(text, font) + 26.0 + iw + cw;
    let r = Rect::new(x, cy - 16.0, w, 32.0);
    pen.s.push(Op::Shadow {
        rect: r.offset(0.0, 3.0),
        radius: 16.0,
        color: Rgba::BLACK.opacity(0.12),
        blur: 6.0,
        dy: 0.0,
    });
    pen.s.fill(r, 16.0, Rgba::WHITE.opacity(if on { 1.0 } else { 0.88 }));
    if on {
        pen.s.stroke(r.inset(1.0, 1.0), 15.0, orange, 2.0);
    }
    if let Some(g) = icon {
        pen.s.glyph(g, r.x + 13.0 + 6.0, cy, 12.0, ink);
    }
    pen.s.text(
        Rect::new(r.x + 13.0 + iw, r.y, w - 26.0 - iw - cw + 2.0, r.h),
        text,
        font,
        ink,
        Align::Leading,
    );
    if on {
        pen.s.circle(r.right() - 13.0 - 6.0, cy, 6.0, Some(orange), None);
        pen.s.glyph(Glyph::Check, r.right() - 13.0 - 6.0, cy, 6.0, Rgba::WHITE);
    }
    w
}

fn sky_chip_centered(pen: &mut Pen, cx: f32, cy: f32, text: &str, icon: Option<Glyph>, on: bool) {
    let font = Font::ui(13.0, 600);
    let iw = if icon.is_some() { 18.0 } else { 0.0 };
    let cw = if on { 18.0 } else { 0.0 };
    let w = pen.width(text, font) + 26.0 + iw + cw;
    sky_chip(pen, cx - w / 2.0, cy, text, icon, on);
}

fn practice_stage(pen: &mut Pen, band: Rect, phase: Guide) {
    let (ox, oy) = (band.x, band.y);
    let paper = Rgba::WHITE;
    let ink = hex(0x15171C, 1.0);
    let ink2 = hex(0x50555F, 1.0);
    let line = hex(0xD5D8DE, 1.0);
    let orange = hex(0xC93C12, 1.0);
    let card = Rect::new(ox + 150.0, oy + 22.0, 380.0, 126.0);
    pen.s.push(Op::Shadow {
        rect: card.offset(0.0, 8.0),
        radius: 12.0,
        color: Rgba::BLACK.opacity(0.18),
        blur: 16.0,
        dy: 2.0,
    });
    pen.s.fill(card, 12.0, paper);
    let (cx, mut cy) = (card.x + 16.0, card.y + 14.0);
    for (i, c) in [0xFF5F57u32, 0xFEBC2E, 0x28C840].iter().enumerate() {
        pen.s
            .circle(cx + 4.5 + i as f32 * 14.0, cy + 8.5, 4.5, Some(hex(*c, 1.0)), None);
    }
    pen.s.text(
        Rect::new(cx + 48.0, cy, 240.0, 17.0),
        "Practice: Directory",
        Font::ui(13.0, 600),
        ink,
        Align::Leading,
    );
    cy += 17.0 + 10.0;
    let typing = matches!(phase, Guide::ClickField | Guide::Typing);
    let field = Rect::new(cx, cy, 230.0, 28.0);
    pen.s.fill(field, 7.0, paper);
    pen.s.stroke(
        field.inset(0.5, 0.5),
        7.0,
        if typing { orange } else { line },
        if typing { 2.0 } else { 1.0 },
    );
    pen.s
        .circle(field.x + 13.0, field.mid_y() - 1.0, 4.0, None, Some((ink2, 1.3)));
    pen.s.push(Op::Line {
        from: (field.x + 16.0, field.mid_y() + 2.0),
        to: (field.x + 19.0, field.mid_y() + 5.0),
        color: ink2,
        width: 1.3,
    });
    let query = phase as u8 >= Guide::Typing as u8;
    pen.s.text(
        Rect::new(field.x + 26.0, field.y, 190.0, field.h),
        if query { "Jev" } else { "Search people" },
        Font::ui(13.0, 400),
        if query { ink } else { ink2 },
        Align::Leading,
    );
    let button = Rect::new(field.right() + 8.0, cy, 76.0, 28.0);
    let pressing = phase == Guide::PressSearch;
    pen.s.fill(button, 7.0, hex(0xEEF0F3, 1.0));
    pen.s.stroke(
        button.inset(0.5, 0.5),
        7.0,
        if pressing { orange } else { line },
        if pressing { 2.0 } else { 1.0 },
    );
    pen.s.text(button, "Search", Font::ui(13.0, 600), ink, Align::Center);
    cy += 28.0 + 10.0;
    let mut rx = cx;
    if phase == Guide::Done {
        pen.s.circle(rx + 6.0, cy + 8.0, 6.0, Some(hex(0x137A50, 1.0)), None);
        pen.s.glyph(Glyph::Check, rx + 6.0, cy + 8.0, 6.0, paper);
        rx += 18.0;
    }
    pen.s.text(
        Rect::new(rx, cy, 300.0, 16.0),
        if phase == Guide::Done {
            "Results for Jev: Jev Lindqvist"
        } else {
            "No search yet"
        },
        MONO_SMALL,
        ink2,
        Align::Leading,
    );
    if phase == Guide::Asked {
        let t = "\u{201C}Search the directory for Jev\u{201D}";
        let f = Font::ui(13.0, 600);
        let w = pen.width(t, f) + 24.0;
        let r = Rect::new(ox + 470.0, oy + 64.0, w, 32.0);
        pen.s.push(Op::Shadow {
            rect: r.offset(0.0, 4.0),
            radius: 16.0,
            color: Rgba::BLACK.opacity(0.14),
            blur: 8.0,
            dy: 0.0,
        });
        pen.s.fill(r, 16.0, paper);
        pen.s.text(r, t, f, ink, Align::Center);
    }
    let (tx, ty) = match phase {
        Guide::Idle | Guide::Asked => (610.0, 116.0),
        Guide::ClickField | Guide::Typing => (150.0 + 16.0 + 150.0, 22.0 + 14.0 + 17.0 + 10.0 + 14.0),
        Guide::PressSearch | Guide::Done => (150.0 + 16.0 + 230.0 + 8.0 + 66.0, 22.0 + 14.0 + 17.0 + 10.0 + 20.0),
    };
    let state = match phase {
        Guide::Idle => BuddyState::Idle,
        Guide::Asked => BuddyState::Thinking,
        Guide::Done => BuddyState::Done,
        _ => BuddyState::Working,
    };
    let size = 28.0 * 1.4;
    let k = size / 28.0;
    pen.s.push(Op::Drop {
        x: ox + tx - 3.0 * k,
        y: oy + ty - 3.0 * k,
        size,
        state,
        shimmer: None,
    });
    if phase.running() && phase != Guide::Asked {
        let t = phase.caption();
        let f = Font::ui(12.0, 600);
        let w = pen.width(t, f) + 20.0;
        let r = Rect::new(ox + tx + 30.0, oy + ty + 22.0 - 13.0, w, 26.0);
        pen.s.fill(r, 13.0, orange);
        pen.s.text(r, t, f, Rgba::WHITE, Align::Center);
    }
}

#[cfg(test)]
mod tests {
    use super::super::draw::Estimate;
    use super::*;

    #[test]
    fn skip_never_passes_the_disclosure_or_permissions() {
        let mut f = Flow::default();
        assert_eq!(f.step, Step::Welcome);
        assert!(!f.can_go_back() && !f.can_skip());
        assert!(f.next(false));
        assert_eq!(f.step, Step::Model);
        assert!(f.can_skip() && f.can_go_back());
        assert_eq!(f.skip_target(), Some(Step::Share));
        assert!(f.skip(false));
        assert_eq!(f.step, Step::Share);
        assert!(!f.can_skip());
        assert!(!f.next(false), "no consent, no way on");
        assert!(!f.may_send(false));
        assert!(f.next(true));
        assert_eq!(f.step, Step::Permissions);
        assert!(!f.can_skip(), "permissions is a gate");
        assert!(f.may_send(true) && !f.may_send(false));
        assert!(f.next(true));
        assert_eq!(f.step, Step::Voice);
        assert_eq!(f.skip_target(), Some(Step::FirstTry));
        assert!(f.next(true));
        assert_eq!(f.step, Step::Modes);
        assert_eq!(f.skip_target(), Some(Step::FirstTry));
        assert!(f.skip(true));
        assert_eq!(f.step, Step::FirstTry);
        assert!(f.can_finish(true) && !f.can_finish(false));
        assert!(f.next(true));
        assert!(f.finished);
        assert!(!f.next(true));
    }

    #[test]
    fn seven_screens_match_the_screenshots() {
        assert_eq!(Step::ALL.len(), 7);
        assert_eq!(Step::Welcome.number(), None);
        assert_eq!(Step::Model.number(), Some(1));
        assert_eq!(Step::Share.number(), Some(2));
        assert_eq!(Step::Permissions.number(), Some(3));
        assert_eq!(Step::Voice.number(), Some(4));
        assert_eq!(Step::Modes.number(), Some(5));
        assert_eq!(Step::FirstTry.number(), Some(6));
        assert!(Step::Share.is_gate() && Step::Permissions.is_gate());
        assert_eq!(Step::from_key("agent"), Some(Step::Model));
        assert_eq!(Step::from_key("practice"), Some(Step::FirstTry));
    }

    #[test]
    fn resume_goes_through_the_gates() {
        assert_eq!(Flow::resume(Some("firstTry"), false).step, Step::Share);
        assert_eq!(Flow::resume(Some("firstTry"), true).step, Step::FirstTry);
        assert_eq!(Flow::resume(Some("modes"), true).step, Step::Modes);
        assert_eq!(Flow::resume(Some("voice"), true).step, Step::Voice);
        assert_eq!(Flow::resume(Some("nonsense"), true).step, Step::Welcome);
        assert_eq!(Flow::resume(None, true).step, Step::Welcome);
    }

    #[test]
    fn the_guide_script() {
        assert_eq!(Guide::at(-1.0), Guide::Idle);
        assert_eq!(Guide::at(0.0), Guide::Asked);
        assert_eq!(Guide::at(2.3), Guide::Typing);
        assert_eq!(Guide::at(100.0), Guide::Done);
        assert!(Guide::Typing.running() && !Guide::Done.running());
    }

    fn setup<'a>(
        flow: &'a Flow,
        provider: &'a str,
        draft: &'a Draft,
        demo: &'a Demo,
        saved: &'a dyn Fn(&str) -> bool,
    ) -> Setup<'a> {
        Setup {
            flow,
            provider,
            model: brain::provider(provider).default_model,
            custom_model_url: "",
            custom_model_alias: "",
            custom_allow_http: false,
            custom_url_error: None,
            key_saved: saved,
            chatgpt_sign_in: ChatGptSignIn::Missing,
            local_base_url: None,
            recipients: &[],
            disclosure: "Freefall sends your screen, your voice and the text of the app you are using to OpenAI, while it is running. Memory is on: your requests also carry a short list of your recent tasks and stated preferences, kept only on this PC in ~/.freefall.",
            disclosure_new: None,
            consent: false,
            capture_mode: CaptureMode::Screen,
            private_app: "",
            sending_text: "Shared with OpenAI when you ask: your screen and app text",
            draft,
            grants: [true, false, false],
            check: Phase::Idle,
            mode: Mode::Background,
            confirm_risky: true,
            voice_local: false,
            voice_on: false,
            voice_engine: VoiceEngine::System,
            talk_hotkey: "Ctrl+Space",
            open_at_sign_in: false,
            memory_enabled: true,
            hotkey: "Ctrl+Alt+Space",
            hotkey_note: None,
            guide: Guide::Idle,
            demo,
            demo_note: None,
            clock: 0.0,
            hover: None,
            scroll: 0.0,
            height: HEIGHT,
        }
    }

    #[test]
    fn all_seven_screens_render_with_expected_controls() {
        let draft = Draft::default();
        let demo = Demo::Idle;
        let none = |_: &str| false;

        // 0. Welcome
        let f0 = Flow::walked(Step::Welcome);
        let u = setup(&f0, "OpenAI", &draft, &demo, &none);
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        let t = s.texts();
        assert!(t.contains(&"Freefall"));
        assert!(t.contains(&"Get started"));
        assert!(t.contains(&"Six short steps. Change anything later in Settings."));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::Primary));

        // 1. Model
        let f1 = Flow::walked(Step::Model);
        let u = setup(&f1, "OpenAI", &draft, &demo, &none);
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        let t = s.texts();
        assert!(t.contains(&"Pick your model"));
        assert!(
            t.contains(&"ChatGPT plan")
                && t.contains(&"OpenAI key")
                && t.contains(&"Other providers")
                && t.contains(&"Fully local")
        );
        assert!(t.contains(&"Just looking? Use the Demo model"));
        assert!(s.inputs.iter().any(|i| i.id == FieldId::Key && i.secret));
        assert!(
            s.inputs
                .iter()
                .any(|i| i.id == FieldId::Model && i.value == "gpt-6-luna")
        );

        // 2. What is sent (Private mode without app disables "I understand")
        let f2 = Flow::walked(Step::Share);
        let mut u = setup(&f2, "OpenAI", &draft, &demo, &none);
        u.capture_mode = CaptureMode::App;
        assert!(!u.primary_enabled());
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        assert!(s.texts().contains(&"What is sent, and to whom"));
        assert!(s.texts().contains(&"Only One app"));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::PickPrivateApp));
        assert!(!s.hits.iter().any(|(_, h)| *h == Hit::Primary));

        // 3. Permissions
        let f3 = Flow::walked(Step::Permissions);
        let u = setup(&f3, "OpenAI", &draft, &demo, &none);
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        assert!(s.texts().contains(&"Let Freefall see, hear and act"));
        assert!(s.texts().contains(&"1 of 3 allowed"));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::OpenPermission(1)));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::OpenPermission(2)));

        // 4. Voice
        let f4 = Flow::walked(Step::Voice);
        let mut u = setup(&f4, "OpenAI", &draft, &demo, &none);
        u.voice_on = true;
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        assert!(s.texts().contains(&"Talk to it"));
        assert!(s.texts().contains(&"Found one result"));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::VoiceLocal(true)));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::TestVoice));

        // 5. Modes
        let f5 = Flow::walked(Step::Modes);
        let u = setup(&f5, "OpenAI", &draft, &demo, &none);
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        assert!(s.texts().contains(&"How it works with you"));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::Mode(Mode::Background)));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::Mode(Mode::Guide)));

        // 6. First try
        let f6 = Flow::walked(Step::FirstTry);
        let mut u = setup(&f6, "OpenAI", &draft, &demo, &none);
        u.consent = true;
        let (s, _) = layout(&u, Ob::new(Appearance::Dark), &Estimate);
        assert!(s.texts().contains(&"Try it safely"));
        assert!(s.texts().contains(&"Done"));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::ShowMe));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::Toggle(Setting::OpenAtSignIn)));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::Toggle(Setting::Memory)));
    }

    #[test]
    fn custom_private_model_onboarding_fields_and_disclosure() {
        let draft = Draft::default();
        let demo = Demo::Idle;
        let none = |_: &str| false;
        let f1 = Flow::walked(Step::Model);
        let mut u = setup(&f1, brain::CUSTOM_PROVIDER, &draft, &demo, &none);
        u.model = "private-qwen-27b";
        u.custom_model_url = "http://10.0.0.5:8080";
        u.custom_model_alias = "Lab Qwen";
        u.custom_allow_http = true;
        u.height = 1000.0;
        assert!(u.real_demo(), "URL + model ready without requiring a key");
        let (s, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        let t = s.texts();
        assert!(t.contains(&"Custom"));
        assert!(t.contains(&"API URL"));
        assert!(t.contains(&"Model alias"));
        assert!(t.contains(&"Model name"));
        assert!(t.contains(&"Allow HTTP (unencrypted)"));
        assert!(t.contains(&"Password / API key"));
        assert!(t.contains(&"Data goes to Lab Qwen (10.0.0.5:8080)"));
        assert!(
            s.inputs
                .iter()
                .any(|i| i.id == FieldId::CustomModelUrl && i.value == "http://10.0.0.5:8080")
        );
        assert!(
            s.inputs
                .iter()
                .any(|i| i.id == FieldId::CustomModelAlias && i.value == "Lab Qwen")
        );
        assert!(
            s.inputs
                .iter()
                .any(|i| i.id == FieldId::Model && i.value == "private-qwen-27b")
        );
        assert!(s.inputs.iter().any(|i| i.id == FieldId::Key && i.secret));
        assert!(s.hits.iter().any(|(_, h)| *h == Hit::Toggle(Setting::CustomAllowHttp)));

        // Blank or invalid Custom URL must not claim "Data stays on this PC".
        let mut u_empty = setup(&f1, brain::CUSTOM_PROVIDER, &draft, &demo, &none);
        u_empty.height = 1000.0;
        assert_eq!(
            u_empty.data_line(brain::CUSTOM_PROVIDER),
            "Set an API URL to see where data goes"
        );
        let (s_empty, _) = layout(&u_empty, Ob::new(Appearance::Light), &Estimate);
        assert!(s_empty.texts().contains(&"Set an API URL to see where data goes"));

        // When Custom key is saved, Remove button is offered alongside Replace.
        let saved = |a: &str| a == brain::CUSTOM_MODEL_KEY_ACCOUNT;
        u.key_saved = &saved;
        let (s2, _) = layout(&u, Ob::new(Appearance::Light), &Estimate);
        assert!(s2.hits.iter().any(|(_, h)| *h == Hit::ReplaceKey));
        assert!(s2.hits.iter().any(|(_, h)| *h == Hit::RemoveCustomKey));
    }
}
