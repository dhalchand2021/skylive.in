import FreefallClient
import FreefallCore
import SwiftUI

/// Menu-bar popover: ask, pick a mode, watch the steps. Width 360.
struct PopoverView: View {
    @ObservedObject var state: AppState
    var openSettings: () -> Void = {}
    var openHistory: () -> Void = {}
    var openOnboarding: () -> Void = {}
    @StateObject private var perms = PermissionsModel()
    @StateObject private var mic = MicrophonePermission()
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    private var grantedPermissionsCount: Int {
        (mic.status == .authorized ? 1 : 0) + (perms.screen ? 1 : 0) + (perms.accessibility ? 1 : 0)
    }

    private var allPermissionsGranted: Bool { grantedPermissionsCount == 3 }

    private func refreshPermissions() {
        perms.refresh()
        mic.refresh()
    }

    var body: some View {
        VStack(spacing: 0) {
            header.padding(.horizontal, 14).padding(.top, 12).padding(.bottom, 10)
            bannerSection
            if let err = state.lastError, !err.isEmpty {
                let displayMessage = state.lastDiagnostic.map { ConnectionCopy.plain(rawError: $0).detail } ?? err
                InlineNotice(message: displayMessage, diagnostic: state.lastDiagnostic, onDismiss: { state.dismissError() })
                    .padding(.horizontal, 14)
                    .padding(.bottom, 10)
            }
            FreefallComposer(state: state, autoFocus: true)
                .padding(.horizontal, 14)
            if state.inputPreference.allowsVoice {
                talkHint.padding(.horizontal, 14).padding(.top, 6)
            }
            mode.padding(.horizontal, 14).padding(.top, 10).padding(.bottom, 12)
            if !allPermissionsGranted {
                Divider().overlay(P.hairline)
                permissionsSection.padding(.horizontal, 14).padding(.vertical, 10)
            }
            if let t = state.current {
                Divider().overlay(P.hairline)
                now(t).padding(14)
            }
            Divider().overlay(P.hairline)
            recent.padding(14)
            Divider().overlay(P.hairline)
            footer.padding(.horizontal, 6).padding(.vertical, 4)
        }
        .frame(width: 360)
        .background(P.surface.opacity(accessibility.reduceTransparency ? 1 : 0))
        .onAppear {
            refreshPermissions()
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            refreshPermissions()
        }
    }

    var header: some View {
        HStack(spacing: 8) {
            DropMark(size: 16)
            Text("Freefall").font(T.headline).foregroundStyle(P.ink)
            Spacer(minLength: 4)
            StatusChip(label: state.readiness.chipLabel, tone: state.readiness.chipTone)
            IconButton(symbol: "gearshape", label: "Settings", action: openSettings)
        }
    }

    /// One conditional banner: readiness problems, or a note when Freefall
    /// uses a service it did not start itself.
    @ViewBuilder private var bannerSection: some View {
        if let info = state.readiness.bannerInfo {
            StatusBanner(title: info.title, detail: info.detail, diagnostic: info.diagnostic,
                         style: info.style, actionTitle: info.actionTitle,
                         action: actionHandler(info.action))
                .padding(.horizontal, 14)
                .padding(.bottom, 10)
        } else if state.readiness.isReady, let note = state.brainNote, !note.isEmpty {
            StatusBanner(title: "Using the service already running",
                         detail: note, style: .info)
                .padding(.horizontal, 14)
                .padding(.bottom, 10)
        }
    }

    private func actionHandler(_ action: ReadinessAction?) -> (() -> Void)? {
        guard let action else { return nil }
        switch action {
        case .finishSetup: return openOnboarding
        case .reviewSharing: return { state.connect() }
        case .openPermission(let pane): return { PermissionsModel.open(pane) }
        case .openSettings, .openModels: return openSettings
        case .retry: return { state.connect() }
        }
    }

