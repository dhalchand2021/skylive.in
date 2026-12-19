import AppKit
import FreefallClient
import SwiftUI

/// Non-activating floating panel anchored above the macOS Dock for typing or steering anytime.
final class DockBarPanel: NSPanel {
    init(contentRect: NSRect) {
        super.init(contentRect: contentRect, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .statusBar
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        hidesOnDeactivate = false
        isMovableByWindowBackground = true
        becomesKeyOnlyIfNeeded = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
    }

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

final class DockBarController {
    static let topPad: CGFloat = 10
    static let bottomPad: CGFloat = 18
    static let sidePad: CGFloat = 18

    private let state: AppState
    private let onTogglePopover: () -> Void
    private var panel: DockBarPanel?
    private var observers: [NSObjectProtocol] = []
    private let barWidth: CGFloat = 500
    private var barHeight: CGFloat = 56

    init(state: AppState, onTogglePopover: @escaping () -> Void) {
        self.state = state
        self.onTogglePopover = onTogglePopover
    }

    deinit {
        observers.forEach { NotificationCenter.default.removeObserver($0) }
        observers.forEach { NSWorkspace.shared.notificationCenter.removeObserver($0) }
    }

    func show() {
        if panel == nil {
            let initial = targetFrame()
            let p = DockBarPanel(contentRect: initial)
            p.sharingType = state.letModelSeeFreefall ? .readOnly : .none
            let host = NSHostingView(rootView: DockBarView(
                state: state,
                onTogglePopover: onTogglePopover,
                onHeightChange: { [weak self] in self?.updateHeight($0) }
            ))
            host.frame = NSRect(origin: .zero, size: initial.size)
            host.autoresizingMask = [.width, .height]
            host.wantsLayer = true
            host.layer?.contentsScale = p.backingScaleFactor
            p.contentView = host
            panel = p
            observers.append(
                NotificationCenter.default.addObserver(
                    forName: NSApplication.didChangeScreenParametersNotification,
                    object: nil,
                    queue: .main
                ) { [weak self] _ in self?.reposition() }
            )
            observers.append(
                NSWorkspace.shared.notificationCenter.addObserver(
                    forName: NSWorkspace.activeSpaceDidChangeNotification,
                    object: nil,
                    queue: .main
                ) { [weak self] _ in self?.reposition() }
            )
        }
        reposition()
        panel?.orderFrontRegardless()
    }

    func hide() {
        panel?.orderOut(nil)
    }

    func setVisibleToCapture(_ on: Bool) {
        panel?.sharingType = on ? .readOnly : .none
    }

    func reposition() {
        guard let panel else { return }
        panel.setFrame(targetFrame(), display: true)
    }

    private func updateHeight(_ measured: CGFloat) {
        let next = max(56, min(ceil(measured), 184))
        guard abs(next - barHeight) > 0.5 else { return }
        barHeight = next
        reposition()
    }

    private func targetFrame() -> CGRect {
        let vf = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? CGRect(x: 0, y: 0, width: 1280, height: 800)
        let bar = DockBarLayout.frame(visibleFrame: vf, barSize: CGSize(width: barWidth, height: barHeight))
        return CGRect(
            x: bar.minX - Self.sidePad,
            y: bar.minY - Self.bottomPad,
            width: bar.width + Self.sidePad * 2,
            height: bar.height + Self.topPad + Self.bottomPad
        )
    }
}

private struct DockBarHeightKey: PreferenceKey {
    static let defaultValue: CGFloat = 56
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        value = max(value, nextValue())
    }
}

struct DockBarView: View {
    @ObservedObject var state: AppState
    var onTogglePopover: () -> Void
    var onHeightChange: (CGFloat) -> Void = { _ in }

