import AVFoundation
import AppKit
import FreefallCore

extension AXNode: ContextNode {}

/// Answers `ax.query`: the actionable elements of the target app (or, only
/// in a session without a target, the frontmost app) with their frames in
/// screenshot pixels. The brain matches spoken targets ("the search field",
/// "the second result") against these before it pays for a grounding model.
public enum AXSearch {
    static let roles: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union([
        "AXStaticText", "AXCell", "AXRow", "AXImage", "AXLink", "AXDisclosureTriangle",
    ])

    /// The app AX may read. With a target set, only that target: the process
    /// instance the capture is bound to (pid plus start time) when there is
    /// one, else the target by name, bundle id or pid; nil when it is not
    /// running. Never another app then, not even the frontmost one. Only a
    /// session without a target falls back to the frontmost app.
    public static func app(target: String?, bound: ProcessIdentity? = nil) -> NSRunningApplication? {
        if let t = target {
            if let b = bound {
                guard ProcessIdentity.stillBound(b, current: ProcessIdentity.of(b.pid)) else { return nil }
                return NSRunningApplication(processIdentifier: b.pid)
            }
            return ScreenCapturer.targetProcess(t)
        }
        let own = ProcessInfo.processInfo.processIdentifier
        if let f = Apps.frontmost, f.processIdentifier != own { return f }
        return nil
    }

    /// Password fields (NSSecureTextField reports role AXTextField with
    /// subrole AXSecureTextField) are never listed, so their values never leave.
    public static func isSecure(role: String, subrole: String) -> Bool {
        ElementContext.isSecure(role: role, subrole: subrole)
    }

    /// The role the brain sees. A search field is a text field with subrole
    /// AXSearchField and is reported as AXSearchField: the safety gate lets
    /// Return there search without asking, and never trusts a field's label
    /// for that ("Email address" is a form field).
    public static func reportedRole(role: String, subrole: String) -> String {
        role == "AXTextField" && subrole == "AXSearchField" ? "AXSearchField" : role
    }

    public static func elements(of a: NSRunningApplication?, mapping: Mapping?, limit: Int = 300, maxNodes: Int = 4000) -> (String?, [AXElementInfo]) {
        let (name, found) = collect(of: a, mapping: mapping, limit: limit, maxNodes: maxNodes)
        return (name, found.map(\.1))
    }

    /// One node on the walk: the element, the context it inherits and the
    /// coordinate space its subtree is reported in.
    struct WalkEntry {
        var node: AXNode
        /// The nearest named ancestor (not a window).
        var ancestor: String
        /// The dialog text the node inherits.
        var dialog: String
        /// The open container the node sits in.
        var inherited: String?
        /// A transient root (menu, popover, sheet) is walked once, from its
        /// own entry.
        var isRoot: Bool
        /// The window this node belongs to: the scale proof compares against it.
        var window: AXNode?
        /// The factor that turns the app's reported coordinates into real ones
        /// (nil: the app reports real coordinates).
        var scale: Double?
        /// Depth under the window (the window itself is 0).
        var depth: Int
        /// False for transient roots: they are not covered by the window's
        /// proof and prove their own scale.
        var inWindow: Bool
    }

