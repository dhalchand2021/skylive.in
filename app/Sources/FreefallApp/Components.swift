import FreefallClient
import FreefallCore
import SwiftUI

typealias P = Theme.Palette
typealias T = Theme.Typography

/// The Drop as a brand mark.
struct DropMark: View {
    var size: CGFloat = 16
    var body: some View {
        DropShape().fill(Theme.Gradient.body(for: .idle))
            .overlay(DropShape().stroke(.white.opacity(0.9), lineWidth: 1))
            .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

struct Keycap: View {
    let text: String
    var lit = false
    var wide = false
    var body: some View {
        Text(text)
            .font(T.mono)
            .foregroundStyle(P.ink2)
            .padding(.horizontal, 6)
            .frame(minWidth: wide ? 64 : nil)
            .frame(height: 20)
            .background(RoundedRectangle(cornerRadius: 5).fill(P.surface))
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(lit ? P.canopy : P.hairlineStrong, lineWidth: lit ? 1.5 : 0.5))
    }
}

// MARK: - Status presentation

/// A small status label: colour dot + SF Symbol shape + plain words, so it is
/// never colour-only. Decoration is hidden from VoiceOver; the spoken label is
/// plain text.
struct StatusChip: View {
    enum Tone {
        case neutral, info, active, success, warning, error, paused

        var dot: Color {
            switch self {
            case .neutral: return P.ink3
            case .info: return P.sky
            case .active: return P.canopy
            case .success: return P.landed
            case .warning, .paused: return P.hold
            case .error: return P.cutaway
            }
        }

        var symbol: String {
            switch self {
            case .neutral: return "minus"
            case .info: return "info"
            case .active: return "play.fill"
            case .success: return "checkmark"
            case .warning: return "exclamationmark.triangle.fill"
            case .error: return "xmark"
            case .paused: return "pause.fill"
            }
        }

        var text: Color {
            switch self {
            case .neutral, .info: return P.ink2
            case .active: return P.canopyText
            case .success: return P.landedText
            case .warning, .paused: return P.holdText
            case .error: return P.cutawayText
            }
        }
    }

    let label: String
    var tone: Tone = .neutral
    var spokenLabel: String? = nil

    var body: some View {
        HStack(spacing: 5) {
            Circle()
                .fill(tone.dot)
                .frame(width: 8, height: 8)
                .accessibilityHidden(true)
            Image(systemName: tone.symbol)
                .font(.system(size: 9, weight: .bold))
                .foregroundStyle(tone.text)
                .accessibilityHidden(true)
            Text(label)
                .font(T.caption)
                .foregroundStyle(tone.text)
                .lineLimit(1)
        }
        .fixedSize(horizontal: true, vertical: false)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spokenLabel ?? label)
    }
}

/// A calm card for one connection or readiness message: icon, short title,
/// optional single-sentence detail, at most one 32pt primary action, and an
/// optional quiet Details disclosure for the diagnostic text.
struct StatusBanner: View {
    enum Style {
        case info, warning, error, success, progress

        var symbol: String {
            switch self {
            case .info: return "info.circle.fill"
            case .warning: return "exclamationmark.triangle.fill"
            case .error: return "exclamationmark.triangle.fill"
            case .success: return "checkmark.circle.fill"
            case .progress: return "hourglass"
            }
        }

        var tint: Color {
            switch self {
            case .info: return P.sky
            case .warning: return P.hold
            case .error: return P.cutaway
            case .success: return P.landed
            case .progress: return P.canopy
            }
        }

        var border: Color {
            switch self {
            case .error: return P.cutaway.opacity(0.35)
            case .warning: return P.hold.opacity(0.40)
            case .success: return P.landed.opacity(0.35)
            case .info, .progress: return P.hairlineStrong
            }
        }
    }

