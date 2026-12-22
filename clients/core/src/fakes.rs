//! Fake OS backends: a fixture frame, a scripted accessibility tree, an input
//! recorder. They run on any OS and never touch the real screen, pointer or
//! keyboard, so the whole client is testable on a Mac.

use std::cell::RefCell;
use std::collections::{HashMap, VecDeque};
use std::rc::Rc;

use crate::backend::{
    Accessibility, AudioInput, AudioOutput, AxAction, Backends, Capture, Change, Clipboard, Desktop, Frame, Input,
    Markers, Ocr, OpenKind, Overlay, OverlayEvent, OverlayView, Speech,
};
use crate::plan::{Held, PlannedEvent, PointerSpeed};
use crate::privacy::{AxNode, CapturePlan, OcrLine, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};
use crate::voice::AudioStartError;

/// 1280x800 JPEG: white, a blue button-sized block in the middle.
pub const FIXTURE_JPEG: &[u8] = include_bytes!("../fixtures/frame.jpg");
pub const FIXTURE_SIZE: [u32; 2] = [1280, 800];

pub struct FakeCapture {
    pub display: DisplayInfo,
    pub windows: Vec<WindowInfo>,
    /// The owner the next frames report (Private mode). None = full screen.
    pub owner: Option<TargetBinding>,
    pub grabs: Rc<RefCell<u32>>,
}

impl FakeCapture {
    pub fn new() -> Self {
        FakeCapture {
            display: DisplayInfo {
                id: 1,
                width_pt: 1280.0,
                height_pt: 800.0,
                scale: 1.0,
                origin: [0.0, 0.0],
            },
            windows: Vec::new(),
            owner: None,
            grabs: Rc::new(RefCell::new(0)),
        }
    }
}

impl Default for FakeCapture {
    fn default() -> Self {
        Self::new()
    }
}

impl Capture for FakeCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        vec![self.display.clone()]
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == self.display.id).then_some([
            self.display.origin[0],
            self.display.origin[1],
            self.display.width_pt,
            self.display.height_pt,
        ])
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.windows.clone()
    }
    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        *self.grabs.borrow_mut() += 1;
        // The fixture stands in for whatever the plan allows; Private-mode
        // frames report the owner the test set.
        let owner = if plan.keep.is_some() { self.owner } else { None };
        Ok(Frame {
            jpeg: FIXTURE_JPEG.to_vec(),
            width: FIXTURE_SIZE[0],
            height: FIXTURE_SIZE[1],
            owner,
            change: Change::Send(vec![]),
        })
    }
}

#[derive(Default)]
pub struct FakeAccessibility {
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub reads: Rc<RefCell<Vec<TargetBinding>>>,
    /// Whether select-all finds a focused text field and verifies the selection.
    pub select_all: Rc<RefCell<bool>>,
    /// What `replace_selection` replaced, and the switch to refuse it.
    pub replaced: Rc<RefCell<Vec<String>>>,
    pub replace_fail: Rc<RefCell<Option<String>>>,
    /// The password fields `secure_fields` reports (global points).
    pub secure: Rc<RefCell<Vec<[f64; 4]>>>,
    /// Every target `secure_fields` was asked about.
    pub secure_reads: Rc<RefCell<Vec<TargetBinding>>>,
}

impl Accessibility for FakeAccessibility {
    fn tree(&mut self, target: TargetBinding, _region: [f64; 4], _frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        Ok(self.tree.borrow().clone())
    }
    fn act(&mut self, _target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let name = element.title.clone().or(element.label.clone()).unwrap_or_default();
        self.acted.borrow_mut().push((name, action.clone()));
        Ok(match action {
            AxAction::Press => "ax-press",
            AxAction::Focus => "ax-focus",
            AxAction::Insert(_) => "ax-insert",
        })
    }
    fn select_all(&mut self, _target: TargetBinding) -> Result<Option<String>, String> {
        if *self.select_all.borrow() {
            Ok(Some("select all".into()))
        } else {
            Ok(None)
        }
    }
    fn replace_selection(&mut self, _target: TargetBinding, text: &str) -> Result<(), String> {
        if let Some(why) = self.replace_fail.borrow().clone() {
            return Err(why);
        }
        self.replaced.borrow_mut().push(text.to_string());
        Ok(())
    }
    fn secure_fields(&mut self, target: TargetBinding) -> Result<Vec<[f64; 4]>, String> {
        self.secure_reads.borrow_mut().push(target);
        Ok(self.secure.borrow().clone())
    }
}

