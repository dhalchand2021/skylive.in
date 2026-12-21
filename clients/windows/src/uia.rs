//! UI Automation elements to the core's normalized accessibility nodes. Pure:
//! the real backend reads these fields with IUIAutomation (cached properties,
//! a cache request scoped to the target's top-level windows) and hands them
//! here, so the mapping and the privacy rules are tested on any OS.

use freefall_client_core::backend::{AxAction, Focus};
use freefall_client_core::privacy::{AxNode, TargetBinding};
use freefall_client_core::protocol::AxElement;

/// UIA_*ControlTypeId values.
pub mod control {
    pub const BUTTON: i32 = 50000;
    pub const CHECK_BOX: i32 = 50002;
    pub const COMBO_BOX: i32 = 50003;
    pub const EDIT: i32 = 50004;
    pub const HYPERLINK: i32 = 50005;
    pub const IMAGE: i32 = 50006;
    pub const LIST_ITEM: i32 = 50007;
    pub const LIST: i32 = 50008;
    /// A menu: an open popup when it is a top-level window of its own (see
    /// `layer`), but WPF's menu bar and a web page's role=menu are menus too.
    pub const MENU: i32 = 50009;
    pub const MENU_ITEM: i32 = 50011;
    pub const RADIO_BUTTON: i32 = 50013;
    pub const SLIDER: i32 = 50015;
    pub const SPINNER: i32 = 50016;
    pub const TAB_ITEM: i32 = 50019;
    pub const TEXT: i32 = 50020;
    pub const TREE: i32 = 50023;
    pub const TREE_ITEM: i32 = 50024;
    pub const DATA_GRID: i32 = 50028;
    pub const DATA_ITEM: i32 = 50029;
    pub const DOCUMENT: i32 = 50030;
    pub const SPLIT_BUTTON: i32 = 50031;
    pub const WINDOW: i32 = 50032;
    pub const TABLE: i32 = 50036;
}

/// True for scrollable item containers that may hold thousands of off-screen
/// rows (e.g. a 4,000-row Win32 ListBox, ListView, TreeView, or DataGrid).
/// Filtering out `IsOffscreen == true` direct children on the UIA provider side
/// avoids marshaling tens of thousands of off-screen properties across COM.
pub fn is_scroll_item_container(control_type: i32) -> bool {
    matches!(
        control_type,
        control::LIST | control::TREE | control::DATA_GRID | control::TABLE
    )
}

/// A multi-line text box (a textarea, a notes or chat box): not an ordinary
/// one-line field, so the brain's fast path never skips its safety check
/// (src/freefall/safety/gate.py FAST_INPUT_ROLES, as AXTextArea on the Mac).
pub const TEXTAREA: &str = "textarea";

/// Above this height (at 96 DPI) an Edit is treated as multi-line. UIA has no
/// multi-line property, and browsers and UWP apps have no Win32 edit style to
/// read; a one-line field taller than this only loses the fast path.
pub const ONE_LINE_MAX_HEIGHT: f64 = 48.0;

/// Is this Edit multi-line? `native_multiline`: a classic Win32 edit with
/// ES_MULTILINE. `height`: its BoundingRectangle height in pixels; `dpi`:
/// its window's DPI.
pub fn looks_multiline(native_multiline: bool, height: i64, dpi: u32) -> bool {
    let scale = if dpi == 0 { 1.0 } else { dpi as f64 / 96.0 };
    native_multiline || height as f64 > ONE_LINE_MAX_HEIGHT * scale
}

/// The role of one element: as `role`, but a multi-line Edit is a textarea.
pub fn element_role(e: &UiaElement) -> &'static str {
    if e.control_type == control::EDIT && e.multiline {
        TEXTAREA
    } else {
        role(e.control_type)
    }
}

pub fn role(control_type: i32) -> &'static str {
    use control::*;
    match control_type {
        BUTTON | SPLIT_BUTTON => "button",
        EDIT => "field",
        DOCUMENT => "document", // a whole page or document: not a text field for the focus floor
        HYPERLINK => "link",
        TAB_ITEM => "tab",
        MENU_ITEM => "menuitem",
        DATA_ITEM => "cell",
        LIST_ITEM | TREE_ITEM => "row",
        CHECK_BOX => "checkbox",
        RADIO_BUTTON => "radio",
        COMBO_BOX => "combobox",
        SLIDER | SPINNER => "slider",
        TEXT => "text",
        IMAGE => "image",
        WINDOW => "window",
        _ => "group",
    }
}

/// The layer an element opens on top of the app, for itself and everything
/// under it. The element table lists what is in it first, so a covered
/// control with the same name behind it is not taken for it.
/// - "menu": a menu that is a top-level window of its own, as an open popup
///   is (a context menu, a menu bar's drop-down). A menu inside a window is
///   never marked: it can be always on screen (WPF's menu bar, a web page's
///   role=menu).
/// - "dialog": a window that is modal (WindowPattern.IsModal: a message box,
///   a "Save changes?" prompt, a file dialog), unless it is a top-level
///   window with no owner window. That one is the app's own window (the main
///   window of a dialog-based app), not something open on top of it.
pub fn layer(e: &UiaElement) -> Option<&'static str> {
    match e.control_type {
        control::MENU if e.top_level => Some("menu"),
        control::WINDOW if e.is_modal && (e.owned || !e.top_level) => Some("dialog"),
        _ => None,
    }
}

/// True when a descendant inside `current_root` is itself another top-level
/// window already being read in `all_roots`. Win32 UIA exposes an owned
/// top-level dialog (#32770) both as its own top-level root and again as a
/// child of its owner window; skipping the nested copy keeps every dialog
/// control listed once.
pub fn is_duplicate_root(native_hwnd: isize, current_root: isize, all_roots: &[isize]) -> bool {
    native_hwnd != 0 && native_hwnd != current_root && all_roots.contains(&native_hwnd)
}

/// UIA_*PropertyId values the backend's one cache request holds. The value
/// (ValuePattern.Value) is deliberately not cached: it is read afterwards for
/// text fields only, and never for a password field or anything under it.
pub mod property {
    pub const BOUNDING_RECTANGLE: i32 = 30001;
    pub const PROCESS_ID: i32 = 30002;
    pub const CONTROL_TYPE: i32 = 30003;
    pub const NAME: i32 = 30005;
    pub const IS_ENABLED: i32 = 30010;
    pub const AUTOMATION_ID: i32 = 30011;
    pub const HELP_TEXT: i32 = 30013;
    pub const IS_PASSWORD: i32 = 30019;

    /// UIA_NativeWindowHandlePropertyId: a classic edit's style says if it is multi-line.
    pub const NATIVE_WINDOW_HANDLE: i32 = 30020;
    pub const IS_OFFSCREEN: i32 = 30022;
    /// WindowPattern.IsModal; false for anything that is not a window.
    pub const WINDOW_IS_MODAL: i32 = 30077;
    /// UIA_IsDialogPropertyId (Windows 10+); used for `ax_focus` dialog detection.
    pub const IS_DIALOG: i32 = 30174;
    pub const CACHED: [i32; 11] = [
        BOUNDING_RECTANGLE,
        PROCESS_ID,
        CONTROL_TYPE,
        NAME,
        IS_ENABLED,
        AUTOMATION_ID,
        HELP_TEXT,
        IS_PASSWORD,
        NATIVE_WINDOW_HANDLE,
        IS_OFFSCREEN,
        WINDOW_IS_MODAL,
    ];
}

/// Longest field value put in an element table.
pub const MAX_VALUE_CHARS: usize = 200;

/// Is the value of this element read for the table? Text fields and combo
/// boxes only, never a password field, never anything under one.
pub fn reads_value(control_type: i32, is_password: bool, under_password: bool) -> bool {
    !is_password && !under_password && matches!(control_type, control::EDIT | control::COMBO_BOX)
}

/// A field value as the table holds it: at most MAX_VALUE_CHARS characters.
pub fn clip_value(v: &str) -> String {
    v.chars().take(MAX_VALUE_CHARS).collect()
}

/// The control patterns an element supports, asked at act time.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Patterns {
    pub invoke: bool,
    pub toggle: bool,
    pub selection_item: bool,
    pub expand_collapse: bool,
    pub value: bool,
    /// LegacyIAccessiblePattern: classic Win32 controls that offer none of
    /// the patterns above still have a default action (from public #75).
    pub default_action: bool,
}