    let title: String
    var detail: String? = nil
    var diagnostic: String? = nil
    var style: Style = .info
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil
    @State private var detailsOpen = false
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    private var hasDiagnostic: Bool {
        if let diagnostic, !diagnostic.isEmpty { return true }
        return false
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 8) {
                Group {
                    if style == .progress {
                        ProgressView().controlSize(.mini)
                    } else {
                        Image(systemName: style.symbol)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(style.tint)
                    }
                }
                .frame(width: 16, height: 16)
                .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(T.label)
                        .foregroundStyle(P.ink)
                        .fixedSize(horizontal: false, vertical: true)
                    if let detail, !detail.isEmpty {
                        Text(detail)
                            .font(T.callout)
                            .foregroundStyle(P.ink2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 0)
            }
            if actionTitle != nil || hasDiagnostic {
                HStack(spacing: 8) {
                    if let actionTitle, let action {
                        Button(actionTitle, action: action)
                            .buttonStyle(PrimaryButton(minHeight: 32))
                    }
                    if hasDiagnostic {
                        Button {
                            withAnimation(accessibility.reduceMotion ? nil : Theme.Motion.snappy) {
                                detailsOpen.toggle()
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Text("Details")
                                Image(systemName: detailsOpen ? "chevron.up" : "chevron.down")
                                    .font(.system(size: 9, weight: .semibold))
                                    .accessibilityHidden(true)
                            }
                        }
                        .buttonStyle(QuietButton(minHeight: 32))
                        .accessibilityLabel("Technical details")
                        .accessibilityHint(detailsOpen ? "Hides technical details" : "Shows technical details")
                        .accessibilityValue(detailsOpen ? "Expanded" : "Collapsed")
                    }
                    Spacer(minLength: 0)
                }
            }
            if detailsOpen, let diagnostic, !diagnostic.isEmpty {
                Text(diagnostic)
                    .font(T.mono)
                    .foregroundStyle(P.ink2)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: Theme.Radius.row).fill(P.surface))
                    .overlay(RoundedRectangle(cornerRadius: Theme.Radius.row).stroke(P.hairline, lineWidth: 0.5))
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(style.border, lineWidth: 0.5))
        .accessibilityElement(children: .contain)
    }
}

/// A compact inline error message with an optional recovery action, dismiss, or expandable technical details.
struct InlineNotice: View {
    let message: String
    var diagnostic: String? = nil
    var symbol: String = "exclamationmark.triangle.fill"
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil
    var onDismiss: (() -> Void)? = nil
    @State private var detailsOpen = false
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    private var hasDiagnostic: Bool {
        if let diagnostic, !diagnostic.isEmpty { return true }
        return false
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: symbol)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(P.cutawayText)
                    .accessibilityHidden(true)
                Text(message)
                    .font(T.callout)
                    .foregroundStyle(P.cutawayText)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                if let actionTitle, let action {
                    Button(actionTitle, action: action)
                        .buttonStyle(QuietButton(minHeight: 28))
                }
                if let onDismiss {
                    Button("Dismiss", action: onDismiss)
                        .buttonStyle(QuietButton(minHeight: 28))
                        .accessibilityLabel("Dismiss message")
                }
            }
            if hasDiagnostic {
                Button {
                    withAnimation(accessibility.reduceMotion ? nil : Theme.Motion.snappy) {
                        detailsOpen.toggle()
                    }
                } label: {
                    HStack(spacing: 4) {
                        Text("Details")
                        Image(systemName: detailsOpen ? "chevron.up" : "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .accessibilityHidden(true)
                    }
                }
                .buttonStyle(QuietButton(minHeight: 28))
                .accessibilityLabel("Technical details")
                .accessibilityHint(detailsOpen ? "Hides technical details" : "Shows technical details")
                .accessibilityValue(detailsOpen ? "Expanded" : "Collapsed")
            }
            if detailsOpen, let diagnostic, !diagnostic.isEmpty {
                Text(diagnostic)
                    .font(T.mono)
                    .foregroundStyle(P.ink2)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: Theme.Radius.row).fill(P.surface))
                    .overlay(RoundedRectangle(cornerRadius: Theme.Radius.row).stroke(P.hairline, lineWidth: 0.5))
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.cutaway.opacity(0.08)))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(P.cutaway.opacity(0.25), lineWidth: 0.5))
        .accessibilityElement(children: .contain)
    }
}

// MARK: - Readiness presentation

enum ReadinessAction: Equatable {
    case finishSetup
    case reviewSharing
    case openPermission(String)
    case openSettings
    case openModels
    case retry
}

struct ReadinessBannerInfo {
    let title: String
    let detail: String?
    let diagnostic: String?
    let style: StatusBanner.Style
    let actionTitle: String?
    let action: ReadinessAction?
}

extension AppState.Readiness {
    var isReady: Bool {
        if case .ready = self { return true }
        return false
    }