    private var trimmed: String { state.draft.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var running: Bool { state.current != nil || state.label == .working || state.label == .thinking }

    private var placeholder: String {
        if state.live { return "Steer Live session, or just talk" }
        if state.current != nil { return "Steer current task" }
        return "Type an action or talk, Enter to run"
    }

    private var modeLabel: String {
        switch state.mode {
        case .dryRun: return "Dry"
        case .background: return "Bg"
        case .drive: return "Drive"
        case .guide: return "Guide"
        }
    }

    private var statusDotColor: Color {
        switch state.status {
        case .off: return P.ink3
        case .connecting: return P.hold
        case .unreachable: return P.cutaway
        case .connected: return state.label == .idle ? P.landed : state.label.dot
        }
    }

    var body: some View {
        HStack(alignment: .bottom, spacing: 8) {
            Button(action: onTogglePopover) {
                ZStack(alignment: .bottomTrailing) {
                    DropMark(size: 18)
                    Circle()
                        .fill(statusDotColor)
                        .frame(width: 6, height: 6)
                        .overlay(Circle().stroke(P.surface, lineWidth: 1))
                        .offset(x: 2, y: 1)
                }
                .frame(width: 30, height: 30)
                .contentShape(Circle())
            }
            .buttonStyle(.plain)
            .help("Open Freefall")
            .accessibilityLabel("Open Freefall popover")

            TextField(placeholder, text: $state.draft, axis: .vertical)
                .textFieldStyle(.plain)
                .font(.system(size: 14))
                .foregroundStyle(P.ink)
                .lineLimit(1...6)
                .padding(.vertical, 6)
                .accessibilityLabel("Task or steering input")
                .accessibilityHint("Press Return to send, Shift Return for a new line")
                .onKeyPress(keys: [.return], phases: .down) { press in
                    if press.modifiers.contains(.shift) { return .ignored }
                    let t = state.draft.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !t.isEmpty else { return .handled }
                    state.ask(t)
                    return .handled
                }
                .onSubmit { state.ask(state.draft) }

            if !trimmed.isEmpty {
                Button { state.ask(state.draft) } label: {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.system(size: 22))
                        .foregroundStyle(P.canopy)
                        .frame(width: 30, height: 30)
                        .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .help("Send")
                .accessibilityLabel("Send text")
                .transition(.scale.combined(with: .opacity))
            }

            if state.inputPreference.allowsVoice {
                Button {
                    if state.live {
                        state.setLive(false)
                    } else if state.listening {
                        state.stopListening()
                    } else {
                        state.startListening(autoStopOnSilence: true)
                    }
                } label: {
                    ZStack {
                        Circle().fill((state.listening || state.live) ? P.canopy : Color.clear)
                        Circle().stroke((state.listening || state.live) ? Color.clear : P.canopy, lineWidth: 1.2)
                        Image(systemName: "mic.fill")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle((state.listening || state.live) ? .white : P.canopy)
                    }
                    .frame(width: 30, height: 30)
                    .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .help(state.live ? "Stop Live" : (state.listening ? "Stop listening" : "Talk (⌃Space)"))
                .accessibilityLabel(state.live ? "Stop Live" : (state.listening ? "Stop listening" : "Talk"))
            }

            Button { state.setLive(!state.live) } label: {
                HStack(spacing: 4) {
                    Circle().fill(state.live ? P.canopy : P.ink3).frame(width: 6, height: 6)
                    Text("Live").font(T.label).foregroundStyle(state.live ? P.canopy : P.ink2)
                }
                .padding(.horizontal, 10)
                .frame(height: 28)
                .background(Capsule().fill(state.live ? P.canopySoft : P.surfaceSunken))
                .overlay(Capsule().stroke(state.live ? P.canopy.opacity(0.45) : P.hairline, lineWidth: 0.5))
                .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Toggle Live mode")
            .accessibilityLabel(state.live ? "Turn off Live mode" : "Turn on Live mode")

            Button { state.cycleMode() } label: {
                Text(modeLabel)
                    .font(T.label)
                    .foregroundStyle(P.ink2)
                    .padding(.horizontal, 10)
                    .frame(height: 28)
                    .background(Capsule().fill(P.surfaceSunken))
                    .overlay(Capsule().stroke(P.hairline, lineWidth: 0.5))
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .help(state.mode.note + " Click to switch mode.")
            .accessibilityLabel("Input mode: \(state.mode.title)")

            if running {
                Button { state.stop() } label: {
                    ZStack {
                        Circle().fill(P.ink.opacity(0.10))
                        RoundedRectangle(cornerRadius: 2).fill(P.cutaway).frame(width: 8, height: 8)
                    }
                    .frame(width: 30, height: 30)
                    .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .help("Stop task (Esc twice)")
                .accessibilityLabel("Stop task")
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, 12)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity)
        .frame(minHeight: 56)
        .background(
            RoundedRectangle(cornerRadius: 28, style: .continuous)
                .fill(.ultraThickMaterial)
                .shadow(color: Color.black.opacity(0.18), radius: 14, x: 0, y: 6)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 28, style: .continuous)
                .strokeBorder(P.hairlineStrong.opacity(0.85), lineWidth: 0.75)
        )
        .background(GeometryReader { g in
            Color.clear.preference(key: DockBarHeightKey.self, value: g.size.height)
        })
        .frame(maxHeight: .infinity, alignment: .bottom)
        .padding(.top, DockBarController.topPad)
        .padding(.bottom, DockBarController.bottomPad)
        .padding(.horizontal, DockBarController.sidePad)
        .onPreferenceChange(DockBarHeightKey.self) { onHeightChange($0) }
        .animation(Theme.Motion.snappy, value: trimmed.isEmpty)
        .animation(Theme.Motion.snappy, value: running)
        .animation(Theme.Motion.snappy, value: state.live)
    }
}
