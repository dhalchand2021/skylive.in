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
    @State private var showPermissions = false
    @FocusState var askFocused: Bool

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
            if state.status == .off {
                setupBanner.padding(.horizontal, 14).padding(.bottom, 10)
            } else if let note = state.brainNote, state.status != .connected {
                brainProblem(note).padding(.horizontal, 14).padding(.bottom, 10)
            }
            if state.status == .connected {
                sending.padding(.horizontal, 14).padding(.bottom, 10)
            }
            askField.padding(.horizontal, 14)
            if state.inputPreference.allowsVoice {
                talkHint.padding(.horizontal, 14).padding(.top, 6)
            }
            mode.padding(.horizontal, 14).padding(.top, 10).padding(.bottom, 12)
            Divider().overlay(P.hairline)
            permissionsSection.padding(.horizontal, 14).padding(.vertical, 10)
            if let t = state.current {
                Divider().overlay(P.hairline)
                now(t).padding(14)
            }
            Divider().overlay(P.hairline)
            recent.padding(14)
            Divider().overlay(P.hairline)
            footer.padding(.horizontal, 14).padding(.vertical, 9)
        }
        .frame(width: 360)
        .background(P.surface.opacity(Theme.Accessibility.reduceTransparency ? 1 : 0))
        .onAppear {
            refreshPermissions()
            if !allPermissionsGranted { showPermissions = true }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            refreshPermissions()
        }
    }

    /// Recovery banner when Freefall is idle/disconnected so users are never stranded.
    var setupBanner: some View {
        let needsSetup = !state.onboarded || !state.disclosureAccepted
        return HStack(spacing: 8) {
            Circle().fill(P.hold).frame(width: 6, height: 6)
            Text(needsSetup ? "Finish setup to connect the brain." : "Brain is not connected.")
                .font(T.callout)
                .foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
            Button(needsSetup ? "Complete setup" : "Connect") {
                if needsSetup { openOnboarding() } else { state.connect() }
            }
            .buttonStyle(LinkButton())
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
        .accessibilityElement(children: .combine)
    }

    /// Live permissions checklist with one-click reprompt and setup recovery.
    var permissionsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                withAnimation(Theme.Motion.snappy) { showPermissions.toggle() }
            } label: {
                HStack(spacing: 6) {
                    Circle()
                        .fill(allPermissionsGranted ? P.landed : P.hold)
                        .frame(width: 6, height: 6)
                    Text("Permissions")
                        .font(T.label)
                        .foregroundStyle(P.ink)
                    Spacer()
                    Text(allPermissionsGranted ? "All granted" : "\(3 - grantedPermissionsCount) needed")
                        .font(T.caption)
                        .foregroundStyle(allPermissionsGranted ? P.ink3 : P.hold)
                    Image(systemName: showPermissions ? "chevron.up" : "chevron.down")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(P.ink3)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Permissions, \(grantedPermissionsCount) of 3 granted")

            if showPermissions {
                VStack(alignment: .leading, spacing: 6) {
                    permissionRow("Microphone", granted: mic.status == .authorized, pane: "Privacy_Microphone")
                    permissionRow("Screen Recording", granted: perms.screen, pane: "Privacy_ScreenCapture")
                    permissionRow("Accessibility", granted: perms.accessibility, pane: "Privacy_Accessibility")
                    HStack(spacing: 12) {
                        Button("Recheck") { refreshPermissions() }
                            .buttonStyle(LinkButton())
                        Button("Run setup", action: openOnboarding)
                            .buttonStyle(LinkButton())
                        Spacer()
                    }
                    .padding(.top, 2)
                }
                .padding(.top, 2)
            }
        }
    }

    func permissionRow(_ title: String, granted: Bool, pane: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: granted ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                .font(.system(size: 12))
                .foregroundStyle(granted ? P.landed : P.hold)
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
                    .buttonStyle(LinkButton())
                    .accessibilityLabel("Allow \(title)")
            }
        }
        .frame(height: 22)
    }

    var statusText: (String, Color) {
        switch state.status {
        case .off: return ("Not connected", P.ink3)
        case .connecting: return ("Connecting", P.hold)
        case .unreachable: return ("Not reachable", P.cutaway)
        case .connected:
            let s = state.menuBarActivity.displayLabel
            return s == .idle ? ("Ready", P.landed) : (s.word, s.dot)
        }
    }

    /// Why the brain is not there, in plain words, with a retry.
    func brainProblem(_ note: String) -> some View {
        let failed: Bool = { if case .unreachable = state.status { return true }; return false }()
        return HStack(alignment: .top, spacing: 8) {
            if failed {
                Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 11)).foregroundStyle(P.cutaway)
            } else {
                ProgressView().controlSize(.mini)
            }
            Text(note).font(T.callout).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            Spacer(minLength: 0)
            if failed { Button("Retry") { state.connect() }.buttonStyle(LinkButton()) }
        }
        .accessibilityElement(children: .combine)
    }

    /// What streams, and to whom, while connected.
    var sending: some View {
        HStack(spacing: 6) {
            Circle().fill(P.canopy).frame(width: 6, height: 6)
            Text(state.sendingText).font(T.callout).foregroundStyle(P.ink2).lineLimit(2)
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .combine)
    }

    var header: some View {
        HStack(spacing: 8) {
            DropMark(size: 16)
            Text("Freefall").font(T.headline).foregroundStyle(P.ink)
            Spacer()
            HStack(spacing: 5) {
                Circle().fill(statusText.1).frame(width: 6, height: 6)
                Text(statusText.0).font(T.caption).foregroundStyle(P.ink2)
            }
            .accessibilityElement(children: .combine)
            Button(action: openSettings) {
                Image(systemName: "gearshape")
                    .font(.system(size: 13))
                    .foregroundStyle(P.ink2)
                    .frame(width: 28, height: 28)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Settings")
            .accessibilityLabel("Settings")
        }
    }

    var askField: some View {
        HStack(alignment: .bottom, spacing: 8) {
            if state.inputPreference.allowsVoice {
                Button { state.listening ? state.stopListening() : state.startListening(autoStopOnSilence: true) } label: {
                    ZStack {
                        Circle().fill(state.listening ? P.canopy : Color.clear)
                        Circle().stroke(state.listening ? Color.clear : P.canopy, lineWidth: 1.2)
                        Image(systemName: "mic.fill").font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(state.listening ? .white : P.canopy)
                    }
                    .frame(width: 30, height: 30)
                    .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(state.listening ? "Stop listening" : "Talk")
                .help("Talk: hold \(Freefall.talkShortcut)")
            }
            if state.inputPreference.allowsText {
                TextField("Ask Freefall to do something", text: $state.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(T.body)
                    .foregroundStyle(P.ink)
                    .lineLimit(1...4)
                    .padding(.vertical, 4)
                    .padding(.leading, state.inputPreference.allowsVoice ? 0 : 6)
                    .focused($askFocused)
                    .accessibilityHint("Press Return to send, Shift Return for a new line")
                    .onKeyPress(keys: [.return], phases: .down) { press in
                        if press.modifiers.contains(.shift) { return .ignored }
                        let t = state.draft.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !t.isEmpty else { return .handled }
                        state.ask(t)
                        return .handled
                    }
                    .onSubmit { state.ask(state.draft) }
                if !state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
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
                }
            } else {
                Text(state.listening ? "Listening..." : "Tap the mic or hold \(Freefall.talkShortcut) to talk")
                    .font(T.body)
                    .foregroundStyle(P.ink2)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 6)
            }
        }
        .padding(.leading, 6)
        .padding(.trailing, 8)
        .padding(.vertical, 6)
        .frame(minHeight: 40)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field).stroke(askFocused ? P.canopy.opacity(0.6) : P.hairline, lineWidth: askFocused ? 1.5 : 0.5))
    }

    /// The talk shortcut, in words, right under the field (users asked for a
    /// shortcut that already existed), plus the instant commands.
    var talkHint: some View {
        HStack(spacing: 6) {
            Text("Hold").font(T.caption).foregroundStyle(P.ink2)
            Keycap(text: Freefall.talkShortcut)
            Text("to talk from any app").font(T.caption).foregroundStyle(P.ink2)
            Spacer(minLength: 4)
            Text("Instant: \u{201C}scroll down\u{201D}").font(T.caption).foregroundStyle(P.ink3).lineLimit(1)
                .help("Instant commands need no model: " + Freefall.instantExamples.joined(separator: ", "))
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Talk shortcut: \(Freefall.talkShortcutWords), from any app")
    }

    /// Live: always-on voice + screen session (README: Live mode).
    var liveToggle: some View {
        HStack(spacing: 8) {
            Circle().fill(state.live ? P.canopy : P.ink3).frame(width: 6, height: 6)
            VStack(alignment: .leading, spacing: 1) {
                Text("Live").font(T.label).foregroundStyle(P.ink)
                Text(state.live ? (state.liveDetail ?? "Listening and watching") : (state.liveDetail ?? "Talk while it watches and acts"))
                    .font(T.caption)
                    .foregroundStyle(!state.live && state.liveDetail != nil ? P.cutaway : P.ink2)
                    .lineLimit(2)
            }
            Spacer()
            Toggle("", isOn: Binding(get: { state.live }, set: { state.setLive($0) }))
                .toggleStyle(.switch).controlSize(.small).labelsHidden()
                .accessibilityLabel("Live mode")
        }
    }

    var mode: some View {
        VStack(alignment: .leading, spacing: 7) {
            liveToggle.padding(.bottom, 3)
            HStack(spacing: 8) {
                Image(systemName: "rectangle.bottomthird.inset.filled")
                    .font(.system(size: 11))
                    .foregroundStyle(state.showDockBar ? P.canopy : P.ink3)
                Text("Floating bar above Dock").font(T.label).foregroundStyle(P.ink)
                Spacer()
                Toggle("", isOn: $state.showDockBar)
                    .toggleStyle(.switch).controlSize(.small).labelsHidden()
                    .accessibilityLabel("Floating bar above Dock")
            }
            .padding(.bottom, 3)
            HStack(spacing: 8) {
                Image(systemName: "keyboard")
                    .font(.system(size: 11))
                    .foregroundStyle(P.ink3)
                Text("Input").font(T.label).foregroundStyle(P.ink)
                Spacer()
                Picker("", selection: $state.inputPreference) {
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
                .animation(Theme.Motion.snappy, value: state.mode)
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
                                Text("Stop").font(T.label).foregroundStyle(P.ink)
                            }
                            .padding(.horizontal, 9).frame(height: 26)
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
                                    .transition(.move(edge: .top).combined(with: .opacity))
                            }
                        }
                    }
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
                .animation(Theme.Motion.soft, value: t.steps)
            }
        }
    }

    func stepRow(_ s: Step, time: Double) -> some View {
        HStack(spacing: 8) {
            StepGlyph(status: s.status, time: time).background(Circle().fill(P.surfaceSunken))
            Text(s.text).font(s.status == .active || s.status == .waiting ? T.headline : T.body)
                .foregroundStyle(s.status == .todo ? P.ink3 : P.ink).lineLimit(1)
            Spacer()
            if s.status == .waiting {
                Text("in \(state.countdown) s").font(T.mono).foregroundStyle(P.hold)
            } else if s.totalMs > 0 {
                Text(String(format: "%.1f s", s.totalMs / 1000)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
            }
        }
        .frame(height: 24)
        .accessibilityElement(children: .combine)
        .accessibilityValue("\(s.status.rawValue), \(String(format: "%.1f", s.totalMs / 1000)) seconds")
    }

    var recent: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionHeader(text: "Recent", trailing: AnyView(Button("See all", action: openHistory).buttonStyle(LinkButton())))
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
                .accessibilityElement(children: .combine)
            }
        }
    }

    var footer: some View {
        HStack(spacing: 14) {
            Button("History", action: openHistory).buttonStyle(LinkButton())
            Button("Settings", action: openSettings).buttonStyle(LinkButton())
            Button("Setup", action: openOnboarding).buttonStyle(LinkButton())
            Spacer()
            Button("Quit") { NSApp.terminate(nil) }.buttonStyle(LinkButton())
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
