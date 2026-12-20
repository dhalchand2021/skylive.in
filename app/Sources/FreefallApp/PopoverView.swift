import FreefallClient
import FreefallCore
import SwiftUI

/// Menu-bar popover: calm, spacious quick controls and prompt composer. Width 380.
struct PopoverView: View {
    @ObservedObject var state: AppState
    var openApp: (SettingsView.Pane) -> Void = { _ in }
    var openOnboarding: () -> Void = {}
    @StateObject private var perms = PermissionsModel()
    @StateObject private var mic = MicrophonePermission()
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    private var allPermissionsGranted: Bool {
        mic.status == .authorized && perms.screen && perms.accessibility
    }

    private func refreshAll() {
        perms.refresh()
        mic.refresh()
        state.refreshMicrophones()
    }

    var body: some View {
        VStack(spacing: 12) {
            header
            bannerSection
            if let err = state.lastError, !err.isEmpty {
                let displayMessage = state.lastDiagnostic.map { ConnectionCopy.plain(rawError: $0).detail } ?? err
                InlineNotice(message: displayMessage, diagnostic: state.lastDiagnostic, onDismiss: { state.dismissError() })
            }
            VStack(alignment: .leading, spacing: 6) {
                FreefallComposer(state: state, autoFocus: true)
                if state.inputPreference.allowsVoice {
                    talkHint
                }
            }
            quickControlsCard
            if let t = state.current {
                activeTaskCard(t)
            }
            Divider().overlay(P.hairline)
            footer
        }
        .padding(16)
        .frame(width: 380)
        .background(P.surface.opacity(accessibility.reduceTransparency ? 1 : 0))
        .onAppear {
            refreshAll()
            state.reconnectIfIdleDisconnected()
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            refreshAll()
        }
    }

    var header: some View {
        HStack(spacing: 10) {
            DropMark(size: 22)
            Text("Freefall")
                .font(T.title)
                .foregroundStyle(P.ink)
            Spacer(minLength: 4)
            StatusChip(label: state.readiness.chipLabel, tone: state.readiness.chipTone)
            IconButton(
                symbol: "macwindow",
                label: "Open Freefall desktop window",
                size: 32,
                symbolSize: 15,
                tint: P.ink2
            ) {
                openApp(.overview)
            }
            .background(
                RoundedRectangle(cornerRadius: Theme.Radius.button)
                    .fill(P.surfaceSunken)
            )
        }
    }

    /// Single conditional banner: readiness issue, missing permissions summary,
    /// or external-service info note.
    @ViewBuilder private var bannerSection: some View {
        if let info = state.readiness.bannerInfo {
            StatusBanner(
                title: info.title,
                detail: info.detail,
                diagnostic: info.diagnostic,
                style: info.style,
                actionTitle: info.actionTitle,
                action: actionHandler(info.action)
            )
        } else if !allPermissionsGranted {
            StatusBanner(
                title: "Permissions needed",
                detail: "Allow Screen Recording, Accessibility, or Microphone in Freefall.",
                style: .warning,
                actionTitle: "Open Freefall",
                action: { openApp(.safetyPrivacy) }
            )
        } else if state.readiness.isReady, let note = state.brainNote, !note.isEmpty {
            StatusBanner(
                title: "Using the service already running",
                detail: note,
                style: .info
            )
        }
    }

    private func actionHandler(_ action: ReadinessAction?) -> (() -> Void)? {
        guard let action else { return nil }
        switch action {
        case .finishSetup: return openOnboarding
        case .reviewSharing, .retry: return { state.connect() }
        case .openPermission(let pane): return { PermissionsModel.open(pane) }
        case .openSettings: return { openApp(.safetyPrivacy) }
        case .openModels: return { openApp(.models) }
        }
    }