    /// The walk behind `elements` and the element table (`ElementReader`):
    /// each listed element with its AX handle.
    /// The third value is the coordinate scale that was applied to the
    /// element's frame (nil: none), so the element can be re-read the same
    /// way before it is acted on.
    static func collect(of a: NSRunningApplication?, mapping: Mapping?, limit: Int, maxNodes: Int) -> (String?, [(AXNode, AXElementInfo, Double?)]) {
        guard let a, let m = mapping else { return (nil, []) }
        let root = AXNode.application(pid: a.processIdentifier)
        var out: [(AXNode, AXElementInfo, Double?)] = []
        let windows = root.allWindows
        // Open menus, popovers, sheets and dialogs are walked first, so the
        // node and element caps never cut them for controls behind them.
        // Only this app's tree: the same root, the same secure-field rule.
        let transient = transientRoots(root, windows: windows)
        // Each node with the nearest named ancestor and the dialog text it
        // inherits (ElementContext), for the brain's safety gate, and the
        // open container it sits in (`layer`).
        // The last field is true only for an open container's own entry.
        var stack: [WalkEntry] = windows.map { w in
            WalkEntry(node: w, ancestor: "", dialog: "", inherited: nil, isRoot: false,
                      window: w, scale: nil, depth: 0, inWindow: true)
        }
        // An open container starts with the dialog text of the dialog it sits
        // in (a popover in a "Delete account?" dialog window), as it would
        // have had walked from its window: the gate reads it.
        stack += transient.reversed().map { t in
            WalkEntry(node: t.node, ancestor: "", dialog: ElementContext.inheritedDialogText(t.node), inherited: t.layer,
                      isRoot: true, window: nil, scale: nil, depth: 0, inWindow: false)
        }
        var seen = 0
        while let e = stack.popLast(), seen < maxNodes, out.count < limit {
            seen += 1
            let n = e.node
            // An open container is walked once, from its own entry: not again
            // from its window, nor from a dialog window it sits in (a popover
            // or sheet inside a dialog).
            if !e.isRoot, transient.contains(where: { CFEqual($0.node.element, n.element) }) { continue }
            let role = n.role, subrole = n.subrole
            if isSecure(role: role, subrole: subrole) { continue }  // and nothing under it
            let layer = ElementContext.layer(role: role, subrole: subrole) ?? e.inherited
            let title = n.title, label = n.label
            // The app may report its content scaled (a Chromium shell with its
            // own UI zoom): prove it once per content root and correct every
            // frame under it, so the model's coordinates are real.
            var scale = e.scale
            if scale == nil, let raw = n.frame, raw.width > 1, raw.height > 1 {
                scale = provenScale(raw: raw, role: role, node: n, entry: e)
            }
            let frame = scale.flatMap { k in n.frame.map { ElementReader.scaled($0, k) } } ?? n.frame
            if roles.contains(role), let f = frame, f.width > 1, f.height > 1,
               let p0 = m.toShot(f.minX, f.minY), let p1 = m.toShot(min(f.maxX, m.display.x + m.display.widthPt - 0.5),
                                                                     min(f.maxY, m.display.y + m.display.heightPt - 0.5))
            {
                let id = n.identifier
                let placeholder = n.string("AXPlaceholderValue") ?? ""
                let help = String((n.string(kAXHelpAttribute) ?? "").prefix(ElementContext.nameLimit))
                let value = String((n.value ?? "").prefix(120))
                let named = !(title.isEmpty && label.isEmpty && id.isEmpty && placeholder.isEmpty && value.isEmpty)
                if named || ElementContext.listsUnnamed(pressable: AXNode.pressRoles.contains(role), help: help, ancestor: e.ancestor) {
                    let unnamed = title.isEmpty && label.isEmpty && placeholder.isEmpty && help.isEmpty && id.isEmpty
                    out.append((n, AXElementInfo(role: reportedRole(role: role, subrole: subrole), title: title.nilIfEmpty, label: label.nilIfEmpty, placeholder: placeholder.nilIfEmpty,
                                                 id: id.nilIfEmpty, value: value.nilIfEmpty,
                                                 x: p0.x, y: p0.y, w: max(1, p1.x - p0.x), h: max(1, p1.y - p0.y),
                                                 help: help.nilIfEmpty, ancestor: unnamed ? e.ancestor.nilIfEmpty : nil,
                                                 dialog: e.dialog.nilIfEmpty, layer: layer), scale))
                }
            }
            // Text fields and buttons rarely hold more actionable children.
            if !AXNode.textRoles.contains(role) {
                let own = title.isEmpty ? label : title
                let childAncestor = ElementContext.ancestor(role: role, ownName: own, inherited: e.ancestor)
                let childDialog = ElementContext.isDialog(role: role, subrole: subrole, title: own) ? dialogText(n, title: own) : e.dialog
                stack.append(contentsOf: n.children.reversed().map { child in
                    WalkEntry(node: child, ancestor: childAncestor, dialog: childDialog, inherited: layer, isRoot: false,
                              window: e.window, scale: scale, depth: e.depth + 1, inWindow: e.inWindow)
                })
            }
        }
        return (a.localizedName, out)
    }

    /// The factor that turns the app's reported coordinates into real ones,
    /// or nil when the app reports real coordinates.
    ///
    /// The proof is geometric, never by app name: a content root that lines up
    /// with its window once scaled (a Chromium shell with its own UI zoom
    /// reports web content around the screen origin), or a web area that
    /// fills its native host view.
    static func provenScale(raw: CGRect, role: String, node: AXNode, entry: WalkEntry) -> Double? {
        guard entry.inWindow, role != "AXWindow" else { return nil }
        // Only near the window root can a content root prove its scale; an
        // embedded web area proves its own at any depth.
        if entry.depth >= 1, entry.depth <= 4, let w = entry.window?.frame, w.width > 1, w.height > 1 {
            let k = ContentScale.windowRoot(scaleRect(raw), window: scaleRect(w), depth: entry.depth,
                                            siblings: { siblingFrames(of: node) })
            if let k { return k }
        }
        if role == "AXWebArea", let host = node.parent?.frame, host.width > 1, host.height > 1 {
            return ContentScale.embedded(web: scaleRect(raw), host: scaleRect(host))
        }
        return nil
    }

    /// The frames of a node's siblings, for the weak-evidence path of the
    /// scale proof (a native view in the empty gutter means the candidate is
    /// only one pane of the window, not a scaled content root).
    static func siblingFrames(of node: AXNode) -> [ScaleRect] {
        var out: [ScaleRect] = []
        for container in [node.parent, node.node(kAXWindowAttribute)] {
            guard let c = container else { continue }
            for child in c.children where !CFEqual(child.element, node.element) {
                if let f = child.frame { out.append(scaleRect(f)) }
            }
        }
        return out
    }

    /// A frame as the scale proof wants it.
    static func scaleRect(_ r: CGRect) -> ScaleRect {
        ScaleRect(x: r.minX, y: r.minY, w: r.width, h: r.height)
    }

