//! UI Automation on the bound target only: ElementFromHandleBuildCache on each
//! of the target's top-level windows with one cache request (control view,
//! subtree), then `uia::to_ax`. Field values are read afterwards for plain
//! text fields only; a password field, and anything under one, is never read.
//!
//! A Store app is read from its CoreWindow (winlist::owner), never from the
//! frame host that draws every Store app.
//!
//! Acting never touches the pointer: InvokePattern, TogglePattern,
//! SelectionItemPattern, ExpandCollapsePattern, ValuePattern.SetValue and
//! SetFocus on the element the session picked from the table, and as the last
//! press choice LegacyIAccessible DoDefaultAction (classic Win32 controls with
//! none of those patterns). One action is chosen in `uia::plan_act`; never a
//! password field.
//!
//! Background selection: `press control+a` selects the whole focused text
//! field through TextPattern (`GetDocumentRange().Select()`) and verifies the
//! selection with `GetSelection`; the next `type` replaces the whole value
//! through ValuePattern and reads it back. A protected (higher integrity)
//! target is refused before any UIA call (`protected_target`).

use std::time::{Duration, Instant};

use freefall_client_core::backend::{Accessibility, AxAction};
use freefall_client_core::dom as web;
use freefall_client_core::privacy::{AxNode, TargetBinding};
use freefall_client_core::protocol::AxElement;
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, IUIAutomationCacheRequest, IUIAutomationElement, IUIAutomationExpandCollapsePattern,
    IUIAutomationInvokePattern, IUIAutomationLegacyIAccessiblePattern, IUIAutomationSelectionItemPattern,
    IUIAutomationTextPattern, IUIAutomationTogglePattern, IUIAutomationValuePattern, TreeScope_Subtree,
    UIA_AriaPropertiesPropertyId, UIA_AriaRolePropertyId, UIA_AutomationIdPropertyId, UIA_BoundingRectanglePropertyId,
    UIA_ClassNamePropertyId, UIA_ControlTypePropertyId, UIA_ExpandCollapsePatternId, UIA_HelpTextPropertyId,
    UIA_InvokePatternId, UIA_IsDialogPropertyId, UIA_IsEnabledPropertyId, UIA_IsPasswordPropertyId,
    UIA_LegacyIAccessiblePatternId, UIA_NamePropertyId, UIA_PROPERTY_ID, UIA_ProcessIdPropertyId,
    UIA_SelectionItemPatternId, UIA_TextPatternId, UIA_TogglePatternId, UIA_ValuePatternId,
    UIA_WindowIsModalPropertyId,
};
use windows::core::BSTR;

use super::probe;
use crate::pointer::pointer_rect;
use crate::uia::{self, Patterns, UiaAct, UiaElement, property};
use crate::winlist;

// The pure module's ids are the SDK's: checked when this compiles for Windows.
const _: () = {
    assert!(UIA_BoundingRectanglePropertyId.0 == property::BOUNDING_RECTANGLE);
    assert!(UIA_ProcessIdPropertyId.0 == property::PROCESS_ID);
    assert!(UIA_ControlTypePropertyId.0 == property::CONTROL_TYPE);
    assert!(UIA_NamePropertyId.0 == property::NAME);
    assert!(UIA_IsEnabledPropertyId.0 == property::IS_ENABLED);
    assert!(UIA_AutomationIdPropertyId.0 == property::AUTOMATION_ID);
    assert!(UIA_HelpTextPropertyId.0 == property::HELP_TEXT);
    assert!(UIA_IsPasswordPropertyId.0 == property::IS_PASSWORD);
    assert!(UIA_ClassNamePropertyId.0 == property::CLASS_NAME);
    assert!(UIA_WindowIsModalPropertyId.0 == property::WINDOW_IS_MODAL);
    assert!(UIA_IsDialogPropertyId.0 == property::IS_DIALOG);
    assert!(UIA_AriaRolePropertyId.0 == property::ARIA_ROLE);
    assert!(UIA_AriaPropertiesPropertyId.0 == property::ARIA_PROPERTIES);
};

/// Bounds of one read, so a huge app cannot stall the session.
const MAX_NODES: usize = 3000;
const MAX_DEPTH: usize = 40;