    var chipLabel: String {
        switch self {
        case .needsSetup(let sharingOnly): return sharingOnly ? "Review sharing" : "Setup needed"
        case .needsPermission(let kind, _): return "\(kind) needed"
        case .needsKey(let provider): return "\(provider) key needed"
        case .starting: return "Starting"
        case .ready: return "Ready"
        case .reconnecting(let attempt): return attempt > 1 ? "Reconnecting (\(attempt))" : "Reconnecting"
        case .stopped: return "Not connected"
        case .paused: return "Paused"
        }
    }

    var chipTone: StatusChip.Tone {
        switch self {
        case .needsSetup, .needsPermission, .needsKey: return .warning
        case .starting, .reconnecting: return .info
        case .ready: return .success
        case .stopped: return .error
        case .paused: return .paused
        }
    }

    var bannerInfo: ReadinessBannerInfo? {
        switch self {
        case .needsSetup(let sharingOnly):
            if sharingOnly {
                return ReadinessBannerInfo(title: "Sharing permission needed",
                                           detail: "Review what Freefall sends before it connects.",
                                           diagnostic: nil, style: .warning,
                                           actionTitle: "Review sharing", action: .reviewSharing)
            }
            return ReadinessBannerInfo(title: "Finish setup",
                                       detail: "Complete the short setup to connect Freefall.",
                                       diagnostic: nil, style: .warning,
                                       actionTitle: "Continue setup", action: .finishSetup)
        case .needsPermission(let kind, let detail):
            return ReadinessBannerInfo(title: "\(kind) needed", detail: detail, diagnostic: nil,
                                       style: .warning, actionTitle: "Open Settings",
                                       action: .openPermission("Privacy_ListenEvent"))
        case .needsKey(let provider):
            return ReadinessBannerInfo(title: "\(provider) key needed",
                                       detail: "Add a key in Settings under Models, or choose a provider that needs none.",
                                       diagnostic: nil, style: .warning,
                                       actionTitle: "Add key", action: .openModels)
        case .starting:
            return ReadinessBannerInfo(title: "Starting Freefall",
                                       detail: "Waking up the local service on this Mac.",
                                       diagnostic: nil, style: .progress, actionTitle: nil, action: nil)
        case .ready:
            return nil
        case .reconnecting(let attempt):
            return ReadinessBannerInfo(title: "Reconnecting",
                                       detail: "Trying again, attempt \(attempt) of 3.",
                                       diagnostic: nil, style: .progress,
                                       actionTitle: "Try now", action: .retry)
        case .stopped(let title, let detail, let diagnostic, let hint):
            let (label, action): (String, ReadinessAction) = {
                switch hint {
                case .retry: return ("Try again", .retry)
                case .openInputMonitoring: return ("Open Settings", .openPermission("Privacy_ListenEvent"))
                case .openSettings: return ("Open Settings", .openSettings)
                case .openModels: return ("Open Models", .openModels)
                }
            }()
            return ReadinessBannerInfo(title: title, detail: detail, diagnostic: diagnostic,
                                       style: .error, actionTitle: label, action: action)
        case .paused:
            return ReadinessBannerInfo(title: "Paused",
                                       detail: "Freefall is paused. Ask or say something to continue.",
                                       diagnostic: nil, style: .warning, actionTitle: nil, action: nil)
        }
    }
}

// MARK: - Buttons

struct PrimaryButton: ButtonStyle {
    var minHeight: CGFloat = 32
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12.5, weight: .semibold))
            .foregroundStyle(.white)
            .padding(.horizontal, 12)
            .frame(minHeight: minHeight)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.button)
                .fill(P.primaryButtonFill.opacity(configuration.isPressed ? 0.86 : 1)))
            .contentShape(Rectangle())
            .opacity(isEnabled ? 1 : 0.45)
    }
}

struct SecondaryButton: ButtonStyle {
    var minHeight: CGFloat = 32
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12.5, weight: .medium))
            .foregroundStyle(P.ink)
            .padding(.horizontal, 12)
            .frame(minHeight: minHeight)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.button).fill(P.surface))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.button).stroke(P.ink.opacity(0.22), lineWidth: 0.5))
            .contentShape(Rectangle())
            .opacity(isEnabled ? (configuration.isPressed ? 0.7 : 1) : 0.45)
    }
}

/// Quiet inline action: 28pt minimum target (32pt in banners), comfortable
/// horizontal padding and a clear disabled state.
struct QuietButton: ButtonStyle {
    var minHeight: CGFloat = 28
    var color: Color = P.ink2
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(T.callout)
            .foregroundStyle(color)
            .padding(.horizontal, 8)
            .frame(minHeight: minHeight)
            .contentShape(Rectangle())
            .opacity(!isEnabled ? 0.4 : (configuration.isPressed ? 0.6 : 1))
    }
}