/// Records what would be posted and what the agent would hold. `fail_after`
/// makes the next post stop after that many events, like a SendInput call
/// that Windows cuts short; the fake then releases, as a real backend must.
#[derive(Default)]
pub struct FakeInput {
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    /// Every release, with what it let go of.
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    /// The pointer speed the session set.
    pub speed: Rc<RefCell<PointerSpeed>>,
}

impl Input for FakeInput {
    fn name(&self) -> &'static str {
        "fake"
    }
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        assert!(
            !mode.posts_nothing(),
            "dry-run and guide must never reach an input backend"
        );
        let cut = self.fail_after.borrow_mut().take();
        for e in events.iter().take(cut.unwrap_or(usize::MAX)) {
            self.posted.borrow_mut().push((mode, e.clone()));
            self.held.borrow_mut().apply(e);
        }
        if cut.is_some_and(|n| n < events.len()) {
            self.release_all()?;
            return Err("input: blocked part way (fake)".into());
        }
        Ok(if mode == Mode::Background && target.is_some() {
            "pid-events"
        } else {
            "hid-events"
        })
    }
    fn held(&self) -> Vec<String> {
        self.held.borrow().names()
    }
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().release_events();
        self.release_with(ups)
    }
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        let ups = self.held.borrow().let_go_events();
        self.release_with(ups)
    }
    fn set_pointer_speed(&mut self, speed: PointerSpeed) {
        *self.speed.borrow_mut() = speed;
    }
}

impl FakeInput {
    fn release_with(&mut self, ups: Vec<PlannedEvent>) -> Result<Vec<String>, String> {
        let names = self.held.borrow().names();
        let mode = self.posted.borrow().last().map(|(m, _)| *m).unwrap_or(Mode::Drive);
        self.posted.borrow_mut().extend(ups.into_iter().map(|e| (mode, e)));
        self.held.borrow_mut().clear();
        self.released.borrow_mut().push(names.clone());
        Ok(names)
    }
}

#[derive(Default, Clone)]
pub struct FakeProbe {
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
}

impl ProcessProbe for FakeProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        self.alive.borrow().get(&pid).copied()
    }
}

/// A fake desktop: the names that open (as an app or a folder), and the
/// pointer and frontmost app `client.state` reports.
#[derive(Default)]
pub struct FakeDesktop {
    pub apps: Rc<RefCell<Vec<String>>>,
    pub folders: Rc<RefCell<Vec<String>>>,
    /// Every open, with whether it was to be brought forward (Drive).
    pub opened: Rc<RefCell<Vec<(String, bool)>>>,
    /// The pointer in global points; None = cannot be read.
    pub pointer: Rc<RefCell<Option<[f64; 2]>>>,
    /// The frontmost app instance.
    pub frontmost: Rc<RefCell<Option<TargetBinding>>>,
    /// The app's name, reported on the whole screen when frontmost.
    pub frontmost_name: Rc<RefCell<Option<String>>>,
    /// The app instance owning the window at a global point (None elsewhere).
    pub at: Rc<RefCell<Option<TargetBinding>>>,
}

impl Desktop for FakeDesktop {
    fn resolve_open(&self, name: &str) -> Option<OpenKind> {
        let n = name.trim().to_ascii_lowercase();
        if self.apps.borrow().iter().any(|a| a.to_ascii_lowercase() == n) {
            Some(OpenKind::App)
        } else if self.folders.borrow().iter().any(|a| a.to_ascii_lowercase() == n) {
            Some(OpenKind::Folder)
        } else {
            None
        }
    }
    fn open(&mut self, name: &str, activate: bool) -> Result<(), String> {
        if self.resolve_open(name).is_none() {
            return Err("open_failed".into());
        }
        self.opened.borrow_mut().push((name.to_string(), activate));
        Ok(())
    }
    fn pointer(&self) -> Option<[f64; 2]> {
        *self.pointer.borrow()
    }
    fn frontmost(&self) -> Option<TargetBinding> {
        *self.frontmost.borrow()
    }
    fn app_name(&self, binding: TargetBinding) -> Option<String> {
        if *self.frontmost.borrow() == Some(binding) {
            self.frontmost_name.borrow().clone()
        } else {
            None
        }
    }
    fn target_at(&self, _point: [f64; 2]) -> Option<TargetBinding> {
        *self.at.borrow()
    }
}

