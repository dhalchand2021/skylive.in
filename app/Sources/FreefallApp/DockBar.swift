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
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    private var trimmed: String { state.draft.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var running: Bool { state.isTaskRunning }

    private var statusDotColor: Color {
        if state.readiness.isReady {
            return state.label == .idle ? P.landed : state.label.dot
        }
        return state.readiness.chipTone.dot
    }

    private var surfaceSolid: Bool {
        accessibility.reduceTransparency || accessibility.increaseContrast
    }

    var body: some View {
        HStack(alignment: .bottom, spacing: 8) {
            Button(action: onTogglePopover) {
                ZStack(alignment: .bottomTrailing) {
                    DropMark(size: 18)
                    Circle()
                        .fill(statusDotColor)
                        .frame(width: 8, height: 8)
                        .overlay(Circle().stroke(P.surface, lineWidth: 1))
                        .offset(x: 2, y: 1)
                        .accessibilityHidden(true)
                }
                .frame(width: 32, height: 32)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Open Freefall")
            .accessibilityLabel("Open Freefall popover. \(state.readiness.chipLabel)")

            FreefallComposer(state: state, maxLines: 6)
                .frame(maxWidth: .infinity)
                .layoutPriority(1)

            if !state.readiness.isReady {
                readinessChip
            }

            Button { state.setLive(!state.live) } label: {
                HStack(spacing: 4) {
                    Circle()
                        .fill(state.live ? P.canopy : P.ink3)
                        .frame(width: 6, height: 6)
                        .accessibilityHidden(true)
                    Text("Live")
                        .font(T.label)
                        .foregroundStyle(state.live ? P.canopyText : P.ink2)
                }
                .padding(.horizontal, 10)
                .frame(minHeight: 32)
                .background(Capsule().fill(state.live ? P.canopySoft : P.surfaceSunken))
                .overlay(Capsule().stroke(state.live ? P.canopy.opacity(0.45) : P.ink.opacity(0.22), lineWidth: 0.5))
                .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Toggle Live mode")
            .accessibilityLabel(state.live ? "Turn off Live mode" : "Turn on Live mode")

            Button { state.cycleMode() } label: {
                Text(state.mode.title)
                    .font(T.label)
                    .foregroundStyle(P.ink2)
                    .lineLimit(1)
                    .padding(.horizontal, 10)
                    .frame(minHeight: 32)
                    .background(Capsule().fill(P.surfaceSunken))
                    .overlay(Capsule().stroke(P.ink.opacity(0.22), lineWidth: 0.5))
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .help(state.mode.note + " Click to switch mode.")
            .accessibilityLabel("Input mode: \(state.mode.title)")
            .accessibilityHint(state.mode.note + " Activate to switch mode.")

            if running {
                Button { state.stop() } label: {
                    ZStack {
                        Circle().fill(P.ink.opacity(0.10))
                        RoundedRectangle(cornerRadius: 2).fill(P.cutaway).frame(width: 8, height: 8)
                            .accessibilityHidden(true)
                    }
                    .frame(width: 32, height: 32)
                    .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .help("Stop task (Esc twice)")
                .accessibilityLabel("Stop task")
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, 12)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity)
        .frame(minHeight: 56)
        .background(surface)
        .overlay(
            RoundedRectangle(cornerRadius: Theme.Radius.dockBar, style: .continuous)
                .strokeBorder(accessibility.increaseContrast ? P.ink.opacity(0.55) : P.hairlineStrong.opacity(0.85),
                              lineWidth: accessibility.increaseContrast ? 1.5 : 0.75)
        )
        .background(GeometryReader { g in
            Color.clear.preference(key: DockBarHeightKey.self, value: g.size.height)
        })
        .frame(maxHeight: .infinity, alignment: .bottom)
        .padding(.top, DockBarController.topPad)
        .padding(.bottom, DockBarController.bottomPad)
        .padding(.horizontal, DockBarController.sidePad)
        .onPreferenceChange(DockBarHeightKey.self) { onHeightChange($0) }
        .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: trimmed.isEmpty)
        .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: running)
        .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: state.live)
    }

    /// Compact readiness chip shown only when something needs attention.
    /// Tapping retries when that helps, otherwise opens the popover details.
    private var readinessChip: some View {
        let info = state.readiness.bannerInfo
        let retries = info?.action == .retry
        return Button {
            if retries { state.connect() } else { onTogglePopover() }
        } label: {
            StatusChip(label: state.readiness.chipLabel, tone: state.readiness.chipTone)
                .padding(.horizontal, 8)
                .frame(minHeight: 32)
                .background(Capsule().fill(P.surfaceSunken))
                .overlay(Capsule().stroke(P.ink.opacity(0.22), lineWidth: 0.5))
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help(info?.title ?? state.readiness.chipLabel)
        .accessibilityLabel("\(state.readiness.chipLabel). \(retries ? "Try again" : "Open details")")
    }

    @ViewBuilder private var surface: some View {
        let shape = RoundedRectangle(cornerRadius: Theme.Radius.dockBar, style: .continuous)
        if surfaceSolid {
            shape.fill(P.surface)
                .shadow(color: Color.black.opacity(0.14), radius: 10, x: 0, y: 4)
        } else {
            shape.fill(.ultraThickMaterial)
                .shadow(color: Color.black.opacity(0.18), radius: 14, x: 0, y: 6)
        }
    }
}