typealias LinkButton = QuietButton

/// A 32pt icon button with a required spoken label and tooltip.
struct IconButton: View {
    let symbol: String
    let label: String
    var size: CGFloat = 32
    var symbolSize: CGFloat = 13
    var tint: Color = P.ink2
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: symbolSize, weight: .medium))
                .foregroundStyle(tint)
                .frame(width: size, height: size)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(label)
        .accessibilityLabel(label)
    }
}

/// Uniform rounded icon tile used across the menu-bar popover and Desktop App.
struct IconTile: View {
    let symbol: String
    var color: Color = P.ink2
    var size: CGFloat = 28
    var symbolSize: CGFloat = 13
    var cornerRadius: CGFloat = 7
    var filled: Bool = false
    var weight: Font.Weight = .semibold

    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: symbolSize, weight: weight))
            .foregroundStyle(filled ? P.surface : color)
            .frame(width: size, height: size)
            .background(
                RoundedRectangle(cornerRadius: cornerRadius)
                    .fill(filled ? color : color.opacity(0.14))
            )
            .accessibilityHidden(true)
    }
}

/// Switch tinted Canopy in every window state. The whole row is one toggle
/// button with a spoken on/off value and a 28pt minimum target.
struct CanopySwitch: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        CanopySwitchRow(label: configuration.label,
                        isOn: configuration.isOn,
                        toggle: { configuration.isOn.toggle() })
    }
}

private struct CanopySwitchRow<Label: View>: View {
    let label: Label
    let isOn: Bool
    let toggle: () -> Void
    @Environment(\.isEnabled) private var isEnabled
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    var body: some View {
        Button(action: toggle) {
            HStack(spacing: 8) {
                label
                Spacer(minLength: 8)
                ZStack(alignment: isOn ? .trailing : .leading) {
                    Capsule().fill(isOn ? P.canopy : P.ink.opacity(0.30)).frame(width: 32, height: 19)
                    Circle().fill(.white).shadow(color: .black.opacity(0.2), radius: 1, y: 0.5).frame(width: 17, height: 17).padding(1)
                }
                .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: isOn)
            }
            .frame(minHeight: 28)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!isEnabled)
        .opacity(isEnabled ? 1 : 0.45)
        .accessibilityAddTraits(.isToggle)
        .accessibilityValue(isOn ? "On" : "Off")
    }
}

struct FormHeader: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(T.caption).foregroundStyle(P.ink3) }
}

// MARK: - Mode switch

/// Dry-run | Background | Drive | Guide, styled like the mock (white selected segment on a sunken track).
struct ModeSegments: View {
    @Binding var mode: InputMode
    var driveAllowed: Bool
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    var body: some View {
        HStack(spacing: 2) {
            ForEach(InputMode.allCases, id: \.self) { m in
                let disabled = m == .drive && !driveAllowed
                Button { mode = m } label: {
                    Text(m.title)
                        .font(.system(size: 12, weight: mode == m ? .semibold : .regular))
                        .foregroundStyle(disabled ? P.ink3 : P.ink)
                        .frame(maxWidth: .infinity)
                        .frame(height: 28)
                        .background {
                            if mode == m {
                                RoundedRectangle(cornerRadius: Theme.Radius.segment).fill(P.surface)
                                    .shadow(color: .black.opacity(0.08), radius: 1.5, y: 1)
                            }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(disabled)
                .help(disabled ? "Turn on Allow Drive mode in Settings first" : m.note)
                .accessibilityLabel(m.title)
                .accessibilityHint(disabled ? "Turn on Allow Drive mode in Settings first" : m.note)
                .accessibilityAddTraits(mode == m ? .isSelected : [])
            }
        }
        .padding(2)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.track).fill(P.surfaceSunken))
        .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: mode)
    }
}

extension InputMode {
    var title: String {
        switch self {
        case .dryRun: return "Dry-run"
        case .background: return "Background"
        case .drive: return "Drive"
        case .guide: return "Guide"
        }
    }
    var note: String {
        switch self {
        case .dryRun: return "Previews the exact clicks and typing it would do, without acting."
        case .background: return "Acts in your apps in the background while your pointer stays put."
        case .drive: return "Moves your mouse and types for you. Press Esc twice to stop."
        case .guide: return "Points and explains only. Never moves your mouse or types."
        }
    }
}