/// A fake clipboard: what was written, a switch to refuse writes, and its
/// current contents (for save/restore around copy and Insert).
#[derive(Default)]
pub struct FakeClipboard {
    pub written: Rc<RefCell<Vec<Vec<u8>>>>,
    pub texts: Rc<RefCell<Vec<String>>>,
    pub fail: Rc<RefCell<bool>>,
    /// What the clipboard holds now: text or picture.
    pub current_text: Rc<RefCell<Option<String>>>,
    pub current_png: Rc<RefCell<Option<Vec<u8>>>>,
}

impl Clipboard for FakeClipboard {
    fn write_png(&mut self, png: &[u8]) -> Result<(), String> {
        if *self.fail.borrow() {
            return Err("clipboard: refused".into());
        }
        self.written.borrow_mut().push(png.to_vec());
        *self.current_png.borrow_mut() = Some(png.to_vec());
        *self.current_text.borrow_mut() = None;
        Ok(())
    }
    fn write_text(&mut self, text: &str) -> Result<(), String> {
        if *self.fail.borrow() {
            return Err("clipboard: refused".into());
        }
        self.texts.borrow_mut().push(text.to_string());
        *self.current_text.borrow_mut() = Some(text.to_string());
        *self.current_png.borrow_mut() = None;
        Ok(())
    }
    fn read_text(&mut self) -> Result<Option<String>, String> {
        if *self.fail.borrow() {
            return Err("clipboard: refused".into());
        }
        Ok(self.current_text.borrow().clone())
    }
    fn read_png(&mut self) -> Result<Option<Vec<u8>>, String> {
        if *self.fail.borrow() {
            return Err("clipboard: refused".into());
        }
        Ok(self.current_png.borrow().clone())
    }
}

/// A fake overlay: every frame shown (and the clock), and clicks to hand
/// back to the session.
#[derive(Default)]
pub struct FakeOverlay {
    pub views: Rc<RefCell<Vec<OverlayView>>>,
    pub events: Rc<RefCell<Vec<OverlayEvent>>>,
}

impl Overlay for FakeOverlay {
    fn show(&mut self, view: &OverlayView) -> Result<(), String> {
        self.views.borrow_mut().push(view.clone());
        Ok(())
    }
    fn poll(&mut self) -> Vec<OverlayEvent> {
        std::mem::take(&mut *self.events.borrow_mut())
    }
}

/// A fake speech engine: what it was configured with, every line it was
/// asked to read, and how many times it was silenced. It can speak.
#[derive(Default)]
pub struct FakeSpeech {
    /// The last `configure` call: (enabled, engine, voice).
    pub config: Rc<RefCell<(bool, String, String)>>,
    pub spoken: Rc<RefCell<Vec<String>>>,
    pub stops: Rc<RefCell<u32>>,
    /// Whether the client reports `voice.out` (`available`).
    pub available: Rc<RefCell<bool>>,
}

impl Speech for FakeSpeech {
    fn available(&self) -> bool {
        *self.available.borrow()
    }
    fn configure(&mut self, enabled: bool, engine: &str, voice: &str) {
        *self.config.borrow_mut() = (enabled, engine.to_string(), voice.to_string());
    }
    fn speak(&mut self, text: &str) {
        if !text.trim().is_empty() {
            self.spoken.borrow_mut().push(text.to_string());
        }
    }
    fn stop(&mut self) {
        *self.stops.borrow_mut() += 1;
    }
}

impl FakeSpeech {
    pub fn new() -> Self {
        FakeSpeech {
            available: Rc::new(RefCell::new(true)),
            ..Default::default()
        }
    }
}