    /// The talk shortcut hint right below the composer.
    var talkHint: some View {
        HStack(spacing: 6) {
            Text("Hold").font(T.caption).foregroundStyle(P.ink2)
            Keycap(text: Freefall.talkShortcut)
            Text("to talk").font(T.caption).foregroundStyle(P.ink2)
            Spacer(minLength: 4)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Hold \(Freefall.talkShortcutWords) to talk")
    }

    /// Single grouped controls card with uniform 32x32pt icon tiles and >= 44pt rows.
    var quickControlsCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 8) {
                ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent)
                Text(state.mode.note)
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
                    .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: state.mode)
            }
            .padding(12)

            Divider().overlay(P.hairline)

            microphoneRow
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .frame(minHeight: 48)

            Divider().overlay(P.hairline)

            liveVoiceRow
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .frame(minHeight: 48)
        }
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(P.hairline, lineWidth: 0.5))
    }

    var microphoneRow: some View {
        HStack(spacing: 10) {
            IconTile(symbol: "mic.fill", color: P.canopyText, size: 32, symbolSize: 15, weight: .bold)
            Text("Microphone")
                .font(T.headline)
                .foregroundStyle(P.ink)
            Spacer(minLength: 8)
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
                HStack(spacing: 5) {
                    Text(state.selectedMicrophoneName)
                        .font(T.callout)
                        .foregroundStyle(P.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(P.ink2)
                        .accessibilityHidden(true)
                }
                .padding(.horizontal, 10)
                .frame(maxWidth: 168, minHeight: 30)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.button).fill(P.surface))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.button).stroke(P.hairlineStrong, lineWidth: 0.5))
            }
            .menuStyle(.borderlessButton)
            .fixedSize(horizontal: true, vertical: false)
            .help("Choose microphone input")
            .accessibilityLabel("Microphone, \(state.selectedMicrophoneName)")
        }
    }

    var liveVoiceRow: some View {
        Toggle(isOn: Binding(get: { state.live }, set: { state.setLive($0) })) {
            HStack(spacing: 10) {
                IconTile(symbol: "waveform", color: state.live ? P.canopy : P.skyText, size: 32, symbolSize: 15, weight: .bold)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Live voice")
                        .font(T.headline)
                        .foregroundStyle(P.ink)
                    Text(state.live ? (state.liveDetail ?? "Listening and watching")
                                    : (state.liveDetail ?? "Talk continuously while Freefall watches and acts"))
                        .font(T.caption)
                        .foregroundStyle(!state.live && state.liveDetail != nil ? P.cutawayText : P.ink2)
                        .lineLimit(2)
                }
            }
        }
        .toggleStyle(CanopySwitch())
        .accessibilityLabel("Live voice")
    }

    func activeTaskCard(_ t: TaskRecord) -> some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { ctx in
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Text(t.title)
                        .font(T.headline)
                        .foregroundStyle(P.ink)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(elapsed(t.duration))
                        .font(T.mono.monospacedDigit())
                        .foregroundStyle(P.ink2)
                    Button { state.stop() } label: {
                        HStack(spacing: 5) {
                            RoundedRectangle(cornerRadius: 1.5)
                                .fill(P.cutaway)
                                .frame(width: 8, height: 8)
                                .accessibilityHidden(true)
                            Text("Stop")
                                .font(T.label)
                                .foregroundStyle(P.ink)
                        }
                        .padding(.horizontal, 10)
                        .frame(minHeight: 32)
                        .background(Capsule().fill(P.surface))
                        .overlay(Capsule().stroke(P.hairlineStrong, lineWidth: 0.5))
                        .contentShape(Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Stop task")
                }
                if !t.steps.isEmpty {
                    ZStack(alignment: .topLeading) {
                        Rectangle()
                            .fill(P.hairlineStrong)
                            .frame(width: 1)
                            .padding(.leading, 7.5)
                            .padding(.vertical, 8)
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(t.steps) { s in
                                stepRow(s, time: ctx.date.timeIntervalSinceReferenceDate)
                                    .transition(accessibility.reduceMotion ? .opacity
                                                : .move(edge: .top).combined(with: .opacity))
                            }
                        }
                    }
                }
            }
            .padding(12)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(P.hairline, lineWidth: 0.5))
            .animation(accessibility.reduceMotion ? nil : Theme.Motion.soft, value: t.steps)
        }
    }

    func stepStatusWords(_ status: Step.Status) -> String {
        switch status {
        case .done: return "done"
        case .active: return "in progress"
        case .waiting: return "waiting for you"
        case .todo: return "not started"
        case .failed: return "failed"
        }
    }

    func stepRow(_ s: Step, time: Double) -> some View {
        HStack(spacing: 8) {
            StepGlyph(status: s.status, time: time).background(Circle().fill(P.surfaceSunken))
            Text(s.text)
                .font(s.status == .active || s.status == .waiting ? T.headline : T.body)
                .foregroundStyle(s.status == .todo ? P.ink3 : P.ink)
                .lineLimit(1)
            Spacer()
            if s.status == .waiting {
                Text("in \(state.countdown) s").font(T.mono).foregroundStyle(P.holdText)
            } else if s.totalMs > 0 {
                Text(String(format: "%.1f s", s.totalMs / 1000))
                    .font(T.mono.monospacedDigit())
                    .foregroundStyle(P.ink3)
            }
        }
        .frame(height: 24)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(s.text)
        .accessibilityValue(stepSpokenValue(s))
    }

    private func stepSpokenValue(_ s: Step) -> String {
        var parts = [stepStatusWords(s.status)]
        if s.totalMs > 0 {
            parts.append(String(format: "%.1f seconds", s.totalMs / 1000))
        }
        return parts.joined(separator: ", ")
    }

    var footer: some View {
        HStack(spacing: 10) {
            Button {
                openApp(.overview)
            } label: {
                Label("Open Freefall", systemImage: "macwindow")
            }
            .buttonStyle(SecondaryButton(minHeight: 32))
            .accessibilityLabel("Open Freefall desktop app")

            Spacer()

            Button("Quit") {
                NSApp.terminate(nil)
            }
            .buttonStyle(QuietButton(minHeight: 32))
            .accessibilityLabel("Quit Freefall")
        }
    }

    func elapsed(_ s: Double) -> String {
        String(format: "%d:%02d", Int(s) / 60, Int(s) % 60)
    }
}