    /// The app's open menus, popovers, sheets and dialogs, found cheaply
    /// (a few attribute reads, no tree walk): dialog windows, sheets and
    /// popovers directly in a window, menus and popovers hanging off the
    /// app (context and pop-up menus), the open menu of the menu bar, and
    /// the container the focused element sits in. Closed menus have no
    /// frame and are left out. Never another app: everything comes from `root`.
    static func transientRoots(_ root: AXNode, windows: [AXNode]) -> [(node: AXNode, layer: String)] {
        var out: [(node: AXNode, layer: String)] = []
        func add(_ n: AXNode) {
            guard let layer = ElementContext.layer(role: n.role, subrole: n.subrole) else { return }
            guard let f = n.frame, f.width > 1, f.height > 1 else { return }
            if out.contains(where: { CFEqual($0.node.element, n.element) }) { return }
            out.append((n, layer))
        }
        root.children.forEach(add)  // context and pop-up menus
        for w in windows {
            add(w)  // a dialog or alert window
            w.children.forEach(add)  // its sheet or popover
        }
        // An open menu bar menu hangs off its selected item.
        if let bar = root.node(kAXMenuBarAttribute) {
            for item in bar.children where (item.attr(kAXSelectedAttribute) as? Bool) == true { item.children.forEach(add) }
        }
        // Focus sits in what just opened (a menu item, a popover's field).
        var p = root.focused
        for _ in 0..<16 {
            guard let n = p else { break }
            let role = n.role
            if ElementContext.layer(role: role, subrole: n.subrole) != nil {
                add(n)
                break
            }
            if role == "AXApplication" || role == "AXWindow" { break }
            p = n.parent
        }
        return out
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    static func dialogText(_ d: AXNode, title: String, maxNodes: Int = 80) -> String {
        ElementContext.dialogText(of: d, title: title, maxNodes: maxNodes)
    }

    /// The focused element of the app AX may read (`app(target:bound:)`):
    /// its role, name (title, description, placeholder, help, else its
    /// nearest named ancestor) and the dialog around it. Never a value.
    /// Call it off the main thread: an app that hangs answers late.
    public static func focus(of a: NSRunningApplication?) -> (role: String, title: String, context: String)? {
        guard let a else { return nil }
        let root = AXNode.application(pid: a.processIdentifier)
        AXUIElementSetMessagingTimeout(root.element, 0.1)
        guard let f = root.focused else { return nil }
        let role = isSecure(role: f.role, subrole: f.subrole) ? "AXSecureTextField" : reportedRole(role: f.role, subrole: f.subrole)
        var title = ElementContext.name(title: f.title, label: f.label, placeholder: f.string("AXPlaceholderValue") ?? "",
                                        help: f.string(kAXHelpAttribute) ?? "")
        var context = ""
        var p = f.parent
        var depth = 0
        while let n = p, depth < 12, n.role != "AXApplication" {
            depth += 1
            let own = n.title.isEmpty ? n.label : n.title
            if title.isEmpty, n.role != "AXWindow", !own.isEmpty { title = String(own.prefix(ElementContext.nameLimit)) }
            if context.isEmpty, ElementContext.isDialog(role: n.role, subrole: n.subrole, title: own) {
                context = dialogText(n, title: own)
            }
            if !title.isEmpty && !context.isEmpty { break }
            p = n.parent
        }
        return (role, title, context)
    }

    /// The app's on-screen window rectangles in frame pixels (the same
    /// rectangles the capture mask keeps), so the brain can check that a
    /// frame shows nothing outside them.
    public static func windowRects(of a: NSRunningApplication?, mapping: Mapping?) -> [[Int]] {
        guard let a, let m = mapping else { return [] }
        return CaptureSource.maskRects(windows: ScreenCapturer.windowBounds(pid: a.processIdentifier), mapping: m)
    }
}

extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// Plays the live agent's voice (PCM16 24 kHz mono chunks) as it streams in.
public final class VoicePlayer {
    let engine = AVAudioEngine()
    let node = AVAudioPlayerNode()
    let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24_000, channels: 1, interleaved: false)!
    var started = false
    public var onLevel: ((Double) -> Void)?

    public init() {}

    public func play(_ pcm: Data) {
        let n = pcm.count / 2
        guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(n)) else { return }
        buf.frameLength = AVAudioFrameCount(n)
        var samples = [Int16](repeating: 0, count: n)
        _ = samples.withUnsafeMutableBytes { pcm.copyBytes(to: $0) }
        let dst = buf.floatChannelData![0]
        for i in 0..<n { dst[i] = Float(Int16(littleEndian: samples[i])) / 32768 }
        onLevel?(AudioLevel.level(samples))
        if !started {
            engine.attach(node)
            engine.connect(node, to: engine.mainMixerNode, format: format)
            do { try engine.start() } catch { return }
            node.play()
            started = true
        }
        node.scheduleBuffer(buf)
    }

    /// Barge-in: drop whatever is still queued.
    public func flush() {
        guard started else { return }
        node.stop()
        node.play()
    }

    public func stop() {
        guard started else { return }
        node.stop()
        engine.stop()
        started = false
    }
}