/// A fake microphone: the devices it lists, the chunks it hands out, the
/// device each start opened with, and a switch to refuse `start`.
#[derive(Default)]
pub struct FakeAudioInput {
    /// Whether the client reports a microphone (`live` capability).
    pub available: Rc<RefCell<bool>>,
    pub devices: Rc<RefCell<Vec<String>>>,
    /// Chunks `poll` hands out.
    pub chunks: Rc<RefCell<VecDeque<Vec<u8>>>>,
    /// The device the last `start` opened with (None = the system default).
    pub started: Rc<RefCell<Option<Option<String>>>>,
    pub running: Rc<RefCell<bool>>,
    /// The error `start` returns instead of opening the microphone.
    pub fail: Rc<RefCell<Option<AudioStartError>>>,
    /// The error `poll` returns part way through capture.
    pub poll_fail: Rc<RefCell<Option<AudioStartError>>>,
    /// The last chunks `stop` hands back.
    pub tail: Rc<RefCell<Vec<Vec<u8>>>>,
}

impl FakeAudioInput {
    pub fn new() -> Self {
        FakeAudioInput {
            available: Rc::new(RefCell::new(true)),
            ..Default::default()
        }
    }
}

impl AudioInput for FakeAudioInput {
    fn available(&self) -> bool {
        *self.available.borrow()
    }
    fn devices(&self) -> Vec<String> {
        self.devices.borrow().clone()
    }
    fn start(&mut self, device: Option<&str>) -> Result<(), AudioStartError> {
        if let Some(e) = *self.fail.borrow() {
            return Err(e);
        }
        *self.started.borrow_mut() = Some(device.map(str::to_string));
        *self.running.borrow_mut() = true;
        Ok(())
    }
    fn poll(&mut self) -> Result<Vec<Vec<u8>>, AudioStartError> {
        if let Some(e) = *self.poll_fail.borrow() {
            return Err(e);
        }
        if let Some(e) = *self.fail.borrow() {
            return Err(e);
        }
        Ok(self.chunks.borrow_mut().drain(..).collect())
    }
    fn stop(&mut self) -> Vec<Vec<u8>> {
        *self.running.borrow_mut() = false;
        std::mem::take(&mut *self.tail.borrow_mut())
    }
    fn running(&self) -> bool {
        *self.running.borrow()
    }
}

/// A fake live voice player: every chunk written, every flush, and a switch
/// to refuse playback.
#[derive(Default)]
pub struct FakeAudioOutput {
    /// Whether the client reports live voice playback (`live` capability).
    pub available: Rc<RefCell<bool>>,
    pub played: Rc<RefCell<Vec<Vec<u8>>>>,
    pub stops: Rc<RefCell<u32>>,
    pub fail: Rc<RefCell<bool>>,
}

impl FakeAudioOutput {
    pub fn new() -> Self {
        FakeAudioOutput {
            available: Rc::new(RefCell::new(true)),
            ..Default::default()
        }
    }
}

impl AudioOutput for FakeAudioOutput {
    fn available(&self) -> bool {
        *self.available.borrow()
    }
    fn write(&mut self, pcm: &[u8]) -> Result<(), String> {
        if *self.fail.borrow() {
            return Err("audio output: refused".into());
        }
        if !pcm.is_empty() {
            self.played.borrow_mut().push(pcm.to_vec());
        }
        Ok(())
    }
    fn stop(&mut self) {
        *self.stops.borrow_mut() += 1;
    }
}

/// A fake local OCR engine: the lines it returns, whether it reports itself
/// available, every recognition (JPEG length, width, height), and a switch to
/// fail. It never sends anything anywhere.
#[derive(Default)]
pub struct FakeOcr {
    pub available: Rc<RefCell<bool>>,
    pub lines: Rc<RefCell<Vec<OcrLine>>>,
    /// (jpeg bytes, width, height) of every `recognize`.
    pub calls: Rc<RefCell<Vec<(usize, u32, u32)>>>,
    pub fail: Rc<RefCell<Option<String>>>,
}

impl FakeOcr {
    pub fn new() -> Self {
        FakeOcr {
            available: Rc::new(RefCell::new(true)),
            ..Default::default()
        }
    }
}

impl Ocr for FakeOcr {
    fn available(&self) -> bool {
        *self.available.borrow()
    }
    fn recognize(&mut self, jpeg: &[u8], width: u32, height: u32) -> Result<Vec<OcrLine>, String> {
        self.calls.borrow_mut().push((jpeg.len(), width, height));
        if let Some(e) = self.fail.borrow().clone() {
            return Err(e);
        }
        Ok(self.lines.borrow().clone())
    }
}