fn err(what: &'static str) -> impl Fn(windows::core::Error) -> String {
    move |e| format!("uia: {what}: {e}")
}

/// A cached boolean property; false when it is not cached, not supported or
/// not a boolean.
unsafe fn cached_bool(e: &IUIAutomationElement, id: i32) -> bool {
    // SAFETY: a cached read on an element from this thread's UIA client.
    unsafe { e.GetCachedPropertyValue(UIA_PROPERTY_ID(id)) }
        .ok()
        .and_then(|v| bool::try_from(&v).ok())
        .unwrap_or(false)
}

/// A cached string property (ARIA role, ARIA properties); empty when it is
/// not cached, not supported or not a string.
unsafe fn cached_string(e: &IUIAutomationElement, id: i32) -> String {
    // SAFETY: a cached read on an element from this thread's UIA client.
    unsafe { e.GetCachedPropertyValue(UIA_PROPERTY_ID(id)) }
        .ok()
        .and_then(|v| BSTR::try_from(&v).ok())
        .map(|b| b.to_string())
        .unwrap_or_default()
}

pub struct WinAx {
    /// Background mode (#747): focus-stealing UIA actions are refused.
    background: bool,
    /// Opt-in browser and Electron perception: the bound page's DOM is read
    /// from a loopback Chrome DevTools endpoint already enabled for the
    /// target app, or Chromium accessibility is turned on through UI
    /// Automation and read with the tree.
    web_dom: bool,
    uia: IUIAutomation,
    cache: IUIAutomationCacheRequest,
    /// Live elements of the last read, indexed by `UiaElement::handle`.
    store: Vec<IUIAutomationElement>,
    last: Vec<UiaElement>,
    /// The bound page's DevTools connection, the time to try again after a
    /// failed read and its last DOM rows (frame pixels).
    dom: Option<super::dom::WebDom>,
    dom_retry: Option<Instant>,
    dom_rows: Vec<AxNode>,
    /// Chromium accessibility was asked for through UI Automation.
    chromium_asked: bool,
}