/// The UIA properties the backend caches for each element.
#[derive(Debug, Clone, Default)]
pub struct UiaElement {
    /// Index of the live IUIAutomationElement in the backend's store.
    pub handle: usize,
    pub patterns: Patterns,
    pub control_type: i32,
    pub name: String,
    pub automation_id: String,
    pub help_text: String,
    /// ValuePattern.Value; never read for password fields.
    pub value: Option<String>,
    pub is_enabled: bool,
    /// UIA_IsPasswordPropertyId.
    pub is_password: bool,
    /// An Edit that takes several lines (`looks_multiline`).
    pub multiline: bool,
    /// UIA_WindowIsModalPropertyId (WindowPattern.IsModal).
    pub is_modal: bool,
    /// Set by the backend on each top-level window it reads.
    pub top_level: bool,
    /// A top-level window with an owner window (GW_OWNER): a message box or
    /// dialog of another window.
    pub owned: bool,
    pub process_id: u32,
    /// BoundingRectangle mapped to frame pixels by the backend.
    pub rect: [i64; 4],
    pub children: Vec<UiaElement>,
}

/// Bounds of one read, so a huge app cannot stall the session: it ends once
/// MAX_NODES elements are kept, or MAX_SEEN were looked at (kept or not).
pub const MAX_NODES: usize = 3000;
pub const MAX_SEEN: usize = 60_000;
pub const MAX_DEPTH: usize = 40;

/// What one read has used of its bounds, over all of the target's windows.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Budget {
    pub kept: usize,
    pub seen: usize,
}

impl Budget {
    fn spent(&self) -> bool {
        self.kept >= MAX_NODES || self.seen >= MAX_SEEN
    }
}

/// One element of a window's cached subtree as the read walks it: the
/// backend's IUIAutomationElement.
pub trait Cached: Sized {
    /// UIA_IsOffscreenPropertyId: scrolled or collapsed out of view. None
    /// when it cannot be read.
    fn is_offscreen(&self) -> Option<bool>;
    /// UIA_IsPasswordPropertyId; unknown is a secret.
    fn is_password(&self) -> bool;
    /// BoundingRectangle as `[left, top, width, height]` in screen pixels.
    fn rect(&self) -> [i64; 4];
    fn children(&self) -> impl Iterator<Item = Self>;
}

/// Is an element its provider calls offscreen in view all the same, going by
/// its box? It is when the box is more than a line and centred in `view`:
/// what shows of the elements in view above it (None: nothing bounds it).
fn shown(rect: [i64; 4], view: Option<[i64; 4]>) -> bool {
    let (cx, cy) = (rect[0] + rect[2] / 2, rect[1] + rect[3] / 2);
    rect[2] > 1 && rect[3] > 1 && view.is_none_or(|v| cx >= v[0] && cy >= v[1] && cx < v[0] + v[2] && cy < v[1] + v[3])
}

/// `view` for what is under an element in view: the part of it the element's
/// box covers. A box with no area bounds nothing, and a box apart from
/// `view` (a menu opened beside its item) is in view by itself.
fn narrow(view: Option<[i64; 4]>, rect: [i64; 4]) -> Option<[i64; 4]> {
    if rect[2] <= 0 || rect[3] <= 0 {
        return view;
    }
    let Some(v) = view else { return Some(rect) };
    let (left, top) = (v[0].max(rect[0]), v[1].max(rect[1]));
    let (right, bottom) = (
        (v[0] + v[2]).min(rect[0] + rect[2]),
        (v[1] + v[3]).min(rect[1] + rect[3]),
    );
    Some(if right > left && bottom > top {
        [left, top, right - left, bottom - top]
    } else {
        rect
    })
}

/// A window's cached subtree to the pure structs. `read` reads one element
/// (told whether it is under a password field); its children are set here.
/// The root is read with `view` None.
///
/// An element scrolled or collapsed out of view is not kept: it would be
/// listed where it is not shown, and a long list scrolled to its end would
/// use up the read before its visible rows. It is out of view when UI
/// Automation calls it offscreen and its box bears that out (`shown`). A
/// provider also calls an element offscreen that has no size of its own and
/// is given the box of what holds it (Chromium: the hidden checkbox of a
/// drawn switch): that one is read as before.
///
/// An element out of view is looked at all the same, and kept when something
/// under it is in view (a page section scrolled away that holds a pinned
/// bar). A window's root is always kept, and an element that cannot say
/// whether it is offscreen is read as before.
pub fn read_subtree<E: Cached>(
    e: &E,
    under_password: bool,
    depth: usize,
    view: Option<[i64; 4]>,
    budget: &mut Budget,
    read: &mut dyn FnMut(&E, bool) -> UiaElement,
) -> Option<UiaElement> {
    budget.seen += 1;
    let rect = e.rect();
    let in_view = depth == 0 || e.is_offscreen() != Some(true) || shown(rect, view);
    // A visible descendant needs its ancestors too. Reserve this slot
    // before walking the children and return it if the branch is dropped.
    budget.kept += 1;
    let mut children = Vec::new();
    if depth < MAX_DEPTH && !budget.spent() {
        let under = under_password || e.is_password();
        let view = if in_view { narrow(view, rect) } else { view };
        for c in e.children() {
            if budget.spent() {
                break;
            }
            children.extend(read_subtree(&c, under, depth + 1, view, budget, read));
        }
    }
    if !in_view && children.is_empty() {
        budget.kept -= 1;
        return None;
    }
    let mut out = read(e, under_password);
    out.children = children;
    Some(out)
}

fn non_empty(s: &str) -> Option<String> {
    (!s.trim().is_empty()).then(|| s.to_string())
}

/// `start_time` answers the start time of a pid (GetProcessTimes), so each
/// node carries the app instance it belongs to and the core can drop nodes
/// of any other process.
pub fn to_ax(e: &UiaElement, start_time: &dyn Fn(u32) -> Option<u64>) -> AxNode {
    AxNode {
        role: element_role(e).to_string(),
        title: non_empty(&e.name),
        label: non_empty(&e.help_text),
        placeholder: None,
        id: non_empty(&e.automation_id),
        value: if e.is_password { None } else { e.value.clone() },
        enabled: e.is_enabled,
        secure: e.is_password,
        owner: start_time(e.process_id).map(|start_time| TargetBinding {
            pid: e.process_id,
            start_time,
        }),
        rect: e.rect,
        layer: layer(e).map(str::to_string),
        children: if e.is_password {
            Vec::new()
        } else {
            e.children.iter().map(|c| to_ax(c, start_time)).collect()
        },
    }
}

/// A BoundingRectangle (`[left, top, width, height]` in screen pixels) to
/// pixels of the frame that shows `region` (global points; on Windows the
/// client is per-monitor DPI aware, so points are physical pixels) at `frame`.
pub fn frame_rect(screen: [f64; 4], region: [f64; 4], frame: [u32; 2]) -> [i64; 4] {
    let sx = frame[0] as f64 / region[2];
    let sy = frame[1] as f64 / region[3];
    [
        ((screen[0] - region[0]) * sx).round() as i64,
        ((screen[1] - region[1]) * sy).round() as i64,
        (screen[2] * sx).round() as i64,
        (screen[3] * sy).round() as i64,
    ]
}

/// The live element the session picked from the table: walked with the same
/// rules as the table (other processes and password subtrees skipped), same
/// role and names, rect within a pixel. None when it is gone.
pub fn locate<'a>(
    roots: &'a [UiaElement],
    el: &AxElement,
    start_time: &dyn Fn(u32) -> Option<u64>,
    target: TargetBinding,
) -> Option<&'a UiaElement> {
    fn walk<'a>(
        e: &'a UiaElement,
        el: &AxElement,
        start_time: &dyn Fn(u32) -> Option<u64>,
        target: TargetBinding,
    ) -> Option<&'a UiaElement> {
        if e.is_password || start_time(e.process_id) != Some(target.start_time) || e.process_id != target.pid {
            return None;
        }
        let n = to_ax(
            &UiaElement {
                children: Vec::new(),
                ..e.clone()
            },
            start_time,
        );
        let close = |a: i64, b: i64| (a - b).abs() <= 1;
        if n.role == el.role
            && (n.title.as_ref(), n.label.as_ref(), n.id.as_ref())
                == (el.title.as_ref(), el.label.as_ref(), el.id.as_ref())
            && close(n.rect[0], el.x)
            && close(n.rect[1], el.y)
            && close(n.rect[2], el.w)
            && close(n.rect[3], el.h)
        {
            return Some(e);
        }
        e.children.iter().find_map(|c| walk(c, el, start_time, target))
    }
    roots.iter().find_map(|r| walk(r, el, start_time, target))
}