// MARK: - Shared composer

/// The one prompt composer used by the popover and the floating Dock bar.
/// Same placeholder, same Return / Shift+Return behaviour, same 32pt mic and
/// send targets, and the same handling for Text, Voice and Live.
struct FreefallComposer: View {
    static func placeholderText(running: Bool) -> String {
        running ? "Steer this task or type a command" : "Ask or type a command"
    }

    @ObservedObject var state: AppState
    var placeholder: String? = nil
    var autoFocus: Bool = false
    var maxLines: Int = 4
    @FocusState private var focused: Bool
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    private var trimmed: String { state.draft.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var resolvedPlaceholder: String { placeholder ?? Self.placeholderText(running: state.isTaskRunning) }

    private func submit() {
        let t = trimmed
        guard !t.isEmpty else { return }
        state.ask(t)
    }

    var body: some View {
        HStack(alignment: .bottom, spacing: 6) {
            if state.inputPreference.allowsVoice {
                micButton
            }
            if state.inputPreference.allowsText {
                TextField(resolvedPlaceholder, text: $state.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(T.body)
                    .foregroundStyle(P.ink)
                    .lineLimit(1...maxLines)
                    .padding(.vertical, 5)
                    .focused($focused)
                    .accessibilityLabel(resolvedPlaceholder)
                    .accessibilityHint("Press Return to send, Shift Return for a new line")
                    .onKeyPress(keys: [.return], phases: .down) { press in
                        if press.modifiers.contains(.shift) { return .ignored }
                        let t = state.draft.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !t.isEmpty else { return .handled }
                        state.ask(t)
                        return .handled
                    }
                    .onSubmit { submit() }
                sendButton
            } else {
                Text(state.listening ? "Listening…" : "Tap the mic or hold \(Freefall.talkShortcut) to talk")
                    .font(T.body)
                    .foregroundStyle(P.ink2)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 8)
                    .accessibilityLabel(state.listening ? "Listening" : "Voice input. Hold \(Freefall.talkShortcutWords) to talk.")
            }
        }
        .padding(.leading, 6)
        .padding(.trailing, 6)
        .padding(.vertical, 4)
        .frame(minHeight: 42)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
        .overlay(
            RoundedRectangle(cornerRadius: Theme.Radius.field)
                .stroke(focused ? P.canopy : (accessibility.increaseContrast ? P.ink.opacity(0.45) : P.ink.opacity(0.22)),
                        lineWidth: focused ? 2 : (accessibility.increaseContrast ? 1 : 0.5))
        )
        .onAppear {
            if autoFocus {
                DispatchQueue.main.async { focused = true }
            }
        }
    }

    private var micButton: some View {
        let active = state.listening || state.live
        return Button {
            if state.live {
                state.setLive(false)
            } else if state.listening {
                state.stopListening()
            } else {
                state.startListening(autoStopOnSilence: true)
            }
        } label: {
            ZStack {
                Circle().fill(active ? P.primaryButtonFill : Color.clear)
                Circle().stroke(active ? Color.clear : P.canopy, lineWidth: 1.2)
                Image(systemName: "mic.fill")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(active ? .white : P.canopyText)
            }
            .frame(width: 32, height: 32)
            .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .help(state.live ? "Stop Live" : (state.listening ? "Stop listening" : "Talk: hold \(Freefall.talkShortcut)"))
        .accessibilityLabel(state.live ? "Stop Live" : (state.listening ? "Stop listening" : "Talk"))
        .accessibilityHint(state.listening || state.live ? "Stops listening" : "Starts voice input. Hold \(Freefall.talkShortcutWords).")
    }

    private var sendButton: some View {
        let canSend = !trimmed.isEmpty
        return Button(action: submit) {
            Image(systemName: "arrow.up.circle.fill")
                .font(.system(size: 22))
                .foregroundStyle(P.canopyText)
                .frame(width: 32, height: 32)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!canSend)
        .opacity(canSend ? 1 : 0.35)
        .help("Send")
        .accessibilityLabel("Send text")
    }
}

// MARK: - Step glyphs

/// 16 pt status glyph for a step or task.
struct StepGlyph: View {
    let status: Step.Status
    var time: Double = 0
    var body: some View {
        ZStack {
            switch status {
            case .done:
                Circle().fill(P.canopySoft)
                Image(systemName: "checkmark").font(.system(size: 7.5, weight: .bold)).foregroundStyle(P.canopyText)
            case .active:
                Circle().fill(P.canopySoft)
                Circle().fill(P.canopy).frame(width: 6, height: 6)
                    .opacity(Theme.Motion.reduce ? 1 : 0.5 + 0.5 * cos(time * 4))
            case .waiting:
                Circle().stroke(P.hold, lineWidth: 2).padding(2)
            case .todo:
                Circle().stroke(P.ink3, lineWidth: 1).padding(1.5)
            case .failed:
                Circle().fill(P.cutaway.opacity(0.14))
                Image(systemName: "xmark").font(.system(size: 7, weight: .bold)).foregroundStyle(P.cutawayText)
            }
        }
        .frame(width: 16, height: 16)
        .accessibilityHidden(true)
    }
}

// MARK: - Shared controls

/// Shared 32pt search field (radius 8) used by Activity and ModelPicker.
struct SearchField: View {
    let placeholder: String
    @Binding var text: String
    var accessibilityLabel: String? = nil
    var focused: FocusState<Bool>.Binding? = nil
    var onSubmit: (() -> Void)? = nil

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 12))
                .foregroundStyle(P.ink3)
                .accessibilityHidden(true)
            textField
            if !text.isEmpty {
                Button { text = "" } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 12))
                        .foregroundStyle(P.ink3)
                        .frame(width: 20, height: 20)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Clear search")
                .accessibilityLabel("Clear search")
            }
        }
        .padding(.leading, 10)
        .padding(.trailing, 6)
        .frame(height: 32)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field).stroke(P.ink.opacity(0.22), lineWidth: 0.5))
    }

    @ViewBuilder
    private var textField: some View {
        let base = TextField(placeholder, text: $text)
            .textFieldStyle(.plain)
            .font(T.callout)
            .foregroundStyle(P.ink)
            .accessibilityLabel(accessibilityLabel ?? placeholder)
            .onSubmit { onSubmit?() }
        if let focused {
            base.focused(focused)
        } else {
            base
        }
    }
}