impl WinAx {
    pub fn new(background: bool, web_dom: bool) -> Result<WinAx, String> {
        // SAFETY: COM is initialized (MTA) by win::init.
        unsafe {
            let uia: IUIAutomation =
                CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).map_err(err("CUIAutomation"))?;
            let cache = uia.CreateCacheRequest().map_err(err("cache request"))?;
            for id in property::CACHED {
                cache.AddProperty(UIA_PROPERTY_ID(id)).map_err(err("cache property"))?;
            }
            for id in property::DIALOG {
                // An older system refuses IsDialog: the others still tell a dialog.
                let _ = cache.AddProperty(UIA_PROPERTY_ID(id));
            }
            for id in property::ARIA {
                // Chromium sets ARIA roles and properties on web content;
                // elsewhere they are absent.
                let _ = cache.AddProperty(UIA_PROPERTY_ID(id));
            }
            cache.SetTreeScope(TreeScope_Subtree).map_err(err("tree scope"))?;
            cache
                .SetTreeFilter(&uia.ControlViewCondition().map_err(err("control view"))?)
                .map_err(err("tree filter"))?;
            Ok(WinAx {
                background,
                web_dom,
                uia,
                cache,
                store: Vec::new(),
                last: Vec::new(),
                dom: None,
                dom_retry: None,
                dom_rows: Vec::new(),
                chromium_asked: false,
            })
        }
    }

    /// One cached element to the pure struct; its value read only when allowed.
    fn read(&mut self, e: &IUIAutomationElement, under_password: bool, depth: usize) -> Result<UiaElement, String> {
        // SAFETY: cached reads on an element from this thread's UIA client.
        unsafe {
            let control_type = e.CachedControlType().map(|c| c.0).unwrap_or(0); // unknown: "group", never listed as a control
            let is_password = e.CachedIsPassword().map(|b| b.as_bool()).unwrap_or(true); // unknown: treat as secret
            let r = e.CachedBoundingRectangle().unwrap_or_default();
            let mut out = UiaElement {
                handle: self.store.len(),
                control_type,
                name: e.CachedName().map(|s| s.to_string()).unwrap_or_default(),
                automation_id: e.CachedAutomationId().map(|s| s.to_string()).unwrap_or_default(),
                help_text: e.CachedHelpText().map(|s| s.to_string()).unwrap_or_default(),
                is_enabled: e.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(false),
                is_password,
                process_id: e.CachedProcessId().unwrap_or(0) as u32,
                class_name: e.CachedClassName().map(|s| s.to_string()).unwrap_or_default(),
                is_dialog: cached_bool(e, property::IS_DIALOG),
                is_modal: cached_bool(e, property::WINDOW_IS_MODAL),
                aria_role: cached_string(e, property::ARIA_ROLE),
                aria_properties: cached_string(e, property::ARIA_PROPERTIES),
                // Screen rect for now; mapped to frame pixels by `tree`.
                rect: [
                    r.left as i64,
                    r.top as i64,
                    (r.right - r.left) as i64,
                    (r.bottom - r.top) as i64,
                ],
                ..Default::default()
            };
            self.store.push(e.clone());
            if uia::reads_value(control_type, is_password, under_password)
                && let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                && let Ok(v) = p.CurrentValue()
            {
                out.value = Some(uia::clip_value(&v.to_string()));
            }
            if depth < MAX_DEPTH
                && self.store.len() < MAX_NODES
                && let Ok(children) = e.GetCachedChildren()
            {
                let n = children.Length().unwrap_or(0);
                for i in 0..n {
                    if self.store.len() >= MAX_NODES {
                        break;
                    }
                    if let Ok(c) = children.GetElement(i) {
                        let child = self.read(&c, under_password || is_password, depth + 1)?;
                        out.children.push(child);
                    }
                }
            }
            Ok(out)
        }
    }

    fn patterns(e: &IUIAutomationElement) -> Patterns {
        // SAFETY: pattern queries on a live element; failures mean "not supported".
        unsafe {
            Patterns {
                invoke: e
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .is_ok(),
                toggle: e
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .is_ok(),
                selection_item: e
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .is_ok(),
                expand_collapse: e
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .is_ok(),
                value: e
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .is_ok(),
                default_action: e
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.CurrentDefaultAction())
                    .is_ok_and(|a| !a.is_empty()),
            }
        }
    }

    /// The focused text field of the target: never a password field and
    /// never a control of another process. None when the focus is elsewhere.
    fn focused_field(&self, target: TargetBinding) -> Option<IUIAutomationElement> {
        // SAFETY: a plain UIA query on this thread's client.
        let e = unsafe { self.uia.GetFocusedElement() }.ok()?;
        // SAFETY: current property reads on a live element.
        let (pid, control_type, password) = unsafe {
            (
                e.CurrentProcessId().map(|p| p as u32).unwrap_or(0),
                e.CurrentControlType().map(|c| c.0).unwrap_or(0),
                e.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(true),
            )
        };
        if pid != target.pid || password || !matches!(uia::role(control_type), "field" | "combobox" | "document") {
            return None;
        }
        if probe::start_time(pid) != Some(target.start_time) {
            return None;
        }
        Some(e)
    }

    /// The whole text of the field and the text of its selected ranges.
    /// None when the field has no readable text pattern.
    fn field_text(e: &IUIAutomationElement) -> Option<(String, String)> {
        // SAFETY: pattern calls on a live, non-password field of the target.
        unsafe {
            let p = e
                .GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                .ok()?;
            let doc = p.DocumentRange().ok()?;
            let all = doc.GetText(-1).map(|t| t.to_string()).unwrap_or_default();
            let sel = p.GetSelection().ok()?;
            let n = sel.Length().unwrap_or(0);
            let mut selected = String::new();
            for i in 0..n {
                if let Ok(r) = sel.GetElement(i)
                    && let Ok(t) = r.GetText(-1)
                {
                    selected.push_str(&t.to_string());
                }
            }
            Some((all, selected))
        }
    }

    /// Walk the cached tree reading only password fields' frames: never a
    /// value, and never below a password field.
    fn secure_walk(
        e: &IUIAutomationElement,
        out: &mut Vec<[f64; 4]>,
        displays: &[freefall_client_core::protocol::DisplayInfo],
        seen: &mut usize,
        depth: usize,
    ) {
        if *seen >= MAX_NODES || depth > MAX_DEPTH {
            return;
        }
        *seen += 1;
        // SAFETY: cached property reads on a window of the bound target.
        let password = unsafe { e.CachedIsPassword().map(|b| b.as_bool()).unwrap_or(false) };
        if password {
            if let Ok(r) = unsafe { e.CachedBoundingRectangle() } {
                let w = (r.right - r.left) as f64;
                let h = (r.bottom - r.top) as f64;
                if w > 0.0
                    && h > 0.0
                    && let Some(rect) = pointer_rect(r.left as f64, r.top as f64, w, h, displays)
                {
                    out.push(rect);
                }
            }
            return; // nothing under a password field is read
        }
        if depth < MAX_DEPTH
            && *seen < MAX_NODES
            && let Ok(children) = unsafe { e.GetCachedChildren() }
        {
            // SAFETY: children of an element from this thread's UIA client.
            unsafe {
                let n = children.Length().unwrap_or(0);
                for i in 0..n {
                    if *seen >= MAX_NODES {
                        break;
                    }
                    if let Ok(c) = children.GetElement(i) {
                        Self::secure_walk(&c, out, displays, seen, depth + 1);
                    }
                }
            }
        }
    }
}