    /// Live permissions checklist, shown only while something is missing.
    var permissionsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text("Permissions").font(T.label).foregroundStyle(P.ink)
                Spacer()
                Text("\(3 - grantedPermissionsCount) needed")
                    .font(T.caption)
                    .foregroundStyle(P.holdText)
            }
            VStack(alignment: .leading, spacing: 6) {
                permissionRow("Microphone", granted: mic.status == .authorized, pane: "Privacy_Microphone")
                permissionRow("Screen Recording", granted: perms.screen, pane: "Privacy_ScreenCapture")
                permissionRow("Accessibility", granted: perms.accessibility, pane: "Privacy_Accessibility")
                HStack(spacing: 8) {
                    Button("Recheck") { refreshPermissions() }
                        .buttonStyle(QuietButton())
                    Button("Open setup") { openOnboarding() }
                        .buttonStyle(QuietButton())
                        .accessibilityLabel("Run setup assistant")
                    Spacer()
                }
                .padding(.top, 2)
            }
        }
        .accessibilityElement(children: .contain)
    }

    func permissionRow(_ title: String, granted: Bool, pane: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: granted ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                .font(.system(size: 12))
                .foregroundStyle(granted ? P.landedText : P.holdText)
                .accessibilityHidden(true)
            Text(title)
                .font(T.callout)
                .foregroundStyle(P.ink)
            Spacer()
            if granted {
                Text("Granted")
                    .font(T.caption)
                    .foregroundStyle(P.ink3)
            } else {
                Button("Allow") { PermissionsModel.open(pane) }
                    .buttonStyle(QuietButton())
                    .accessibilityLabel("Allow \(title)")
            }
        }
        .frame(minHeight: 28)
    }

    /// The talk shortcut, in words, right under the field.
    var talkHint: some View {
        HStack(spacing: 6) {
            Text("Hold").font(T.caption).foregroundStyle(P.ink2)
            Keycap(text: Freefall.talkShortcut)
            Text("to talk from any app").font(T.caption).foregroundStyle(P.ink2)
            Spacer(minLength: 4)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Talk shortcut: \(Freefall.talkShortcutWords), from any app")
    }

    /// Live: always-on voice + screen session (README: Live mode).
    var liveToggle: some View {
        Toggle(isOn: Binding(get: { state.live }, set: { state.setLive($0) })) {
            VStack(alignment: .leading, spacing: 1) {
                Text("Live").font(T.label).foregroundStyle(P.ink)
                Text(state.live ? (state.liveDetail ?? "Listening and watching")
                                : (state.liveDetail ?? "Talk while it watches and acts"))
                    .font(T.caption)
                    .foregroundStyle(!state.live && state.liveDetail != nil ? P.cutawayText : P.ink2)
                    .lineLimit(2)
            }
        }
        .toggleStyle(CanopySwitch())
        .accessibilityLabel("Live mode")
    }

    var mode: some View {
        VStack(alignment: .leading, spacing: 7) {
            liveToggle.padding(.bottom, 3)
            HStack(spacing: 8) {
                Image(systemName: "keyboard")
                    .font(.system(size: 11))
                    .foregroundStyle(P.ink3)
                    .accessibilityHidden(true)
                Text("Input").font(T.label).foregroundStyle(P.ink)
                Spacer()
                Picker("Input mode", selection: $state.inputPreference) {
                    ForEach(InputPreference.allCases, id: \.self) { pref in
                        Text(pref.rawValue).tag(pref)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .controlSize(.small)
                .frame(width: 170)
                .accessibilityLabel("Input mode")
            }
            .padding(.bottom, 3)
            ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent)
            Text(state.mode.note).font(T.callout).foregroundStyle(P.ink2)
                .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: state.mode)
        }
    }

    func now(_ t: TaskRecord) -> some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { ctx in
            VStack(alignment: .leading, spacing: 8) {
                SectionHeader(text: "Now")
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Text(t.title).font(T.headline).foregroundStyle(P.ink).lineLimit(1)
                        Spacer()
                        Text(elapsed(t.duration)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink2)
                        Button { state.stop() } label: {
                            HStack(spacing: 4) {
                                RoundedRectangle(cornerRadius: 1.5).fill(P.cutaway).frame(width: 7, height: 7)
                                    .accessibilityHidden(true)
                                Text("Stop").font(T.label).foregroundStyle(P.ink)
                            }
                            .padding(.horizontal, 9)
                            .frame(minHeight: 32)
                            .background(Capsule().fill(P.surface))
                            .overlay(Capsule().stroke(P.hairlineStrong, lineWidth: 0.5))
                            .contentShape(Capsule())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Stop task")
                    }
                    .padding(.bottom, 8)
                    ZStack(alignment: .topLeading) {
                        Rectangle().fill(P.hairlineStrong).frame(width: 1).padding(.leading, 7.5).padding(.vertical, 8)
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(t.steps) { s in
                                stepRow(s, time: ctx.date.timeIntervalSinceReferenceDate)
                                    .transition(accessibility.reduceMotion ? .opacity
                                                : .move(edge: .top).combined(with: .opacity))
                            }
                        }
                    }
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
                .animation(accessibility.reduceMotion ? nil : Theme.Motion.soft, value: t.steps)
            }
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
            Text(s.text).font(s.status == .active || s.status == .waiting ? T.headline : T.body)
                .foregroundStyle(s.status == .todo ? P.ink3 : P.ink).lineLimit(1)
            Spacer()
            if s.status == .waiting {
                Text("in \(state.countdown) s").font(T.mono).foregroundStyle(P.holdText)
            } else if s.totalMs > 0 {
                Text(String(format: "%.1f s", s.totalMs / 1000)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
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

    var recent: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionHeader(text: "Recent", trailing: AnyView(Button("See all", action: openHistory).buttonStyle(QuietButton())))
            if state.recent.isEmpty {
                Text("Nothing yet. Ask for something above.").font(T.callout).foregroundStyle(P.ink2).frame(height: 26)
            }
            ForEach(state.recent) { t in
                HStack(spacing: 8) {
                    StepGlyph(status: t.landed ? .done : .failed)
                    Text(t.title).font(T.body).foregroundStyle(P.ink).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text(formatDuration(t.duration)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
                    Text(ago(t.started)).font(T.caption).foregroundStyle(P.ink3).frame(width: 34, alignment: .trailing)
                }
                .frame(height: 26)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(recentSpokenLabel(t))
            }
        }
    }

    private func recentSpokenLabel(_ t: TaskRecord) -> String {
        let outcome = t.landed ? "succeeded" : (t.state == "stopped" ? "stopped" : t.state)
        return "\(t.title), \(outcome), \(formatDuration(t.duration)), \(agoWords(t.started))"
    }

    func agoWords(_ d: Date) -> String {
        let s = Date().timeIntervalSince(d)
        if s < 60 { return "just now" }
        if s < 3600 { return "\(max(1, Int(s / 60))) minutes ago" }
        if s < 86400 { return "\(Int(s / 3600)) hours ago" }
        return "on \(ago(d))"
    }

    var footer: some View {
        HStack(spacing: 8) {
            Button("History", action: openHistory).buttonStyle(QuietButton())
            Spacer()
            Button("Quit") { NSApp.terminate(nil) }.buttonStyle(QuietButton())
        }
    }

    func elapsed(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }

    func ago(_ d: Date) -> String {
        let s = Date().timeIntervalSince(d)
        if s < 3600 { return "\(max(1, Int(s / 60))) m" }
        if s < 86400 { return "\(Int(s / 3600)) h" }
        let f = DateFormatter()
        f.dateFormat = "EEE"
        return f.string(from: d)
    }
}
