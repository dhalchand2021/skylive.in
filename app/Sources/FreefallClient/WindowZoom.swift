import AppKit
import FreefallCore

/// Read only window geometry and the native close control. No window titles
/// or Accessibility text are included in the result.
struct ZoomWindow {
    let id: UInt32
    let pid: pid_t
    let name: String
    let bounds: CGRect

    static func visible() -> [ZoomWindow]? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] else { return nil }
        return list.compactMap { w in
            guard w[kCGWindowLayer as String] as? Int == 0,
                  let id = w[kCGWindowNumber as String] as? UInt32,
                  let pid = w[kCGWindowOwnerPID as String] as? pid_t, pid != getpid(),
                  let name = w[kCGWindowOwnerName as String] as? String, !name.isEmpty,
                  let b = w[kCGWindowBounds as String] as? NSDictionary,
                  let r = CGRect(dictionaryRepresentation: b as CFDictionary),
                  r.width >= 70, r.height >= 40, (w[kCGWindowAlpha as String] as? Double ?? 1) > 0 else { return nil }
            return ZoomWindow(id: id, pid: pid, name: name, bounds: r)
        }
    }

    static func matches(_ request: String, in windows: [ZoomWindow]) -> [ZoomWindow] {
        let words = request.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter { !$0.isEmpty }.joined(separator: " ")
        let candidates = windows.filter { window in
            let name = window.name.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted)
                .filter { !$0.isEmpty }.joined(separator: " ")
            return name.count >= 2 && " \(words) ".contains(" \(name) ")
        }
        return candidates.filter { w in
            !candidates.contains { $0.name.count > w.name.count && $0.name.localizedCaseInsensitiveContains(w.name) }
        }
    }

    /// Use the center of the native control only if the system hit test
    /// identifies that exact button. An occluding window must not receive input.
    func closeButton() -> (window: AXNode, button: AXNode, rect: CGRect)? {
        let app = AXNode.application(pid: pid)
        AXUIElementSetMessagingTimeout(app.element, 0.3)
        for window in app.windows {
            guard let r = window.frame, abs(r.minX - bounds.minX) < 3, abs(r.minY - bounds.minY) < 3,
                  abs(r.width - bounds.width) < 3, abs(r.height - bounds.height) < 3,
                  let button = window.node(kAXCloseButtonAttribute), button.enabled,
                  let rect = button.frame, bounds.contains(rect),
                  let hit = AXNode.systemWide.element(at: CGPoint(x: rect.midX, y: rect.midY)),
                  hit.pid == pid, CFEqual(hit.element, button.element) else { continue }
            return (window, button, rect)
        }
        return nil
    }

    func region(_ layout: OverviewLayout) -> [Int]? {
        guard let tile = layout.tiles.first(where: { $0.display.contains(bounds.midX, bounds.midY) }) else { return nil }
        let d = tile.display, r = tile.rect
        let box = bounds.insetBy(dx: -12, dy: -12)
        let sx = r.width / d.widthPt, sy = r.height / d.heightPt
        let rect = CGRect(x: r.minX + (box.minX - d.x) * sx, y: r.minY + (box.minY - d.y) * sy,
                          width: box.width * sx, height: box.height * sy).integral.intersection(r)
        guard !rect.isEmpty else { return nil }
        return [Int(rect.minX), Int(rect.minY), Int(rect.width), Int(rect.height)]
    }

    static func query(_ q: AXQuery, layout: OverviewLayout, binding: inout CloseBinding?, pressed: CloseBinding?) -> AXResult {
        var reply = AXResult(queryID: q.query_id, app: nil, elements: [], frame: [layout.width, layout.height])
        reply.zoom_status = "unavailable"
        guard layout.matches(Displays.all()) else { return reply }
        if let id = q.zoom_check {
            guard let list = CGWindowListCopyWindowInfo(.optionAll, kCGNullWindowID) as? [[String: Any]],
                  !list.isEmpty else { return reply }
            guard let pressed, pressed.original.id == id else { return reply }
            let entry = list.first { $0[kCGWindowNumber as String] as? UInt32 == id }
            if entry == nil {
                reply.zoom_status = "closed"
            } else if entry?[kCGWindowIsOnscreen as String] as? Bool == true {
                reply.zoom_status = "present"
            } else {
                reply.zoom_status = pressed.offscreenStatus()
            }
            return reply
        }
        guard let task = q.zoom_request, let list = visible() else { return reply }
        let windows = matches(task, in: list)
        guard windows.count == 1, let window = windows.first, let rect = window.region(layout) else {
            reply.zoom_status = windows.isEmpty ? "missing" : "ambiguous"
            return reply
        }
        reply.zoom_status = "found"
        reply.zoom_id = window.id
        reply.app = window.name
        reply.windows = [rect]
        if let control = window.closeButton(), let p = layout.mapping.toShot(control.rect.midX, control.rect.midY) {
            binding = CloseBinding(original: window, element: control.window, x: p.x, y: p.y)
            reply.zoom_close = [p.x, p.y]
        }
        return reply
    }

    /// The original point authenticates the proposed command. It is never
    /// used as the destination of a mouse event after planning.
    struct CloseBinding {
        let original: ZoomWindow
        let element: AXNode
        let x: Int
        let y: Int

        func accepts(_ id: UInt32, _ command: Command) -> Bool {
            id == original.id && command == .click(x: x, y: y, button: .left, count: 1)
        }

        // A closed window may leave an off-screen WindowServer record.
        // Require positive AX evidence as well, never just a missing screenshot.
        func offscreenStatus() -> String {
            let app = AXNode.application(pid: original.pid)
            AXUIElementSetMessagingTimeout(app.element, 0.3)
            let windows = app.attr(kAXWindowsAttribute) as? [AXUIElement]
            var value: CFTypeRef?
            let result = AXUIElementCopyAttributeValue(element.element, kAXMinimizedAttribute as CFString, &value)
            return Self.status(listed: windows?.contains { CFEqual($0, element.element) },
                               minimized: value as? Bool, invalid: result == .invalidUIElement)
        }

        static func status(listed: Bool?, minimized: Bool?, invalid: Bool) -> String {
            if minimized == true { return "minimized" }
            if listed == true { return "present" }
            if listed == false && invalid { return "retired" }
            return "unavailable"
        }

        func press(active: () -> Bool) -> ExecOutcome {
            guard let list = ZoomWindow.visible() else {
                return ExecOutcome(ok: false, error: "window_list_unavailable", via: "none")
            }
            return original.revalidate(in: list, resolve: { current in
                guard let live = current.closeButton(), CFEqual(live.window.element, element.element),
                      live.button.actions.contains(kAXPressAction) else { return nil }
                return { live.button.perform(kAXPressAction) }
            }, active: active)
        }
    }

    func revalidate(in list: [ZoomWindow], resolve: (ZoomWindow) -> (() -> Bool)?,
                    active: () -> Bool) -> ExecOutcome {
        let candidates = list.filter { $0.name == name }
        guard candidates.count == 1, let live = candidates.first, live.id == id, live.pid == pid else {
            return ExecOutcome(ok: false, error: "close_target_changed", via: "none")
        }
        guard let press = resolve(live) else {
            return ExecOutcome(ok: false, error: "close_button_unverified", via: "none")
        }
        guard active() else { return ExecOutcome(ok: false, error: "stopped", via: "none") }
        // An AX error may still mean the app received the press. Never retry
        // with a coordinate click, which could land on the window underneath.
        let ok = press()
        return ExecOutcome(ok: ok, error: ok ? nil : "close_press_failed", via: "ax-press")
    }
}