fn map_rects(e: &mut UiaElement, region: [f64; 4], frame: [u32; 2]) {
    let r = e.rect;
    e.rect = uia::frame_rect([r[0] as f64, r[1] as f64, r[2] as f64, r[3] as f64], region, frame);
    for c in &mut e.children {
        map_rects(c, region, frame);
    }
}

/// The page viewport's rectangle in the frame, read from the bound page's
/// UI Automation document node: the document whose bounds match the page's
/// own viewport metrics (CSS pixels scaled to the frame). `window.screenLeft`
/// can be the outer window (with a browser's border and side panels).
fn uia_viewport(
    merged: &[(isize, AxNode)],
    hwnd: isize,
    target: TargetBinding,
    vp: &web::Viewport,
    region: [f64; 4],
    frame: [u32; 2],
) -> Option<[i64; 4]> {
    if region[2] <= 0.0 || region[3] <= 0.0 {
        return None;
    }
    let want_w = vp.width * vp.dpr * frame[0] as f64 / region[2];
    let want_h = vp.height * vp.dpr * frame[1] as f64 / region[3];
    if want_w < 1.0 || want_h < 1.0 {
        return None;
    }
    fn find(n: &AxNode, target: TargetBinding, want_w: f64, want_h: f64) -> Option<[i64; 4]> {
        if n.role == "document"
            && n.owner == Some(target)
            && (n.rect[2] as f64 - want_w).abs() <= 2.0
            && (n.rect[3] as f64 - want_h).abs() <= 2.0
        {
            return Some(n.rect);
        }
        n.children.iter().find_map(|c| find(c, target, want_w, want_h))
    }
    let (_, root) = merged.iter().find(|(h, _)| *h == hwnd)?;
    find(root, target, want_w, want_h)
}

/// A node's rect lies inside the page viewport (frame pixels, with a 2 px
/// rounding margin).
fn inside_rect(rect: [i64; 4], viewport: [i64; 4]) -> bool {
    rect[0] >= viewport[0] - 2
        && rect[1] >= viewport[1] - 2
        && rect[0] + rect[2] <= viewport[0] + viewport[2] + 2
        && rect[1] + rect[3] <= viewport[1] + viewport[3] + 2
}

/// The UI Automation rows of the page window the DOM rows replace:
/// everything inside the page viewport is dropped (the browser chrome
/// around it and a window node whose rect covers the viewport stay).
fn outside_rect(node: &AxNode, viewport: [i64; 4]) -> Option<AxNode> {
    if node.role != "window" && inside_rect(node.rect, viewport) {
        return None;
    }
    let mut kept = node.clone();
    kept.children = node.children.iter().filter_map(|c| outside_rect(c, viewport)).collect();
    Some(kept)
}

/// A DOM row of the last read matches the element the brain named: same
/// role, names and rect (one pixel).
fn dom_same(n: &AxNode, el: &AxElement) -> bool {
    n.role == el.role
        && (&n.title, &n.label, &n.placeholder, &n.id) == (&el.title, &el.label, &el.placeholder, &el.id)
        && (n.rect[0] - el.x).abs() <= 1
        && (n.rect[1] - el.y).abs() <= 1
        && (n.rect[2] - el.w).abs() <= 1
        && (n.rect[3] - el.h).abs() <= 1
}