/// What the backend does through UI Automation for one action.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum UiaAct {
    Invoke,
    Toggle,
    Select,
    Expand,
    /// LegacyIAccessiblePattern.DoDefaultAction: the last press fallback.
    DefaultAction,
    Focus,
    /// ValuePattern.SetValue with the whole new value.
    SetValue(String),
}

impl UiaAct {
    /// `observed.via` for the result.
    pub fn via(&self) -> &'static str {
        match self {
            UiaAct::Invoke | UiaAct::Toggle | UiaAct::Select | UiaAct::Expand | UiaAct::DefaultAction => "ax-press",
            UiaAct::Focus => "ax-focus",
            UiaAct::SetValue(_) => "ax-value",
        }
    }
}

/// Pick the pattern for an action, without the pointer. `current` is the
/// field's ValuePattern.Value read just before (never for a password field);
/// typed text is appended to it. `background` is the session mode: in
/// Background mode the client must not steal foreground focus (#747), so
/// actions whose whole point is focusing are refused with a recoverable
/// `background_focus` error the planner can work around (invoke by
/// coordinate, or switch modes). Invoke/SetValue still run: refusing
/// them would break background element work entirely, and whether the
/// target window incidentally activates is the app's doing, reported
/// honestly in the issue thread for the maintainer's call.
pub fn plan_act(e: &UiaElement, action: &AxAction, current: Option<&str>, background: bool) -> Result<UiaAct, String> {
    if e.is_password {
        return Err("bad_command: secure text fields are never read or typed by element".into());
    }
    let p = e.patterns;
    let field = matches!(element_role(e), "field" | "textarea" | "combobox" | "document");
    let planned = match action {
        AxAction::Focus => UiaAct::Focus,
        AxAction::Press if p.invoke => UiaAct::Invoke,
        AxAction::Press if p.toggle => UiaAct::Toggle,
        AxAction::Press if p.selection_item => UiaAct::Select,
        AxAction::Press if p.expand_collapse => UiaAct::Expand,
        // "press #N" on a text field focuses it (the planner prompt says so).
        AxAction::Press if field => UiaAct::Focus,
        // Only when no modern pattern is there: one action, chosen here, never a try-and-fall-through.
        AxAction::Press if p.default_action => UiaAct::DefaultAction,
        AxAction::Press => return Err("bad_command: element has no press action".into()),
        AxAction::Insert(text) if p.value => {
            let current = current.ok_or("bad_command: could not read the current field value")?;
            UiaAct::SetValue(format!("{current}{text}"))
        }
        AxAction::Insert(_) => return Err("bad_command: element takes no text".into()),
    };
    // Background refuses only what resolves to Focus (#753): a combobox with
    // ExpandCollapse still expands, a field press that would focus does not.
    if background && planned == UiaAct::Focus {
        return Err(
            "background_focus: focusing would steal the foreground in Background mode; use coordinates or Drive mode"
                .into(),
        );
    }
    Ok(planned)
}

/// Why a frame is held (not sent): see `focused_secure`.
pub const HOLD_UNKNOWN: &str = "the focused element may be a password field and could not be checked";
pub const HOLD_NO_BOUNDS: &str = "the focused password field has no bounds";
/// Password fields blacked out per scan, and how long a successful scan is reused.
pub const SECURE_SCAN_LIMIT: usize = 32;
pub const SECURE_SCAN_TTL_MS: u64 = 1000;

/// What the backend read of the focused element. Never a value.
#[derive(Debug, Clone, Default)]
pub struct FocusedRead {
    /// IsPassword; None when the read failed.
    pub is_password: Option<bool>,
    /// Its bounds in screen pixels; None when the read failed.
    pub rect: Option<[f64; 4]>,
}

/// A rect that can be blacked out: finite, with an area.
pub fn maskable(r: [f64; 4]) -> bool {
    r.iter().all(|v| v.is_finite()) && r[2] > 0.0 && r[3] > 0.0
}

/// The focused element fails closed, as on macOS (SecureFieldMask): Ok(Some)
/// is a password field to black out, Ok(None) is not a password field, and
/// Err holds the frame. `read` is None when UI Automation gave no focused
/// element at all.
pub fn focused_secure(read: Option<&FocusedRead>) -> Result<Option<[f64; 4]>, &'static str> {
    match read.ok_or(HOLD_UNKNOWN)?.is_password.ok_or(HOLD_UNKNOWN)? {
        false => Ok(None),
        true => read
            .and_then(|r| r.rect)
            .filter(|r| maskable(*r))
            .map(Some)
            .ok_or(HOLD_NO_BOUNDS),
    }
}

/// Per-window result of scanning on-screen password fields.
#[derive(Debug, Clone)]
pub struct WindowSecureScan {
    /// Window bounds in screen pixels, used to fail closed if `fields` is `Err`.
    pub window_rect: Option<[f64; 4]>,
    /// Maskable password field bounds found in this window, or `Err(())` if UIA failed.
    pub fields: Result<Vec<[f64; 4]>, ()>,
}

/// Merge per-window UIA password-field scan results up to `SECURE_SCAN_LIMIT`.
/// Returns `(rects, cacheable)`: an unreadable/timed-out window fails closed
/// by blacking out its whole maskable rect for this frame (even if earlier
/// windows already hit `SECURE_SCAN_LIMIT`) and marks the scan non-cacheable
/// so the next frame retries UIA.
pub fn collect_secure_rects(scans: &[WindowSecureScan]) -> (Vec<[f64; 4]>, bool) {
    let mut rects = Vec::new();
    let mut cacheable = true;
    for scan in scans {
        match &scan.fields {
            Ok(found) => {
                for &r in found {
                    if rects.len() >= SECURE_SCAN_LIMIT {
                        break;
                    }
                    if maskable(r) {
                        rects.push(r);
                    }
                }
            }
            Err(()) => {
                cacheable = false;
                if let Some(wr) = scan.window_rect.filter(|r| maskable(*r)) {
                    rects.push(wr);
                }
            }
        }
    }
    (rects, cacheable)
}

/// Classic Win32 dialog box window class.
pub const DIALOG_CLASS: &str = "#32770";
/// UIA_IsTextPatternAvailablePropertyId.
pub const IS_TEXT_PATTERN_AVAILABLE: i32 = 30040;
/// Limits of a focus report, as on macOS (ElementContext.swift).
pub const NAME_LIMIT: usize = 120;
pub const DIALOG_LIMIT: usize = 200;
pub const DIALOG_NODES: usize = 80;
/// How far up from the focused element the backend walks.
pub const FOCUS_DEPTH: usize = 12;

/// The focused element, or one element above it, as the backend read it
/// live. Never a value.
#[derive(Debug, Clone, Default)]
pub struct FocusNode {
    pub control_type: i32,
    pub name: String,
    pub help_text: String,
    pub class_name: String,
    pub is_password: bool,
    /// UIA_IsDialogPropertyId.
    pub is_dialog: bool,
    /// UIA_IsTextPatternAvailablePropertyId: the element holds text a
    /// caret moves through, whatever its control type says.
    pub has_text_pattern: bool,
}

/// The dialog around the focused element: the nearest window above it that
/// says it is a dialog or is a classic dialog box. `ancestors` is nearest
/// first. A titled pane or group is not one (a settings page titled
/// "Notifications for sent mail" must not make every switch in it ask).
pub fn dialog_around(ancestors: &[FocusNode]) -> Option<usize> {
    ancestors
        .iter()
        .position(|a| a.control_type == control::WINDOW && (a.is_dialog || a.class_name == DIALOG_CLASS))
}