/// One `Markers::draw` call: JPEG length, width, height and the marks.
pub type MarkerDraw = (usize, u32, u32, Vec<(u32, [i64; 4])>);

/// A fake marker painter: every mark list drawn (image bytes, width, height,
/// marks), available on request. The JPEG is returned unchanged.
#[derive(Default)]
pub struct FakeMarkers {
    pub available: Rc<RefCell<bool>>,
    pub drawn: Rc<RefCell<Vec<MarkerDraw>>>,
}

impl FakeMarkers {
    pub fn new() -> Self {
        FakeMarkers {
            available: Rc::new(RefCell::new(true)),
            ..Default::default()
        }
    }
}

impl Markers for FakeMarkers {
    fn available(&self) -> bool {
        *self.available.borrow()
    }
    fn draw(&mut self, jpeg: &[u8], width: u32, height: u32, marks: &[(u32, [i64; 4])]) -> Result<Vec<u8>, String> {
        self.drawn
            .borrow_mut()
            .push((jpeg.len(), width, height, marks.to_vec()));
        Ok(jpeg.to_vec())
    }
}

/// Handles to inspect the fakes after they are boxed into `Backends`.
pub struct FakeHandles {
    pub grabs: Rc<RefCell<u32>>,
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub ax_reads: Rc<RefCell<Vec<TargetBinding>>>,
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub held: Rc<RefCell<Held>>,
    pub released: Rc<RefCell<Vec<Vec<String>>>>,
    pub fail_after: Rc<RefCell<Option<usize>>>,
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
    pub speed: Rc<RefCell<PointerSpeed>>,
    pub open_apps: Rc<RefCell<Vec<String>>>,
    pub open_folders: Rc<RefCell<Vec<String>>>,
    pub opened: Rc<RefCell<Vec<(String, bool)>>>,
    pub pointer: Rc<RefCell<Option<[f64; 2]>>>,
    pub frontmost: Rc<RefCell<Option<TargetBinding>>>,
    pub frontmost_name: Rc<RefCell<Option<String>>>,
    pub clipboard: Rc<RefCell<Vec<Vec<u8>>>>,
    pub clipboard_texts: Rc<RefCell<Vec<String>>>,
    pub clipboard_fail: Rc<RefCell<bool>>,
    pub clipboard_text: Rc<RefCell<Option<String>>>,
    pub clipboard_png: Rc<RefCell<Option<Vec<u8>>>>,
    pub select_all: Rc<RefCell<bool>>,
    pub replaced: Rc<RefCell<Vec<String>>>,
    pub replace_fail: Rc<RefCell<Option<String>>>,
    pub secure: Rc<RefCell<Vec<[f64; 4]>>>,
    pub secure_reads: Rc<RefCell<Vec<TargetBinding>>>,
    pub desktop_at: Rc<RefCell<Option<TargetBinding>>>,
    pub overlay_views: Rc<RefCell<Vec<OverlayView>>>,
    pub overlay_events: Rc<RefCell<Vec<OverlayEvent>>>,
    pub speech_config: Rc<RefCell<(bool, String, String)>>,
    pub speech_spoken: Rc<RefCell<Vec<String>>>,
    pub speech_stops: Rc<RefCell<u32>>,
    pub speech_available: Rc<RefCell<bool>>,
    pub audio_devices: Rc<RefCell<Vec<String>>>,
    pub audio_chunks: Rc<RefCell<VecDeque<Vec<u8>>>>,
    pub audio_started: Rc<RefCell<Option<Option<String>>>>,
    pub audio_running: Rc<RefCell<bool>>,
    pub audio_fail: Rc<RefCell<Option<AudioStartError>>>,
    pub audio_poll_fail: Rc<RefCell<Option<AudioStartError>>>,
    pub audio_tail: Rc<RefCell<Vec<Vec<u8>>>>,
    pub audio_available: Rc<RefCell<bool>>,
    pub audio_out_played: Rc<RefCell<Vec<Vec<u8>>>>,
    pub audio_out_stops: Rc<RefCell<u32>>,
    pub audio_out_fail: Rc<RefCell<bool>>,
    pub audio_out_available: Rc<RefCell<bool>>,
    pub ocr_available: Rc<RefCell<bool>>,
    pub ocr_lines: Rc<RefCell<Vec<OcrLine>>>,
    pub ocr_calls: Rc<RefCell<Vec<(usize, u32, u32)>>>,
    pub ocr_fail: Rc<RefCell<Option<String>>>,
    pub marker_available: Rc<RefCell<bool>>,
    pub marker_drawn: Rc<RefCell<Vec<MarkerDraw>>>,
}