impl WinAx {
    /// Turn Chromium's accessibility on through UI Automation, once: the
    /// target's Chromium windows and their render widget child windows get
    /// a UIA request (the WM_GETOBJECT call ElementFromHandle sends), which
    /// makes Chromium build its accessibility tree for UI Automation to
    /// read. The renderer builds it right after, so the first read waits a
    /// moment.
    fn ask_chromium(&mut self, windows: &[isize]) {
        if self.chromium_asked {
            return;
        }
        let mut asks: Vec<isize> = Vec::new();
        for hwnd in windows {
            let class = probe::class_name(probe::hwnd(*hwnd));
            if !winlist::is_chromium_class(&class) {
                continue;
            }
            asks.push(*hwnd);
            for child in probe::child_windows(*hwnd) {
                if probe::class_name(probe::hwnd(child)) == winlist::CHROMIUM_RENDER_CLASS {
                    asks.push(child);
                }
            }
        }
        if asks.is_empty() {
            return;
        }
        for hwnd in asks {
            // SAFETY: a window of the bound target, checked just above.
            let _ = unsafe { self.uia.ElementFromHandleBuildCache(probe::hwnd(hwnd), &self.cache) };
        }
        self.chromium_asked = true;
        std::thread::sleep(Duration::from_millis(120));
    }

    /// Act on a DOM row when UI Automation does not have it (Chromium's
    /// accessibility tree dormant): a click, focus or typing inside the page
    /// through the DevTools page connection, never the OS pointer. The row
    /// must still be in the fresh DOM rows `tree` read just before, or the
    /// command is refused as `stale_target`.
    fn act_dom(&mut self, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        let done: Result<&'static str, String> = match self.dom.as_mut() {
            Some(dom) => {
                let Some(node) = dom.rows.iter().find(|n| dom_same(n, element)).cloned() else {
                    return Err("stale_target".into());
                };
                let Some(backend) = node.backend_id else {
                    return Err("stale_target".into());
                };
                match action {
                    AxAction::Press => dom.press(&node, super::dom::READ_TIMEOUT).map(|()| "dom-press"),
                    AxAction::Focus => dom.focus(backend, super::dom::READ_TIMEOUT).map(|()| "dom-focus"),
                    AxAction::Insert(text) => dom
                        .insert(backend, text, super::dom::READ_TIMEOUT)
                        .map(|()| "dom-insert"),
                }
            }
            None => return Err("stale_target".into()),
        };
        if done.is_err() {
            // A failed or timed-out DevTools call drops the connection; the
            // next read discovers the endpoint again.
            self.dom = None;
            self.dom_rows.clear();
            self.dom_retry = Some(Instant::now() + Duration::from_secs(3));
        }
        done.map_err(|e| format!("dom_action: {e}"))
    }
}

