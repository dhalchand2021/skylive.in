import ApplicationServices
import CoreGraphics
import Darwin
import Foundation
import FreefallCore

/// Where OS events go.
public enum PostTarget: Hashable, Sendable {
    /// The HID event stream (drive mode): moves the real pointer.
    case system
    /// One process (background mode): the real pointer does not move.
    case process(pid_t)
}

public protocol EventPoster: AnyObject {
    func post(_ e: OSEvent, to target: PostTarget) throws
}

public enum PostError: Error, CustomStringConvertible, Equatable {
    case createFailed(String)
    case noPostAccess
    public var description: String {
        switch self {
        case .createFailed(let k): return "could not create \(k) event"
        case .noPostAccess: return "no permission to post events (Accessibility)"
        }
    }
}

/// Records events instead of posting them (dry-run and tests).
public final class RecordingPoster: EventPoster {
    public private(set) var log: [(OSEvent, PostTarget)] = []
    public init() {}
    public func post(_ e: OSEvent, to target: PostTarget) throws { log.append((e, target)) }
    public func clear() { log.removeAll() }
}

/// Builds CGEvents tagged with `Freefall.eventTag` and posts them.
public final class CGEventPoster: EventPoster {
    struct DeltaTrack {
        var origin: CGPoint
        var sentX: Int64 = 0
        var sentY: Int64 = 0
    }

    let source: CGEventSource?
    /// Last position we sent to each target, used for button events without coordinates
    /// and for interpolating visible drags.
    var lastPoint: [PostTarget: CGPoint] = [:]
    /// Origin and cumulative integer delta emitted per target so multi-segment fractional
    /// drags/moves (e.g. an 8-step 3 pt drag) accumulate exact integer deltas without drift.
    var deltaTrack: [PostTarget: DeltaTrack] = [:]
    /// Last logical target while the system cursor is hidden (Pointer Lock).
    /// Set on the first hidden `move` so relative sweeps do not jump from an old cursor position.
    var lockedAnchor: CGPoint?

    /// `CGCursorIsVisible` is marked unavailable in newer macOS Swift headers but
    /// remains exported by CoreGraphics to detect Pointer Lock / hidden-cursor states.
    private static let cursorIsVisibleFn: (@convention(c) () -> UInt32)? = {
        guard let handle = dlopen("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics", RTLD_LAZY),
              let sym = dlsym(handle, "CGCursorIsVisible")
        else { return nil }
        return unsafeBitCast(sym, to: (@convention(c) () -> UInt32).self)
    }()

    static func systemCursorVisible() -> Bool {
        guard let fn = cursorIsVisibleFn else { return true }
        return fn() != 0
    }

    /// Replaceable seams so tests stay offline (no real cursor checks or OS posting).
    var cursorVisible: () -> Bool = { CGEventPoster.systemCursorVisible() }
    var systemCursorLocation: () -> CGPoint = { CGEvent(source: nil)?.location ?? .zero }
    var sleepMicros: (useconds_t) -> Void = { usleep($0) }
    var deliverEvent: ((CGEvent, PostTarget) -> Void)?

    /// Cap each relative motion step so pointer-locked clients (e.g. cloud game SDKs
    /// that clamp single-event deltas to ±127) do not clip large sweeps.
    static let maxRelativeStep: Int64 = 40
    static let relativeStepSleepMs: Int = 12

    public init() {
        source = CGEventSource(stateID: .privateState)
        source?.userData = Freefall.eventTag
        // Let our events through right after real user input.
        source?.localEventsSuppressionInterval = 0
    }

    public static var canPost: Bool { CGPreflightPostEventAccess() }

    /// kCGMouseEventWindowUnderMousePointer(ThatCanHandleThisEvent).
    static let windowUnderPointer = CGEventField(rawValue: 91)!
    static let windowThatCanHandle = CGEventField(rawValue: 92)!
    /// kCGEventUnacceleratedPointerMovementX/Y, read by Chromium when a page
    /// requests Pointer Lock with `unadjustedMovement: true`.
    static let unacceleratedDeltaX = CGEventField(rawValue: 170)!
    static let unacceleratedDeltaY = CGEventField(rawValue: 171)!