/// Fake backends. `target` makes the fake capture report frames from that
/// app instance and lists one window for it; it is also alive in the probe.
pub fn backends(target: Option<TargetBinding>) -> (Backends, FakeHandles) {
    let mut capture = FakeCapture::new();
    let probe = FakeProbe::default();
    if let Some(t) = target {
        capture.owner = Some(t);
        capture.windows.push(WindowInfo {
            owner: t,
            rect: [100.0, 100.0, 800.0, 500.0],
            on_screen: true,
        });
        probe.alive.borrow_mut().insert(t.pid, t.start_time);
    }
    let ax = FakeAccessibility::default();
    let input = FakeInput::default();
    let desktop = FakeDesktop::default();
    let clipboard = FakeClipboard::default();
    let overlay = FakeOverlay::default();
    let speech = FakeSpeech::new();
    let audio = FakeAudioInput::new();
    let audio_out = FakeAudioOutput::new();
    let ocr = FakeOcr::new();
    let markers = FakeMarkers::new();
    let handles = FakeHandles {
        grabs: capture.grabs.clone(),
        tree: ax.tree.clone(),
        acted: ax.acted.clone(),
        ax_reads: ax.reads.clone(),
        posted: input.posted.clone(),
        held: input.held.clone(),
        released: input.released.clone(),
        fail_after: input.fail_after.clone(),
        alive: probe.alive.clone(),
        speed: input.speed.clone(),
        open_apps: desktop.apps.clone(),
        open_folders: desktop.folders.clone(),
        opened: desktop.opened.clone(),
        pointer: desktop.pointer.clone(),
        frontmost: desktop.frontmost.clone(),
        frontmost_name: desktop.frontmost_name.clone(),
        clipboard: clipboard.written.clone(),
        clipboard_texts: clipboard.texts.clone(),
        clipboard_fail: clipboard.fail.clone(),
        clipboard_text: clipboard.current_text.clone(),
        clipboard_png: clipboard.current_png.clone(),
        select_all: ax.select_all.clone(),
        replaced: ax.replaced.clone(),
        replace_fail: ax.replace_fail.clone(),
        secure: ax.secure.clone(),
        secure_reads: ax.secure_reads.clone(),
        desktop_at: desktop.at.clone(),
        overlay_views: overlay.views.clone(),
        overlay_events: overlay.events.clone(),
        speech_config: speech.config.clone(),
        speech_spoken: speech.spoken.clone(),
        speech_stops: speech.stops.clone(),
        speech_available: speech.available.clone(),
        audio_devices: audio.devices.clone(),
        audio_chunks: audio.chunks.clone(),
        audio_started: audio.started.clone(),
        audio_running: audio.running.clone(),
        audio_fail: audio.fail.clone(),
        audio_poll_fail: audio.poll_fail.clone(),
        audio_tail: audio.tail.clone(),
        audio_available: audio.available.clone(),
        audio_out_played: audio_out.played.clone(),
        audio_out_stops: audio_out.stops.clone(),
        audio_out_fail: audio_out.fail.clone(),
        audio_out_available: audio_out.available.clone(),
        ocr_available: ocr.available.clone(),
        ocr_lines: ocr.lines.clone(),
        ocr_calls: ocr.calls.clone(),
        ocr_fail: ocr.fail.clone(),
        marker_available: markers.available.clone(),
        marker_drawn: markers.drawn.clone(),
    };
    (
        Backends {
            capture: Box::new(capture),
            ax: Box::new(ax),
            ocr: Box::new(ocr),
            markers: Box::new(markers),
            input: Box::new(input),
            probe: Box::new(probe),
            desktop: Box::new(desktop),
            clipboard: Box::new(clipboard),
            overlay: Box::new(overlay),
            speech: Box::new(speech),
            audio: Box::new(audio),
            audio_out: Box::new(audio_out),
        },
        handles,
    )
}