impl Accessibility for WinAx {
    fn tree(&mut self, target: TargetBinding, region: [f64; 4], frame: [u32; 2]) -> Result<Vec<AxNode>, String> {
        self.store.clear();
        self.last.clear();
        self.dom_rows.clear();
        if probe::start_time(target.pid) != Some(target.start_time) {
            return Err("uia: the target app exited".into());
        }
        // Only the target's own top-level windows: no other process is read.
        // File Explorer's desktop and taskbars are left out (winlist::ax_windows).
        let windows = probe::windows();
        let classes: Vec<(isize, String)> = winlist::paint_order(&windows, target)
            .into_iter()
            .rev()
            .map(|(hwnd, _)| (hwnd, probe::class_name(probe::hwnd(hwnd))))
            .collect();
        let classes: Vec<(isize, &str)> = classes.iter().map(|(h, c)| (*h, c.as_str())).collect();
        let win_list = winlist::ax_windows(&classes);
        if self.web_dom {
            self.ask_chromium(&win_list);
        }
        let mut roots: Vec<(isize, usize)> = Vec::new();
        for hwnd in &win_list {
            // A Store app is read from its CoreWindow: the frame around it
            // belongs to the frame host, and to_ax drops other processes' nodes.
            let (pid, root) = probe::owner_of(probe::hwnd(*hwnd));
            if pid != target.pid {
                continue; // changed owner between the list and the read
            }
            // SAFETY: a window of the target, checked just above.
            let root = match unsafe { self.uia.ElementFromHandleBuildCache(probe::hwnd(root), &self.cache) } {
                Ok(r) => r,
                Err(_) => continue, // closed between the list and the read
            };
            let mut e = self.read(&root, false, 0)?;
            map_rects(&mut e, region, frame);
            roots.push((*hwnd, self.last.len()));
            self.last.push(e);
        }
        let start = probe::memo_start_time();
        let mut merged: Vec<(isize, AxNode)> = roots
            .iter()
            .map(|(h, i)| (*h, uia::to_ax(&self.last[*i], &start)))
            .collect();
        if self.web_dom {
            if self.dom.is_none() && self.dom_retry.is_none_or(|t| Instant::now() >= t) {
                self.dom = super::dom::WebDom::discover(target, region, frame);
                if self.dom.is_none() {
                    self.dom_retry = Some(Instant::now() + Duration::from_secs(3));
                }
            }
            let mut done: Option<Result<([i64; 4], isize), ()>> = None;
            if let Some(dom) = self.dom.as_mut() {
                let wframe = windows
                    .iter()
                    .find(|(h, w)| *h == dom.hwnd && w.owner == target)
                    .and_then(|(_, w)| web::frame_rect(w.rect, region, frame));
                if let Some(wframe) = wframe {
                    let uia_view = uia_viewport(&merged, dom.hwnd, target, &dom.vp, region, frame);
                    done = Some(
                        dom.refresh(region, frame, wframe, uia_view)
                            .map(|()| (dom.viewport_frame, dom.hwnd))
                            .map_err(|_| ()),
                    );
                }
            }
            match done {
                Some(Ok((viewport, page_hwnd))) => {
                    if let Some(dom) = self.dom.as_ref() {
                        self.dom_rows = dom.rows.clone();
                    }
                    let mut out: Vec<AxNode> = Vec::new();
                    for (hwnd, node) in merged.drain(..) {
                        if hwnd == page_hwnd {
                            if let Some(kept) = outside_rect(&node, viewport) {
                                out.push(kept);
                            }
                        } else {
                            out.push(node);
                        }
                    }
                    out.extend(self.dom_rows.iter().cloned());
                    return Ok(out);
                }
                Some(Err(())) => {
                    self.dom = None;
                    self.dom_retry = Some(Instant::now() + Duration::from_secs(3));
                }
                None => {}
            }
        }
        Ok(merged.into_iter().map(|(_, n)| n).collect())
    }