    /// The target app's on-screen window under `p`, else its frontmost normal window.
    public static func windowID(pid: pid_t, at p: CGPoint) -> CGWindowID? {
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return nil
        }
        var fallback: CGWindowID?
        for w in info {
            guard (w[kCGWindowOwnerPID as String] as? pid_t) == pid, (w[kCGWindowLayer as String] as? Int) == 0,
                let id = w[kCGWindowNumber as String] as? CGWindowID,
                let b = w[kCGWindowBounds as String] as? [String: CGFloat]
            else { continue }
            let r = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
            if r.contains(p) { return id }
            if fallback == nil { fallback = id }
        }
        return fallback
    }

    func tag(_ ev: CGEvent, flags: UInt64) {
        ev.setIntegerValueField(.eventSourceUserData, value: Freefall.eventTag)
        ev.flags = CGEventFlags(rawValue: flags)
    }

    func deliver(_ ev: CGEvent, _ target: PostTarget) {
        if let custom = deliverEvent {
            custom(ev, target)
            return
        }
        switch target {
        case .system: ev.post(tap: .cghidEventTap)
        case .process(let pid): ev.postToPid(pid)
        }
    }

    static func setMouseDeltas(_ ev: CGEvent, dx: Int64, dy: Int64) {
        ev.setIntegerValueField(.mouseEventDeltaX, value: dx)
        ev.setIntegerValueField(.mouseEventDeltaY, value: dy)
        ev.setIntegerValueField(unacceleratedDeltaX, value: dx)
        ev.setIntegerValueField(unacceleratedDeltaY, value: dy)
    }

    static func splitRelativeSteps(dx: Int64, dy: Int64, maxStep: Int64 = maxRelativeStep) -> [(Int64, Int64)] {
        if dx == 0 && dy == 0 { return [] }
        let span = max(abs(dx), abs(dy))
        let count = max(1, Int((Double(span) / Double(max(1, maxStep))).rounded(.up)))
        var steps: [(Int64, Int64)] = []
        steps.reserveCapacity(count)
        var sentX: Int64 = 0
        var sentY: Int64 = 0
        for i in 1...count {
            let nextX = Int64((Double(dx) * Double(i) / Double(count)).rounded())
            let nextY = Int64((Double(dy) * Double(i) / Double(count)).rounded())
            let stepX = nextX - sentX
            let stepY = nextY - sentY
            sentX = nextX
            sentY = nextY
            if stepX != 0 || stepY != 0 {
                steps.append((stepX, stepY))
            }
        }
        return steps
    }

    func mouseTypes(_ b: MouseButton) -> (down: CGEventType, up: CGEventType, drag: CGEventType, cg: CGMouseButton) {
        switch b {
        case .left: return (.leftMouseDown, .leftMouseUp, .leftMouseDragged, .left)
        case .right: return (.rightMouseDown, .rightMouseUp, .rightMouseDragged, .right)
        case .middle: return (.otherMouseDown, .otherMouseUp, .otherMouseDragged, .center)
        }
    }

    func currentPoint(_ target: PostTarget) -> CGPoint {
        if let p = lastPoint[target] { return p }
        return systemCursorLocation()
    }

    func resetDeltaTrack(at point: CGPoint, for target: PostTarget) {
        deltaTrack[target] = DeltaTrack(origin: point)
    }

    func consumeDelta(to point: CGPoint, for target: PostTarget, fallbackOrigin: CGPoint) -> (Int64, Int64) {
        var track = deltaTrack[target] ?? DeltaTrack(origin: fallbackOrigin)
        let targetX = Int64((point.x - track.origin.x).rounded())
        let targetY = Int64((point.y - track.origin.y).rounded())
        let dx = targetX - track.sentX
        let dy = targetY - track.sentY
        track.sentX = targetX
        track.sentY = targetY
        deltaTrack[target] = track
        return (dx, dy)
    }

    private var downStrokes: [String: KeyStroke] = [:]

    func postMouseEvent(type: CGEventType, kind: OSEvent.Kind, at position: CGPoint, button: CGMouseButton,
                        clickState: Int, flags: UInt64, dx: Int64 = 0, dy: Int64 = 0, to target: PostTarget) throws
    {
        guard let ev = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: position, mouseButton: button) else {
            throw PostError.createFailed(kind.rawValue)
        }
        if kind == .mouseDown || kind == .mouseUp {
            ev.setIntegerValueField(.mouseEventClickState, value: Int64(clickState))
        }
        if kind == .mouseMove || kind == .mouseDrag {
            Self.setMouseDeltas(ev, dx: dx, dy: dy)
        }
        if case .process(let pid) = target, let wid = Self.windowID(pid: pid, at: position) {
            // Events posted to a process skip the window server's hit test;
            // without a window number AppKit cannot route the click.
            ev.setIntegerValueField(Self.windowUnderPointer, value: Int64(wid))
            ev.setIntegerValueField(Self.windowThatCanHandle, value: Int64(wid))
        }
        tag(ev, flags: flags)
        deliver(ev, target)
    }

    public func post(_ e: OSEvent, to target: PostTarget) throws {
        let point = (e.x != nil && e.y != nil) ? CGPoint(x: e.x!, y: e.y!) : currentPoint(target)
        if e.kind != .mouseMove && e.kind != .sleep {
            lockedAnchor = nil
        }
        switch e.kind {
        case .sleep:
            if e.ms > 0 { sleepMicros(useconds_t(e.ms) * 1000) }
        case .mouseMove:
            let t = mouseTypes(e.button)
            if target == .system && !cursorVisible() {
                // Pointer Lock / hidden cursor: keep event coordinates at the locked
                // cursor location and deliver relative movement via delta fields.
                if lockedAnchor == nil {
                    lockedAnchor = point
                    lastPoint[target] = point
                    resetDeltaTrack(at: point, for: target)
                    return
                }
                let (totalDX, totalDY) = consumeDelta(to: point, for: target, fallbackOrigin: lockedAnchor!)
                lockedAnchor = point
                lastPoint[target] = point
                let steps = Self.splitRelativeSteps(dx: totalDX, dy: totalDY)
                for (index, step) in steps.enumerated() {
                    try postMouseEvent(type: .mouseMoved, kind: .mouseMove, at: systemCursorLocation(), button: t.cg,
                                       clickState: e.clickState, flags: e.flags, dx: step.0, dy: step.1, to: target)
                    if index + 1 < steps.count {
                        sleepMicros(useconds_t(Self.relativeStepSleepMs) * 1000)
                    }
                }
                return
            }
            lockedAnchor = nil
            let dx: Int64
            let dy: Int64
            if deltaTrack[target] == nil {
                resetDeltaTrack(at: point, for: target)
                dx = 0
                dy = 0
            } else {
                (dx, dy) = consumeDelta(to: point, for: target, fallbackOrigin: point)
            }
            try postMouseEvent(type: .mouseMoved, kind: .mouseMove, at: point, button: t.cg,
                               clickState: e.clickState, flags: e.flags, dx: dx, dy: dy, to: target)
            lastPoint[target] = point
        case .mouseDrag:
            let t = mouseTypes(e.button)
            let prev = lastPoint[target] ?? systemCursorLocation()
            let (totalDX, totalDY) = consumeDelta(to: point, for: target, fallbackOrigin: prev)
            let locked = target == .system && !cursorVisible()
            let steps = Self.splitRelativeSteps(dx: totalDX, dy: totalDY)
            if steps.isEmpty {
                let pos = locked ? systemCursorLocation() : point
                try postMouseEvent(type: t.drag, kind: .mouseDrag, at: pos, button: t.cg,
                                   clickState: e.clickState, flags: e.flags, to: target)
            } else {
                for (index, step) in steps.enumerated() {
                    let frac = CGFloat(index + 1) / CGFloat(steps.count)
                    let pos = locked ? systemCursorLocation()
                        : (index + 1 == steps.count ? point
                            : CGPoint(x: prev.x + (point.x - prev.x) * frac, y: prev.y + (point.y - prev.y) * frac))
                    try postMouseEvent(type: t.drag, kind: .mouseDrag, at: pos, button: t.cg,
                                       clickState: e.clickState, flags: e.flags, dx: step.0, dy: step.1, to: target)
                    if index + 1 < steps.count {
                        sleepMicros(useconds_t(Self.relativeStepSleepMs) * 1000)
                    }
                }
            }
            lastPoint[target] = point
        case .mouseDown, .mouseUp:
            let t = mouseTypes(e.button)
            let type: CGEventType = e.kind == .mouseDown ? t.down : t.up
            try postMouseEvent(type: type, kind: e.kind, at: point, button: t.cg,
                               clickState: e.clickState, flags: e.flags, to: target)
            lastPoint[target] = point
            resetDeltaTrack(at: point, for: target)
        case .keyDown, .keyUp:
            // Character keys follow the user's layout (AZERTY code 0 is "q").
            guard let key = e.key, let stroke = downStrokes[key] ?? KeyboardLayout.shared.resolveStroke(key),
                let ev = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(stroke.code), keyDown: e.kind == .keyDown)
            else { throw PostError.createFailed(e.kind.rawValue) }
            tag(ev, flags: e.flags | stroke.flags)
            deliver(ev, target)
            downStrokes[key] = e.kind == .keyDown ? stroke : nil
        case .unicode:
            let units = Array((e.text ?? "").utf16)
            for down in [true, false] {
                guard let ev = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down) else {
                    throw PostError.createFailed("unicode")
                }
                units.withUnsafeBufferPointer { ev.keyboardSetUnicodeString(stringLength: units.count, unicodeString: $0.baseAddress) }
                tag(ev, flags: e.flags)
                deliver(ev, target)
            }
        case .scroll:
            guard let ev = CGEvent(scrollWheelEvent2Source: source, units: .line, wheelCount: 2, wheel1: Int32(e.dy), wheel2: Int32(e.dx), wheel3: 0) else {
                throw PostError.createFailed("scroll")
            }
            ev.location = point
            tag(ev, flags: e.flags)
            deliver(ev, target)
        }
    }
}
