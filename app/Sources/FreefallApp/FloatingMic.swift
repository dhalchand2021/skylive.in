import AppKit
import Combine
import SwiftUI

/// An accessory window that leaves typing and focus with the app underneath.
final class FloatingMicPanel: NSPanel {
    private let defaults: UserDefaults
    private let state: AppState
    private let openSettings: () -> Void
    private var displayTimer: Timer?
    private var activeDisplay: CGDirectDisplayID?
    private var visibleArea = NSRect.zero
    private var pressedAt: NSPoint?
    private enum Control: Equatable { case mic, stop(String), settings }
    private var pressedControl: Control?
    private var pressedOrigin = NSPoint.zero
    private var dragged = false
    private var taskChanges: AnyCancellable?
    static let buttonWidth: CGFloat = 32
    static let inset: CGFloat = 3
    static func size(hasTask: Bool) -> NSSize {
        NSSize(width: buttonWidth * (hasTask ? 3 : 2) + inset * 2, height: buttonWidth + inset * 2)
    }

    init(state: AppState, openCommands: @escaping () -> Void, openSettings: @escaping () -> Void, hide: @escaping () -> Void) {
        defaults = state.defaults
        self.openSettings = openSettings
        self.state = state
        super.init(contentRect: NSRect(origin: .zero, size: Self.size(hasTask: state.current != nil)),
                   styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        title = "Freefall microphone"
        setAccessibilityLabel(title)
        level = .floating
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
        contentView = MicHost(rootView: FloatingMicView(state: state, openCommands: openCommands, openSettings: openSettings, hide: hide))
        taskChanges = state.$tasks.map { $0.contains { $0.state == "active" } }
            .removeDuplicates().sink { [weak self] hasTask in
                self?.resize(hasTask: hasTask)
            }
    }

    private func resize(hasTask: Bool) {
        let size = Self.size(hasTask: hasTask)
        guard frame.size != size else { return }
        pressedControl = nil
        guard pressedAt == nil else { return }
        let origin = frame.origin
        setFrame(NSRect(origin: origin, size: size), display: true)
        if activeDisplay != nil {
            placeOnDisplay(at: origin, force: true)
        }
    }

    static func origin(in area: NSRect, size: NSSize, saved: [Double]?) -> NSPoint {
        let dx = max(0, area.width - size.width), dy = max(0, area.height - size.height)
        guard let saved, saved.count == 2, saved.allSatisfy({ $0.isFinite && (0...1).contains($0) }) else {
            return NSPoint(x: area.minX + max(0, dx - 16), y: area.minY + max(0, dy - 16))
        }
        return NSPoint(x: area.minX + dx * saved[0], y: area.minY + dy * saved[1])
    }

    static func relative(_ point: NSPoint, in area: NSRect, size: NSSize) -> [Double] {
        [min(1, max(0, (point.x - area.minX) / max(1, area.width - size.width))),
         min(1, max(0, (point.y - area.minY) / max(1, area.height - size.height)))]
    }

    private func placeOnDisplay(at point: NSPoint, saveDrag: Bool = false, force: Bool = false) {
        guard let display = NSScreen.screens.first(where: { $0.frame.contains(point) }) ?? screen ?? NSScreen.main,
              let id = display.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber else { return }
        let area = display.visibleFrame
        guard force || saveDrag || id.uint32Value != activeDisplay || area != visibleArea else { return }
        guard let uuid = CGDisplayCreateUUIDFromDisplayID(id.uint32Value)?.takeRetainedValue() else { return }
        let key = "floatingMicPosition." + (CFUUIDCreateString(nil, uuid) as String)
        if saveDrag { defaults.set(Self.relative(frame.origin, in: area, size: frame.size), forKey: key) }
        activeDisplay = id.uint32Value
        visibleArea = area
        setFrameOrigin(Self.origin(in: area, size: frame.size, saved: defaults.array(forKey: key) as? [Double]))
    }

    func showOnCurrentDisplay() {
        activeDisplay = nil
        resize(hasTask: state.current != nil)
        placeOnDisplay(at: NSEvent.mouseLocation)
        orderFrontRegardless()
        displayTimer?.invalidate()
        let timer = Timer.scheduledTimer(withTimeInterval: 0.7, repeats: true) { [weak self] _ in
            guard let self, self.isVisible, self.pressedAt == nil else { return }
            self.placeOnDisplay(at: NSEvent.mouseLocation)
        }
        timer.tolerance = 0.2
        displayTimer = timer
    }

    override func orderOut(_ sender: Any?) {
        displayTimer?.invalidate()
        displayTimer = nil
        pressedAt = nil
        super.orderOut(sender)
    }

    private func control(at x: CGFloat) -> Control {
        if x >= frame.width - Self.inset - Self.buttonWidth { return .settings }
        if x >= Self.inset + Self.buttonWidth, let task = state.current { return .stop(task.id) }
        return .mic
    }

    override func sendEvent(_ event: NSEvent) {
        switch event.type {
        case .leftMouseDown where !event.modifierFlags.contains(.control):
            pressedAt = convertPoint(toScreen: event.locationInWindow)
            pressedControl = control(at: event.locationInWindow.x)
            pressedOrigin = frame.origin
            dragged = false
        case .leftMouseDragged, .leftMouseUp:
            guard let start = pressedAt else { super.sendEvent(event); return }
            let point = convertPoint(toScreen: event.locationInWindow)
            let dx = point.x - start.x, dy = point.y - start.y
            dragged = dragged || hypot(dx, dy) >= 4
            if dragged { setFrameOrigin(NSPoint(x: pressedOrigin.x + dx, y: pressedOrigin.y + dy)) }
            if event.type == .leftMouseUp {
                pressedAt = nil
                if dragged { placeOnDisplay(at: point, saveDrag: true) }
                else if frame.contains(point), let pressedControl, pressedControl == control(at: event.locationInWindow.x) {
                    switch pressedControl {
                    case .mic: state.toggleFloatingMic()
                    case .stop: state.stop()
                    case .settings: openSettings()
                    }
                }
                pressedControl = nil
                resize(hasTask: state.current != nil)
            }
        default:
            super.sendEvent(event)
        }
    }

    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

private final class MicHost: NSHostingView<FloatingMicView> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

struct FloatingMicView: View {
    @ObservedObject var state: AppState
    let openCommands: () -> Void
    let openSettings: () -> Void
    let hide: () -> Void
    @ViewState private var level = 0.0

    private var micSymbol: String {
        if state.listening || state.live { return "mic.fill" }
        if state.floatingRequested { return "hourglass" }
        if state.floatingMicProblem != nil { return "exclamationmark.triangle.fill" }
        return "mic.slash.fill"
    }

    var body: some View {
        HStack(spacing: 0) {
            Button {
                state.toggleFloatingMic()
            } label: {
                ZStack {
                    Circle().fill(state.listening || state.live ? P.canopy : P.surfaceSunken)
                    Image(systemName: micSymbol)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(state.listening || state.live ? Color.black : P.ink)
                }
                .frame(width: 26, height: 26)
                .frame(width: FloatingMicPanel.buttonWidth, height: FloatingMicPanel.buttonWidth)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(state.floatingMicAction)
            .accessibilityValue(state.floatingMicLabel)
            .help(state.floatingMicHelp)
            if let task = state.current {
                Button { state.stop() } label: {
                    Image(systemName: "stop.fill")
                        .font(T.label).foregroundStyle(P.cutaway)
                        .frame(width: FloatingMicPanel.buttonWidth, height: FloatingMicPanel.buttonWidth)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Stop task")
                .help("Stop “\(task.title)” and end voice capture")
            }
            Button(action: openSettings) {
                Image(systemName: "gearshape")
                    .foregroundStyle(P.ink2)
                    .frame(width: FloatingMicPanel.buttonWidth, height: FloatingMicPanel.buttonWidth)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Freefall Settings")
            .help("Open Freefall Settings")
        }
        .padding(FloatingMicPanel.inset)
        .background(P.surface, in: Capsule())
        .overlay {
            Capsule().strokeBorder(state.listening ? P.canopy.opacity(0.35 + level * 0.65) : P.hairlineStrong,
                                   lineWidth: state.listening ? 1 + level * 2 : 0.7)
                .allowsHitTesting(false)
        }
        .contextMenu {
            Button("Settings…", action: openSettings)
            Button("Open command window", action: openCommands)
            Button("Hide floating mic", action: hide)
        }
        .clipShape(Capsule(style: .circular))
        .onReceive(state.inputLevel.throttle(for: .milliseconds(90), scheduler: RunLoop.main, latest: true)) {
            if level != $0 { level = $0 }
        }
    }
}