/// Shared microphone selector menu used by PopoverView and SettingsView Overview.
struct MicrophoneMenu: View {
    @ObservedObject var state: AppState
    var bordered: Bool = false
    var maxWidth: CGFloat = 200
    var font: Font = T.callout

    var body: some View {
        Menu {
            Button {
                state.microphoneUID = ""
            } label: {
                if state.effectiveMicrophoneUID.isEmpty {
                    Label("System default", systemImage: "checkmark")
                } else {
                    Text("System default")
                }
            }
            if !state.availableMicrophones.isEmpty {
                Divider()
                ForEach(state.availableMicrophones) { device in
                    let title = device.isDefault ? "\(device.name) (System default)" : device.name
                    Button {
                        state.microphoneUID = device.uid
                    } label: {
                        if state.effectiveMicrophoneUID == device.uid {
                            Label(title, systemImage: "checkmark")
                        } else {
                            Text(title)
                        }
                    }
                }
            }
            Divider()
            Button {
                state.refreshMicrophones()
            } label: {
                Label("Refresh devices", systemImage: "arrow.clockwise")
            }
        } label: {
            labelView
        }
        .menuStyle(.borderlessButton)
        .fixedSize(horizontal: true, vertical: false)
        .help("Choose microphone input")
        .accessibilityLabel("Microphone, \(state.selectedMicrophoneName)")
    }

    @ViewBuilder
    private var labelView: some View {
        let content = HStack(spacing: 5) {
            Text(state.selectedMicrophoneName)
                .font(font)
                .foregroundStyle(P.ink)
                .lineLimit(1)
                .truncationMode(.tail)
            Image(systemName: "chevron.up.chevron.down")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(P.ink2)
                .accessibilityHidden(true)
        }
        if bordered {
            content
                .padding(.horizontal, 10)
                .frame(maxWidth: maxWidth, minHeight: 30)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.button).fill(P.surface))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.button).stroke(P.ink.opacity(0.22), lineWidth: 0.5))
        } else {
            content
                .frame(maxWidth: maxWidth, alignment: .trailing)
        }
    }
}

func formatDuration(_ s: Double) -> String {
    if s < 10 { return String(format: "%.1f s", s) }
    if s < 60 { return String(format: "%.0f s", s) }
    if s < 3600 { return String(format: "%.0f min", s / 60) }
    return String(format: "%.0f h", s / 3600)
}