    fn act(&mut self, target: TargetBinding, element: &AxElement, action: &AxAction) -> Result<&'static str, String> {
        // A protected (higher integrity) app is refused before any UIA call:
        // Windows would drop or block it, never escalate around it.
        probe::protected(target)?;
        let start = probe::memo_start_time();
        let found = match uia::locate(&self.last, element, &start, target) {
            Some(found) => found.clone(),
            None if element.source.as_deref() == Some("dom") => {
                match uia::locate_dom(&self.last, element, &start, target) {
                    Some(found) => found.clone(),
                    None => return self.act_dom(element, action),
                }
            }
            None => return Err("stale_target".into()),
        };
        let live = self.store.get(found.handle).ok_or("stale_target")?.clone();
        let mut e = found;
        e.patterns = Self::patterns(&live);
        // The current text, to append to (never read for a password field:
        // plan_act refuses those before anything is read or written).
        let current = if matches!(action, AxAction::Insert(_)) && !e.is_password {
            // SAFETY: ValuePattern on a live, non-password element of the target.
            unsafe {
                let p = live
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .ok();
                if let Some(p) = &p
                    && p.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true)
                {
                    return Err("bad_command: the field is read-only".into());
                }
                p.and_then(|p| p.CurrentValue().ok()).map(|v| v.to_string())
            }
        } else {
            None
        };
        let act = uia::plan_act(&e, action, current.as_deref(), self.background)?;
        // SAFETY: pattern calls on a live element of the bound target.
        unsafe {
            match &act {
                UiaAct::Invoke => live
                    .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                    .and_then(|p| p.Invoke()),
                UiaAct::Toggle => live
                    .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                    .and_then(|p| p.Toggle()),
                UiaAct::Select => live
                    .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
                    .and_then(|p| p.Select()),
                UiaAct::Expand => live
                    .GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId)
                    .and_then(|p| p.Expand()),
                UiaAct::DefaultAction => live
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
                    .and_then(|p| p.DoDefaultAction()),
                UiaAct::Focus => live.SetFocus(),
                UiaAct::SetValue(v) => live
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .and_then(|p| p.SetValue(&BSTR::from(v.as_str()))),
            }
        }
        .map_err(err("act"))?;
        Ok(act.via())
    }

    fn select_all(&mut self, target: TargetBinding) -> Result<Option<String>, String> {
        let Some(e) = self.focused_field(target) else {
            return Ok(None);
        };
        // TextPattern's document range Select() selects all the text; the
        // selection is read back and must cover the whole field.
        // SAFETY: pattern calls on the focused field of the target.
        unsafe {
            let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId) else {
                return Err("selection_unverified".into());
            };
            let Ok(doc) = p.DocumentRange() else {
                return Err("selection_unverified".into());
            };
            if doc.Select().is_err() {
                return Err("selection_unverified".into());
            }
            let Ok(sel) = p.GetSelection() else {
                return Err("selection_unverified".into());
            };
            let all = doc.GetText(-1).map(|t| t.to_string()).unwrap_or_default();
            let n = sel.Length().unwrap_or(0);
            let mut got = String::new();
            for i in 0..n {
                if let Ok(r) = sel.GetElement(i)
                    && let Ok(t) = r.GetText(-1)
                {
                    got.push_str(&t.to_string());
                }
            }
            if all.is_empty() || got != all {
                return Err("selection_unverified".into());
            }
            // The summary names only the field's length, never its text.
            Ok(Some(format!("{} chars", all.chars().count())))
        }
    }

    fn replace_selection(&mut self, target: TargetBinding, text: &str) -> Result<(), String> {
        let Some(e) = self.focused_field(target) else {
            return Err("stale_target".into());
        };
        let Some((all, got)) = Self::field_text(&e) else {
            return Err("stale_target".into());
        };
        // The whole field must still be selected (a refocus can collapse it).
        if all.is_empty() || got != all {
            return Err("stale_target".into());
        }
        // SAFETY: pattern calls on a live, non-password field of the target.
        unsafe {
            let Ok(v) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) else {
                return Err("replacement_unverified".into());
            };
            if v.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true) {
                return Err("replacement_unverified".into());
            }
            if v.SetValue(&BSTR::from(text)).is_err() {
                return Err("replacement_unverified".into());
            }
            let after = v.CurrentValue().map(|v| v.to_string()).unwrap_or_default();
            if after != text {
                // An ambiguous write is never retried as an append.
                return Err("replacement_unverified".into());
            }
        }
        Ok(())
    }

    fn secure_fields(&mut self, target: TargetBinding) -> Result<Vec<[f64; 4]>, String> {
        if probe::start_time(target.pid) != Some(target.start_time) {
            return Err("uia: the target app exited".into());
        }
        let displays = super::capture::display_list();
        let windows = probe::windows();
        let mut out = Vec::new();
        let mut seen = 0usize;
        for (hwnd, _) in winlist::paint_order(&windows, target).into_iter().rev() {
            let (pid, root) = probe::owner_of(probe::hwnd(hwnd));
            if pid != target.pid {
                continue; // changed owner between the list and the read
            }
            // SAFETY: a window of the target, checked just above.
            let root = match unsafe { self.uia.ElementFromHandleBuildCache(probe::hwnd(root), &self.cache) } {
                Ok(r) => r,
                Err(_) => continue, // closed between the list and the read
            };
            Self::secure_walk(&root, &mut out, &displays, &mut seen, 0);
            if seen >= MAX_NODES {
                break;
            }
        }
        Ok(out)
    }

    fn page_url(&self, target: TargetBinding) -> Option<String> {
        self.dom
            .as_ref()
            .filter(|d| d.target == target)
            .map(|d| d.page_url.clone())
            .filter(|u| !u.trim().is_empty())
    }
}