fn one_line(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// A dialog's title and the text in it, each once, as one line of at most
/// DIALOG_LIMIT characters: "Delete report 12? This cannot be undone."
pub fn dialog_text(title: &str, texts: &[String]) -> String {
    let mut parts: Vec<String> = Vec::new();
    for t in std::iter::once(title).chain(texts.iter().map(String::as_str)) {
        let t = one_line(t);
        if !t.is_empty() && !parts.contains(&t) {
            parts.push(t);
        }
    }
    parts.join(" ").chars().take(DIALOG_LIMIT).collect()
}

/// `client.state` `ax_focus` for the focused element: what Space or Return
/// would press, for the brain's safety gate. The same rules as the macOS
/// client (AXSearch.focus):
/// - role: the table's role, "securefield" for a password field, and
///   "document" for a focused Text control with a TextPattern. A Text
///   control is a label in the table, but one that takes the keyboard
///   focus and has a TextPattern is a text area: Windows Terminal's
///   is one, and Return in it runs a command. macOS reports a
///   terminal as a text area, which the gate asks about;
/// - title: its name, else its help text, else the name of the nearest named
///   element above it that is not a window;
/// - context: the title and text of the dialog around it (`dialog_around`,
///   whose texts the backend read into `dialog_texts`), else "".
pub fn focus_report(focused: &FocusNode, ancestors: &[FocusNode], dialog_texts: &[String]) -> Focus {
    let title = [&focused.name, &focused.help_text]
        .into_iter()
        .chain(
            ancestors
                .iter()
                .filter(|a| a.control_type != control::WINDOW)
                .map(|a| &a.name),
        )
        .find(|n| !n.trim().is_empty())
        .map(|n| n.chars().take(NAME_LIMIT).collect::<String>())
        .unwrap_or_default();
    Focus {
        role: if focused.is_password {
            "securefield".into()
        } else if focused.control_type == control::TEXT && focused.has_text_pattern {
            "document".into()
        } else {
            role(focused.control_type).into()
        },
        title,
        context: dialog_around(ancestors)
            .map(|i| dialog_text(&ancestors[i].name, dialog_texts))
            .unwrap_or_default(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use freefall_client_core::privacy::element_table;

    fn focus_node(control_type: i32, name: &str) -> FocusNode {
        FocusNode {
            control_type,
            name: name.into(),
            ..Default::default()
        }
    }

    #[test]
    fn background_refuses_only_plans_that_resolve_to_focus() {
        // #747 / #753: in Background, only a plan that resolves to Focus is refused.
        // A combobox with ExpandCollapse still expands; a field press that
        // would focus is refused; Invoke/SetValue still run.
        let (window, _) = fixture();
        let [pw, field, button] = [&window.children[0], &window.children[1], &window.children[2]];
        assert!(
            plan_act(button, &AxAction::Focus, None, true).is_err(),
            "explicit Focus refused"
        );
        assert_eq!(plan_act(button, &AxAction::Press, None, true).unwrap(), UiaAct::Invoke);
        assert!(
            plan_act(field, &AxAction::Press, None, true).is_err(),
            "field press would focus: refused"
        );
        let insert = AxAction::Insert("lo".into());
        assert_eq!(
            plan_act(field, &insert, Some("hel"), true).unwrap(),
            UiaAct::SetValue("hello".into())
        );
        let mut combo = UiaElement {
            control_type: control::COMBO_BOX,
            ..Default::default()
        };
        combo.patterns.expand_collapse = true;
        assert_eq!(plan_act(&combo, &AxAction::Press, None, true).unwrap(), UiaAct::Expand);
        let _ = pw;
    }

    #[test]
    fn focus_report_names_the_element_and_the_dialog_around_it() {
        let dialog = FocusNode {
            is_dialog: true,
            ..focus_node(control::WINDOW, "Notepad")
        };
        let above = [
            focus_node(0, ""),
            dialog,
            focus_node(control::WINDOW, "notes.txt - Notepad"),
        ];
        let texts = ["Do you want to save\n changes?".to_string(), "Notepad".to_string()];
        let f = focus_report(&focus_node(control::BUTTON, "Don't save"), &above, &texts);
        assert_eq!(
            (f.role.as_str(), f.title.as_str(), f.context.as_str()),
            ("button", "Don't save", "Notepad Do you want to save changes?")
        );
    }

    #[test]
    fn focus_report_without_a_dialog_has_no_context() {
        // The app's own window and a titled pane are not dialogs.
        let above = [
            focus_node(0, "Notifications for sent mail"),
            focus_node(control::WINDOW, "Settings"),
        ];
        let f = focus_report(&focus_node(control::CHECK_BOX, "Play a sound"), &above, &[]);
        assert_eq!((f.title.as_str(), f.context.as_str()), ("Play a sound", ""));
        assert_eq!(dialog_around(&above), None);
    }

    #[test]
    fn a_classic_dialog_box_is_a_dialog_by_its_class() {
        let boxed = FocusNode {
            class_name: DIALOG_CLASS.into(),
            ..focus_node(control::WINDOW, "Confirm delete")
        };
        let f = focus_report(
            &focus_node(control::BUTTON, "Yes"),
            &[boxed],
            &["Delete 3 files?".into()],
        );
        assert_eq!(f.context, "Confirm delete Delete 3 files?");
    }

    #[test]
    fn an_unnamed_focus_takes_help_text_then_the_nearest_named_parent_never_a_window() {
        let help = FocusNode {
            help_text: "Search the web".into(),
            ..focus_node(control::EDIT, " ")
        };
        assert_eq!(focus_report(&help, &[], &[]).title, "Search the web");
        let above = [
            focus_node(0, ""),
            focus_node(0, "Address bar"),
            focus_node(control::WINDOW, "Browser"),
        ];
        assert_eq!(
            focus_report(&focus_node(control::EDIT, ""), &above, &[]).title,
            "Address bar"
        );
        let window_only = [focus_node(control::WINDOW, "Browser")];
        assert_eq!(
            focus_report(&focus_node(control::EDIT, ""), &window_only, &[]).title,
            ""
        );
    }

    #[test]
    fn a_password_field_is_reported_as_secure_and_long_text_is_cut() {
        let secret = FocusNode {
            is_password: true,
            ..focus_node(control::EDIT, "Password")
        };
        assert_eq!(focus_report(&secret, &[], &[]).role, "securefield");
        let long = "x".repeat(500);
        assert_eq!(
            focus_report(&focus_node(control::BUTTON, &long), &[], &[]).title.len(),
            NAME_LIMIT
        );
        assert_eq!(dialog_text(&long, &[]).len(), DIALOG_LIMIT);
    }

    #[test]
    fn a_focused_text_control_with_a_text_pattern_is_a_document() {
        // Windows Terminal's text area: control type Text, TextPattern.
        let terminal = FocusNode {
            has_text_pattern: true,
            ..focus_node(control::TEXT, "PowerShell")
        };
        assert_eq!(focus_report(&terminal, &[], &[]).role, "document");
        // A plain label that somehow has the focus stays a label, and the
        // pattern changes no other control's role.
        assert_eq!(focus_report(&focus_node(control::TEXT, "Ready"), &[], &[]).role, "text");
        let button = FocusNode {
            has_text_pattern: true,
            ..focus_node(control::BUTTON, "Send")
        };
        assert_eq!(focus_report(&button, &[], &[]).role, "button");
        // A password field is secret whatever else it is.
        let secret = FocusNode {
            has_text_pattern: true,
            is_password: true,
            ..focus_node(control::TEXT, "PIN")
        };
        assert_eq!(focus_report(&secret, &[], &[]).role, "securefield");
    }

    #[test]
    fn the_focused_password_field_is_masked_or_the_frame_is_held() {
        let read = |is_password, rect| FocusedRead { is_password, rect };
        let r = [10.0, 20.0, 200.0, 24.0];
        assert_eq!(focused_secure(Some(&read(Some(true), Some(r)))), Ok(Some(r)));
        assert_eq!(focused_secure(Some(&read(Some(false), None))), Ok(None));
        // No focused element, or it cannot say whether it is a password field.
        assert_eq!(focused_secure(None), Err(HOLD_UNKNOWN));
        assert_eq!(focused_secure(Some(&read(None, Some(r)))), Err(HOLD_UNKNOWN));
        // A password field that cannot be placed.
        for bad in [None, Some([0.0, 0.0, 0.0, 24.0]), Some([f64::NAN, 0.0, 5.0, 5.0])] {
            assert_eq!(focused_secure(Some(&read(Some(true), bad))), Err(HOLD_NO_BOUNDS));
        }
    }

    #[test]
    fn collect_secure_rects_caps_fields_and_fails_closed_on_unreadable_windows() {
        let ok_field = [10.0, 20.0, 120.0, 24.0];
        let invalid_field = [0.0, 0.0, 0.0, 10.0];
        let win_rect = [100.0, 100.0, 800.0, 600.0];
        let scan = |window_rect, fields| WindowSecureScan { window_rect, fields };

        // Normal scan filters non-maskable rects and is cacheable.
        let (rects, cacheable) = collect_secure_rects(&[scan(Some(win_rect), Ok(vec![ok_field, invalid_field]))]);
        assert_eq!(rects, vec![ok_field]);
        assert!(cacheable);

        // Unreadable window fails closed with its whole rect and disables caching,
        // even after earlier windows already reached SECURE_SCAN_LIMIT.
        let many: Vec<[f64; 4]> = (0..SECURE_SCAN_LIMIT + 5)
            .map(|i| [i as f64, 0.0, 10.0, 10.0])
            .collect();
        let (rects, cacheable) = collect_secure_rects(&[
            scan(Some([0.0, 0.0, 50.0, 50.0]), Ok(many)),
            scan(Some(win_rect), Err(())),
        ]);
        assert_eq!(rects.len(), SECURE_SCAN_LIMIT + 1);
        assert_eq!(rects.last().copied(), Some(win_rect));
        assert!(!cacheable);

        // Unreadable window without a usable rect still marks non-cacheable.
        let (rects, cacheable) = collect_secure_rects(&[scan(None, Err(()))]);
        assert!(rects.is_empty());
        assert!(!cacheable);
    }

    #[test]
    fn a_document_is_not_a_text_field() {
        // The brain treats "field" as a text field that keeps focus; a
        // Document is a whole web page or document.
        assert_eq!(role(control::DOCUMENT), "document");
        assert_eq!(role(control::EDIT), "field");
    }

    #[test]
    fn a_multi_line_edit_is_a_textarea() {
        let edit = |multiline| UiaElement {
            control_type: control::EDIT,
            multiline,
            ..Default::default()
        };
        assert_eq!(element_role(&edit(false)), "field");
        assert_eq!(element_role(&edit(true)), "textarea");
        // Only an Edit: a tall button stays a button.
        let tall_button = UiaElement {
            control_type: control::BUTTON,
            multiline: true,
            ..Default::default()
        };
        assert_eq!(element_role(&tall_button), "button");
        // ES_MULTILINE, or taller than about two lines at the window's DPI.
        assert!(looks_multiline(true, 20, 96));
        assert!(!looks_multiline(false, 30, 96));
        assert!(!looks_multiline(false, 48, 96));
        assert!(looks_multiline(false, 80, 96));
        assert!(!looks_multiline(false, 80, 192)); // 40 px at 200 %
        assert!(looks_multiline(false, 120, 192));
        assert!(!looks_multiline(false, 30, 0));
        // A textarea is still focused, not clicked, by "press #N".
        assert_eq!(plan_act(&edit(true), &AxAction::Press, None, false), Ok(UiaAct::Focus));
    }

    #[test]
    fn maps_controls_and_never_lists_password_fields_or_other_processes() {
        let me = TargetBinding {
            pid: 10,
            start_time: 99,
        };
        let el = |control_type, name: &str, pid, rect| UiaElement {
            control_type,
            name: name.into(),
            is_enabled: true,
            process_id: pid,
            rect,
            ..Default::default()
        };
        let mut pw = el(control::EDIT, "Password", 10, [0, 40, 100, 20]);
        pw.is_password = true;
        pw.value = Some("hunter2".into());
        let mut window = el(control::WINDOW, "Sign in", 10, [0, 0, 400, 300]);
        window.children = vec![
            el(control::EDIT, "User", 10, [0, 10, 100, 20]),
            pw,
            el(control::BUTTON, "OK", 10, [0, 80, 50, 20]),
            el(control::BUTTON, "Injected", 11, [0, 120, 50, 20]),
        ];
        let start = |pid: u32| Some(if pid == 10 { 99 } else { 1 });
        let node = to_ax(&window, &start);
        assert_eq!(node.children[1].value, None);
        let (table, _) = element_table(&[node], me, [400, 300]);
        let names: Vec<_> = table
            .iter()
            .map(|e| (e.role.as_str(), e.title.clone().unwrap()))
            .collect();
        assert_eq!(names, vec![("field", "User".to_string()), ("button", "OK".to_string())]);
        assert_eq!(role(control::SPLIT_BUTTON), "button");
        assert_eq!(role(12345), "group");
    }

    #[test]
    fn an_open_modal_window_or_menu_is_listed_first_and_marked() {
        let me = TargetBinding {
            pid: 10,
            start_time: 99,
        };
        let start = |pid: u32| (pid == 10).then_some(99);
        let el = |control_type, name: &str, rect, children| UiaElement {
            control_type,
            name: name.into(),
            is_enabled: true,
            process_id: 10,
            rect,
            children,
            ..Default::default()
        };
        let toolbar = vec![
            el(control::BUTTON, "Save", [20, 40, 90, 26], vec![]),
            el(control::BUTTON, "Delete", [120, 40, 90, 26], vec![]),
        ];
        // WinAx::tree reads the target's top-level windows topmost first:
        // a modal prompt the main window owns, over the main window.
        let top = |mut e: UiaElement, owned| {
            e.top_level = true;
            e.owned = owned;
            e
        };
        let mut prompt = top(
            el(
                control::WINDOW,
                "Save changes?",
                [440, 220, 400, 180],
                vec![
                    el(control::BUTTON, "Save", [460, 300, 90, 26], vec![]),
                    el(control::BUTTON, "Don't Save", [560, 300, 90, 26], vec![]),
                ],
            ),
            true,
        );
        prompt.is_modal = true;
        let main = top(el(control::WINDOW, "Report", [0, 0, 1280, 800], toolbar.clone()), false);
        let rows = |roots: &[UiaElement]| {
            let nodes: Vec<_> = roots.iter().map(|r| to_ax(r, &start)).collect();
            element_table(&nodes, me, [1280, 800])
                .0
                .into_iter()
                .map(|e| (e.title.unwrap(), e.layer, e.y))
                .collect::<Vec<_>>()
        };
        let dialog = Some("dialog".to_string());
        assert_eq!(
            rows(&[prompt.clone(), main.clone()]),
            vec![
                ("Save".into(), dialog.clone(), 300),
                ("Don't Save".into(), dialog, 300),
                ("Save".into(), None, 40),
                ("Delete".into(), None, 40),
            ]
        );
        // The same modal window with no owner window is an app's own window
        // (a dialog-based app), and one that is not modal is a palette:
        // nothing is marked either way.
        prompt.owned = false;
        assert!(
            rows(&[prompt.clone(), main.clone()])
                .iter()
                .all(|(_, l, _)| l.is_none())
        );
        prompt.owned = true;
        prompt.is_modal = false;
        assert!(rows(&[prompt, main.clone()]).iter().all(|(_, l, _)| l.is_none()));

        // A context menu (a top-level popup) over a same-named button behind it.
        let menu = top(
            el(
                control::MENU,
                "Context",
                [300, 200, 160, 60],
                vec![
                    el(control::MENU_ITEM, "Copy", [300, 205, 160, 24], vec![]),
                    el(control::MENU_ITEM, "Delete", [300, 235, 160, 24], vec![]),
                ],
            ),
            true,
        );
        let menu_layer = Some("menu".to_string());
        assert_eq!(
            rows(&[menu, main])[..3],
            [
                ("Copy".into(), menu_layer.clone(), 205),
                ("Delete".into(), menu_layer, 235),
                ("Save".into(), None, 40),
            ]
        );
    }

    #[test]
    fn a_menu_inside_a_window_is_never_taken_for_an_open_one() {
        let me = TargetBinding {
            pid: 10,
            start_time: 99,
        };
        let start = |pid: u32| (pid == 10).then_some(99);
        let el = |control_type, name: &str, rect, children| UiaElement {
            control_type,
            name: name.into(),
            is_enabled: true,
            process_id: 10,
            rect,
            children,
            ..Default::default()
        };
        let item = |name: &str, x| el(control::MENU_ITEM, name, [x, 0, 50, 22], vec![]);
        // A WPF window with no menu open: its menu bar is a Menu, not a
        // MenuBar; a toolbar under it; a page with a role=menu nav in it.
        let mut window = el(
            control::WINDOW,
            "Report",
            [0, 0, 1280, 800],
            vec![
                el(
                    control::MENU,
                    "",
                    [0, 0, 1280, 22],
                    vec![item("File", 0), item("Edit", 50), item("View", 100)],
                ),
                el(control::BUTTON, "Save", [0, 30, 60, 26], vec![]),
                el(control::BUTTON, "View", [70, 30, 60, 26], vec![]),
                el(
                    control::DOCUMENT,
                    "Page",
                    [0, 60, 1280, 740],
                    vec![el(
                        control::MENU,
                        "Site",
                        [0, 70, 200, 30],
                        vec![el(control::MENU_ITEM, "Home", [0, 70, 80, 30], vec![])],
                    )],
                ),
            ],
        );
        window.top_level = true;
        let rows = |w: &UiaElement| {
            element_table(&[to_ax(w, &start)], me, [1280, 800])
                .0
                .into_iter()
                .map(|e| (e.title.unwrap(), e.layer))
                .collect::<Vec<_>>()
        };
        let names = |r: &[(String, Option<String>)]| r.iter().map(|(t, _)| t.clone()).collect::<Vec<_>>();
        let table = rows(&window);
        assert!(table.iter().all(|(_, l)| l.is_none()), "nothing is open: {table:?}");
        // Reading order, as without layers: the bar's View, then the toolbar's.
        assert_eq!(names(&table), ["File", "Edit", "View", "Save", "View", "Page", "Home"]);

        // A modal window inside the window (an in-app dialog) is open on top.
        let mut sheet = el(
            control::WINDOW,
            "Rename",
            [400, 300, 300, 120],
            vec![el(control::BUTTON, "Save", [420, 380, 80, 26], vec![])],
        );
        sheet.is_modal = true;
        window.children.push(sheet);
        let table = rows(&window);
        assert_eq!(table[0], ("Save".into(), Some("dialog".into())), "{table:?}");
        assert!(table[1..].iter().all(|(_, l)| l.is_none()), "{table:?}");
    }

    #[test]
    fn only_open_menus_and_modal_dialogs_open_a_layer() {
        let at = |control_type, is_modal, top_level, owned| {
            layer(&UiaElement {
                control_type,
                is_modal,
                top_level,
                owned,
                ..Default::default()
            })
        };
        // A popup menu is a top-level window of its own; one inside a window is not open.
        assert_eq!(at(control::MENU, false, true, false), Some("menu"));
        assert_eq!(at(control::MENU, false, true, true), Some("menu"));
        assert_eq!(at(control::MENU, false, false, false), None);
        // A modal window: owned at the top level, or inside a window.
        assert_eq!(at(control::WINDOW, true, true, true), Some("dialog"));
        assert_eq!(at(control::WINDOW, true, false, false), Some("dialog"));
        assert_eq!(at(control::WINDOW, true, true, false), None, "an app's own window");
        assert_eq!(at(control::WINDOW, false, true, true), None);
        assert_eq!(at(control::BUTTON, true, true, true), None);
        assert_eq!(at(control::MENU_ITEM, false, true, false), None);
        assert_eq!(role(control::MENU), "group", "the menu itself is never a row");
    }

    #[test]
    fn duplicate_owned_root_subtrees_are_skipped_without_dropping_in_window_controls() {
        let roots = [0x2000_isize, 0x1000_isize];
        // Owned dialog (#32770 = 0x2000) re-exposed under its owner (0x1000): skip.
        assert!(is_duplicate_root(0x2000, 0x1000, &roots));
        // Current root itself, non-HWND controls (0), and normal WS_CHILD HWNDs: keep.
        assert!(!is_duplicate_root(0x1000, 0x1000, &roots));
        assert!(!is_duplicate_root(0, 0x1000, &roots));
        assert!(!is_duplicate_root(0x3000, 0x1000, &roots));
    }

    #[test]
    fn rects_map_into_the_frame() {
        // A 2560-wide region shown in a 1280-wide frame, offset by its origin.
        assert_eq!(
            frame_rect([300.0, 200.0, 100.0, 40.0], [100.0, 100.0, 2560.0, 1600.0], [1280, 800]),
            [100, 50, 50, 20]
        );
        assert_eq!(
            frame_rect([0.0, 0.0, 10.0, 10.0], [0.0, 0.0, 100.0, 100.0], [100, 100]),
            [0, 0, 10, 10]
        );
    }

    fn fixture() -> (UiaElement, TargetBinding) {
        let me = TargetBinding {
            pid: 10,
            start_time: 99,
        };
        let mut field = UiaElement {
            handle: 1,
            control_type: control::EDIT,
            name: "Name".into(),
            is_enabled: true,
            process_id: 10,
            rect: [10, 20, 200, 24],
            ..Default::default()
        };
        field.patterns.value = true;
        let mut button = UiaElement {
            handle: 2,
            control_type: control::BUTTON,
            name: "Press me".into(),
            is_enabled: true,
            process_id: 10,
            rect: [10, 100, 90, 30],
            ..Default::default()
        };
        button.patterns.invoke = true;
        let mut pw = UiaElement {
            handle: 3,
            control_type: control::EDIT,
            name: "Press me".into(),
            is_password: true,
            is_enabled: true,
            process_id: 10,
            rect: [10, 100, 90, 30],
            ..Default::default()
        };
        pw.patterns = Patterns {
            invoke: true,
            value: true,
            ..Default::default()
        };
        let window = UiaElement {
            handle: 0,
            control_type: control::WINDOW,
            name: "Fixture".into(),
            is_enabled: true,
            process_id: 10,
            rect: [0, 0, 400, 300],
            children: vec![pw, field, button],
            ..Default::default()
        };
        (window, me)
    }

    #[test]
    fn locate_finds_the_table_element_and_never_a_password_field() {
        let (window, me) = fixture();
        let start = |pid: u32| (pid == 10).then_some(99);
        let (table, _) = element_table(&[to_ax(&window, &start)], me, [400, 300]);
        let button = table.iter().find(|e| e.role == "button").unwrap();
        // The password field has the same name and rect; it is skipped, the button found.
        assert_eq!(
            locate(std::slice::from_ref(&window), button, &start, me)
                .unwrap()
                .handle,
            2
        );
        let mut moved = button.clone();
        moved.y += 5;
        assert!(locate(std::slice::from_ref(&window), &moved, &start, me).is_none());
        let reused = TargetBinding { pid: 10, start_time: 1 };
        assert!(
            locate(std::slice::from_ref(&window), button, &start, reused).is_none(),
            "pid reused"
        );
    }

    #[test]
    fn actions_pick_a_pattern_without_the_pointer() {
        let (window, _) = fixture();
        let [pw, field, button] = [&window.children[0], &window.children[1], &window.children[2]];
        assert_eq!(plan_act(button, &AxAction::Press, None, false).unwrap(), UiaAct::Invoke);
        assert_eq!(
            plan_act(button, &AxAction::Focus, None, false).unwrap().via(),
            "ax-focus"
        );
        assert!(plan_act(button, &AxAction::Insert("x".into()), None, false).is_err());
        assert_eq!(plan_act(field, &AxAction::Press, None, false).unwrap(), UiaAct::Focus);
        let insert = AxAction::Insert("lo".into());
        let set = plan_act(field, &insert, Some("hel"), false).unwrap();
        assert_eq!((set.via(), set), ("ax-value", UiaAct::SetValue("hello".into())));
        let empty = plan_act(field, &insert, Some(""), false).unwrap();
        assert_eq!(empty, UiaAct::SetValue("lo".into()));
        assert!(plan_act(field, &insert, None, false).is_err());
        assert!(plan_act(pw, &AxAction::Insert("secret".into()), None, false).is_err());
        assert!(plan_act(pw, &AxAction::Press, None, false).is_err());
        let mut check = UiaElement {
            control_type: control::CHECK_BOX,
            ..Default::default()
        };
        check.patterns.toggle = true;
        assert_eq!(plan_act(&check, &AxAction::Press, None, false).unwrap(), UiaAct::Toggle);
        let text = UiaElement {
            control_type: control::TEXT,
            ..Default::default()
        };
        assert!(plan_act(&text, &AxAction::Press, None, false).is_err());
    }

    #[test]
    fn default_action_is_the_last_press_fallback_and_never_for_passwords() {
        // A classic Win32 control with only LegacyIAccessible: pressable without the pointer.
        let mut legacy = UiaElement {
            control_type: control::BUTTON,
            ..Default::default()
        };
        legacy.patterns.default_action = true;
        let act = plan_act(&legacy, &AxAction::Press, None, false).unwrap();
        assert_eq!((act.via(), act), ("ax-press", UiaAct::DefaultAction));
        // A modern pattern always wins; a text field is still focused, not "pressed".
        legacy.patterns.invoke = true;
        assert_eq!(
            plan_act(&legacy, &AxAction::Press, None, false).unwrap(),
            UiaAct::Invoke
        );
        let mut field = UiaElement {
            control_type: control::EDIT,
            ..Default::default()
        };
        field.patterns.default_action = true;
        assert_eq!(plan_act(&field, &AxAction::Press, None, false).unwrap(), UiaAct::Focus);
        // Never on a password field, and never for typing.
        let mut pw = UiaElement {
            control_type: control::EDIT,
            is_password: true,
            ..Default::default()
        };
        pw.patterns.default_action = true;
        assert!(plan_act(&pw, &AxAction::Press, None, false).is_err());
        let mut other = UiaElement {
            control_type: control::BUTTON,
            ..Default::default()
        };
        other.patterns.default_action = true;
        assert!(plan_act(&other, &AxAction::Insert("x".into()), None, false).is_err());
    }

    #[test]
    fn values_are_read_for_plain_fields_only() {
        assert!(reads_value(control::EDIT, false, false));
        assert!(!reads_value(control::EDIT, true, false), "password field");
        assert!(!reads_value(control::EDIT, false, true), "under a password field");
        assert!(!reads_value(control::BUTTON, false, false));
        assert!(!reads_value(control::DOCUMENT, false, false), "documents can be huge");
        assert_eq!(clip_value(&"x".repeat(500)).len(), MAX_VALUE_CHARS);
        assert!(
            !property::CACHED.contains(&30045),
            "the value is never in the cache request"
        );
    }
    #[test]
    fn background_refuses_focus_stealing_actions() {
        // #747: in Background mode, Focus and Press-on-a-field (which plans
        // to Focus) would steal the foreground window. Refuse recoverably.
        let button = UiaElement {
            control_type: control::BUTTON,
            patterns: Patterns {
                invoke: true,
                ..Default::default()
            },
            ..Default::default()
        };
        let field = UiaElement {
            control_type: control::EDIT,
            patterns: Patterns {
                value: true,
                ..Default::default()
            },
            ..Default::default()
        };
        let err = plan_act(&button, &AxAction::Focus, None, true).unwrap_err();
        assert!(err.starts_with("background_focus"), "{err}");
        let err = plan_act(&field, &AxAction::Press, None, true).unwrap_err();
        assert!(err.starts_with("background_focus"), "{err}");
        // Invoke and SetValue still run in Background.
        assert_eq!(plan_act(&button, &AxAction::Press, None, true).unwrap(), UiaAct::Invoke);
        assert!(matches!(
            plan_act(&field, &AxAction::Insert("x".into()), Some(""), true).unwrap(),
            UiaAct::SetValue(_)
        ));
        // Drive mode (background=false) keeps Focus.
        assert_eq!(plan_act(&button, &AxAction::Focus, None, false).unwrap(), UiaAct::Focus);
    }

    const LIST: i32 = 50008;
    const TOOL_BAR: i32 = 50021;
    const GROUP: i32 = 50026;

    /// A cached element as its provider reports it, for `read_subtree`.
    #[derive(Default)]
    struct Fake {
        control_type: i32,
        name: String,
        offscreen: Option<bool>,
        password: bool,
        rect: [i64; 4],
        children: Vec<Fake>,
    }

    impl Cached for &Fake {
        fn is_offscreen(&self) -> Option<bool> {
            self.offscreen
        }
        fn is_password(&self) -> bool {
            self.password
        }
        fn rect(&self) -> [i64; 4] {
            self.rect
        }
        fn children(&self) -> impl Iterator<Item = Self> {
            self.children.iter()
        }
    }

    /// An element in view.
    fn fake(control_type: i32, name: &str, rect: [i64; 4], children: Vec<Fake>) -> Fake {
        Fake {
            control_type,
            name: name.into(),
            offscreen: Some(false),
            rect,
            children,
            ..Default::default()
        }
    }

    /// Called offscreen by its provider, with all that is under it.
    fn out(mut e: Fake) -> Fake {
        e.offscreen = Some(true);
        e.children = e.children.into_iter().map(out).collect();
        e
    }

    /// One read of a window of pid 10, as the backend does it: what is kept,
    /// what the read used of its bounds, and which elements `read` was told
    /// are under a password field.
    fn read_fake(root: &Fake) -> (UiaElement, Budget, Vec<String>) {
        let (mut budget, mut under) = (Budget::default(), Vec::new());
        let e = read_subtree(&root, false, 0, None, &mut budget, &mut |e: &&Fake, under_password| {
            if under_password {
                under.push(e.name.clone());
            }
            UiaElement {
                control_type: e.control_type,
                name: e.name.clone(),
                is_enabled: true,
                is_password: e.password,
                process_id: 10,
                rect: e.rect,
                ..Default::default()
            }
        })
        .expect("a window's root is always kept");
        (e, budget, under)
    }

    /// The table of one kept window, each row as "role title".
    fn listed(e: &UiaElement, frame: [u32; 2]) -> Vec<String> {
        let me = TargetBinding {
            pid: 10,
            start_time: 99,
        };
        let (table, _) = element_table(&[to_ax(e, &|_| Some(99))], me, frame);
        table
            .iter()
            .map(|e| format!("{} {}", e.role, e.title.as_deref().unwrap_or_default()))
            .collect()
    }

    #[test]
    fn what_is_scrolled_or_collapsed_out_of_view_is_not_listed() {
        let options = fake(
            LIST,
            "Country",
            [120, 424, 200, 40],
            vec![
                fake(control::LIST_ITEM, "Albania", [120, 424, 200, 20], vec![]),
                fake(control::LIST_ITEM, "Belgium", [120, 444, 200, 20], vec![]),
            ],
        );
        let window = fake(
            control::WINDOW,
            "Example - Browser",
            [0, 0, 1280, 800],
            vec![
                fake(
                    TOOL_BAR,
                    "Toolbar",
                    [0, 30, 1280, 60],
                    vec![
                        fake(control::BUTTON, "Back", [8, 40, 32, 32], vec![]),
                        fake(control::EDIT, "Address and search bar", [100, 40, 900, 32], vec![]),
                    ],
                ),
                fake(
                    control::DOCUMENT,
                    "Example",
                    [0, 90, 1280, 710],
                    vec![
                        out(fake(control::HYPERLINK, "Pricing", [120, 50, 80, 20], vec![])),
                        fake(control::HYPERLINK, "Docs", [120, 300, 60, 20], vec![]),
                        fake(control::COMBO_BOX, "Country", [120, 400, 200, 24], vec![out(options)]),
                        fake(control::BUTTON, "Send", [120, 430, 80, 30], vec![]),
                    ],
                ),
            ],
        );
        let (e, budget, _) = read_fake(&window);
        assert_eq!(
            listed(&e, [1280, 800]),
            [
                "button Back",
                "field Address and search bar",
                "document Example",
                "link Docs",
                "combobox Country",
                "button Send"
            ]
        );
        assert_eq!(budget, Budget { kept: 8, seen: 12 });
    }

    #[test]
    fn a_long_list_scrolled_to_its_end_still_lists_what_is_in_view() {
        let rows = (0..4000i64)
            .map(|i| {
                let (name, rect) = (format!("Row {i}"), [20, 100 + (i - 3990) * 20, 300, 20]);
                let row = fake(
                    control::LIST_ITEM,
                    &name,
                    rect,
                    vec![fake(control::TEXT, &name, rect, vec![])],
                );
                if i < 3990 { out(row) } else { row }
            })
            .collect();
        let window = fake(
            control::WINDOW,
            "Picker",
            [0, 0, 1280, 800],
            vec![
                fake(LIST, "Items", [20, 100, 300, 200], rows),
                fake(control::BUTTON, "OK", [1100, 740, 80, 30], vec![]),
            ],
        );
        let (e, budget, _) = read_fake(&window);
        let rows = listed(&e, [1280, 800]);
        let shown: Vec<_> = rows.iter().filter(|r| r.starts_with("row ")).collect();
        assert_eq!(
            (shown.len(), shown[0].as_str(), shown[9].as_str()),
            (10, "row Row 3990", "row Row 3999")
        );
        assert!(rows.iter().any(|r| r == "button OK"), "{rows:?}");
        assert_eq!(budget, Budget { kept: 23, seen: 8003 });
    }

    #[test]
    fn an_element_out_of_view_is_kept_for_what_is_in_view_under_it() {
        let header = Fake {
            offscreen: Some(true),
            ..fake(
                GROUP,
                "Header",
                [0, -200, 1280, 120],
                vec![
                    out(fake(control::HYPERLINK, "Old news", [20, -150, 80, 20], vec![])),
                    fake(
                        TOOL_BAR,
                        "Pinned bar",
                        [0, 90, 1280, 40],
                        vec![fake(control::HYPERLINK, "Home", [20, 100, 60, 20], vec![])],
                    ),
                ],
            )
        };
        let footer = fake(
            GROUP,
            "Footer",
            [0, 2000, 1280, 120],
            vec![fake(control::HYPERLINK, "Contact", [20, 2040, 80, 20], vec![])],
        );
        let window = fake(
            control::WINDOW,
            "Example - Browser",
            [0, 0, 1280, 800],
            vec![fake(
                control::DOCUMENT,
                "Example",
                [0, 90, 1280, 710],
                vec![header, out(footer)],
            )],
        );
        let (e, budget, _) = read_fake(&window);
        let names = |e: &UiaElement| e.children.iter().map(|c| c.name.clone()).collect::<Vec<_>>();
        let page = &e.children[0];
        assert_eq!(names(page), ["Header"]);
        assert_eq!(names(&page.children[0]), ["Pinned bar"]);
        assert_eq!(names(&page.children[0].children[0]), ["Home"]);
        assert_eq!(listed(&e, [1280, 800]), ["document Example", "link Home"]);
        assert_eq!(budget, Budget { kept: 5, seen: 8 });
    }

    #[test]
    fn an_element_called_offscreen_is_out_of_view_only_when_its_box_agrees() {
        let checkbox = |name: &str, rect| out(fake(control::CHECK_BOX, name, rect, vec![]));
        let menu = fake(
            LIST,
            "Products",
            [100, 130, 200, 300],
            vec![
                fake(control::HYPERLINK, "Tables", [100, 130, 200, 30], vec![]),
                out(fake(control::CHECK_BOX, "Only new", [100, 160, 200, 30], vec![])),
                out(fake(control::HYPERLINK, "Scrolled away", [100, 60, 200, 30], vec![])),
            ],
        );
        let page = fake(
            control::DOCUMENT,
            "Example",
            [0, 90, 1280, 710],
            vec![
                fake(control::MENU_ITEM, "Products", [100, 100, 80, 30], vec![menu]),
                fake(
                    GROUP,
                    "Dark mode",
                    [400, 300, 60, 34],
                    vec![checkbox("Dark mode", [400, 300, 60, 34])],
                ),
                out(fake(
                    GROUP,
                    "Compact",
                    [400, -300, 60, 34],
                    vec![checkbox("Compact", [400, -300, 60, 34])],
                )),
                out(fake(control::HYPERLINK, "Clipped", [120, 90, 80, 1], vec![])),
            ],
        );
        let (e, budget, _) = read_fake(&fake(
            control::WINDOW,
            "Example - Browser",
            [0, 0, 1280, 800],
            vec![page],
        ));
        assert_eq!(
            listed(&e, [1280, 800]),
            [
                "document Example",
                "menuitem Products",
                "link Tables",
                "checkbox Only new",
                "checkbox Dark mode"
            ]
        );
        assert_eq!(budget, Budget { kept: 8, seen: 12 });
    }

    #[test]
    fn a_root_and_an_element_that_cannot_say_are_read_as_before() {
        let buttons = vec![
            Fake {
                offscreen: None,
                ..fake(control::BUTTON, "Cannot say", [10, 10, 80, 30], vec![])
            },
            fake(control::BUTTON, "Shown", [10, 50, 80, 30], vec![]),
            out(fake(control::BUTTON, "Scrolled away", [10, -40, 80, 30], vec![])),
        ];
        let window = Fake {
            offscreen: Some(true),
            ..fake(control::WINDOW, "Window", [0, 0, 400, 300], buttons)
        };
        let (e, budget, _) = read_fake(&window);
        assert_eq!(listed(&e, [400, 300]), ["button Cannot say", "button Shown"]);
        assert_eq!(budget, Budget { kept: 3, seen: 4 });
        for (window, button) in [([0, 0, 400, 300], [10, -40, 80, 30]), ([0, 0, 0, 0], [10, 0, 80, 1])] {
            let away = fake(control::BUTTON, "Scrolled away", button, vec![]);
            let (e, budget, _) = read_fake(&out(fake(control::WINDOW, "Window", window, vec![away])));
            assert!(e.children.is_empty());
            assert_eq!(budget, Budget { kept: 1, seen: 2 });
        }
    }

    #[test]
    fn what_is_under_a_password_field_is_still_told_so() {
        let vault = Fake {
            password: true,
            offscreen: Some(true),
            ..fake(
                GROUP,
                "Vault",
                [0, 0, 0, 0],
                vec![fake(
                    control::EDIT,
                    "Pin",
                    [10, 10, 80, 30],
                    vec![fake(control::TEXT, "Hint", [10, 10, 80, 30], vec![])],
                )],
            )
        };
        let window = fake(
            control::WINDOW,
            "Window",
            [0, 0, 400, 300],
            vec![vault, fake(control::EDIT, "Name", [10, 50, 80, 30], vec![])],
        );
        let (e, _, under) = read_fake(&window);
        assert_eq!(under, ["Hint", "Pin"]);
        assert_eq!(listed(&e, [400, 300]), ["field Name"]);
    }

    #[test]
    fn a_read_ends_at_what_it_keeps_or_looks_at() {
        let buttons = |n: usize, y: i64| -> Vec<Fake> {
            (0..n)
                .map(|i| fake(control::BUTTON, &format!("Button {i}"), [0, y, 10, 10], vec![]))
                .collect()
        };
        let wide = fake(control::WINDOW, "Wide", [0, 0, 10, 10], buttons(MAX_NODES + 500, 0));
        let (e, budget, _) = read_fake(&wide);
        assert_eq!(e.children.len(), MAX_NODES - 1);
        assert_eq!(
            budget,
            Budget {
                kept: MAX_NODES,
                seen: MAX_NODES
            }
        );
        let mut children = buttons(MAX_NODES - 2, 0);
        children.push(Fake {
            offscreen: Some(true),
            ..fake(GROUP, "Scrolled", [0, -100, 10, 10], buttons(1, 0))
        });
        children.push(fake(control::BUTTON, "Last", [0, 0, 10, 10], vec![]));
        let (e, budget, _) = read_fake(&fake(control::WINDOW, "Full", [0, 0, 10, 10], children));
        assert_eq!(budget.kept, MAX_NODES);
        assert_eq!(e.children.last().unwrap().name, "Last");
        let mut children: Vec<Fake> = buttons(MAX_SEEN, -100).into_iter().map(out).collect();
        children.push(fake(control::BUTTON, "Last", [0, 0, 10, 10], vec![]));
        let (e, budget, _) = read_fake(&fake(control::WINDOW, "Long", [0, 0, 10, 10], children));
        assert!(e.children.is_empty());
        assert_eq!(
            budget,
            Budget {
                kept: 1,
                seen: MAX_SEEN
            }
        );
        let mut deep = fake(GROUP, "Deepest", [0, 0, 10, 10], vec![]);
        for _ in 0..MAX_DEPTH + 5 {
            deep = fake(GROUP, "Group", [0, 0, 10, 10], vec![deep]);
        }
        assert_eq!(read_fake(&deep).1.kept, MAX_DEPTH + 1);
    }

    #[test]
    fn scroll_item_containers_match_only_list_like_controls() {
        for ct in [control::LIST, control::TREE, control::DATA_GRID, control::TABLE] {
            assert!(is_scroll_item_container(ct), "expected scroll container: {ct}");
        }
        for ct in [
            control::WINDOW,
            control::DOCUMENT,
            control::BUTTON,
            control::EDIT,
            control::MENU,
        ] {
            assert!(!is_scroll_item_container(ct), "unexpected scroll container: {ct}");
        }
    }
}
