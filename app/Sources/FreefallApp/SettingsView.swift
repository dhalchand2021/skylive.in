import FreefallClient
import FreefallCore
import SwiftUI

/// Coordinates which section of the Freefall Desktop Hub is shown.
final class DesktopAppRouter: ObservableObject {
    @Published var selectedPane: SettingsView.Pane?

    init(selectedPane: SettingsView.Pane? = .overview) {
        self.selectedPane = selectedPane
    }
}

/// Freefall Desktop Hub: sidebar navigation + Overview guide, Activity, Models,
/// Voice & Mic, Safety & Privacy, and General & Dock.
struct SettingsView: View {
    enum Pane: String, CaseIterable, Identifiable {
        case overview = "Overview"
        case activity = "Activity"
        case models = "Models"
        case voiceMic = "Voice & Mic"
        case safetyPrivacy = "Safety & Privacy"
        case general = "General & Dock"

        var id: String { rawValue }

        var icon: (String, Color) {
            switch self {
            case .overview: return ("house.fill", P.canopyDeep)
            case .activity: return ("clock.arrow.circlepath", P.skyText)
            case .models: return ("cpu", P.ink)
            case .voiceMic: return ("mic.fill", P.canopyText)
            case .safetyPrivacy: return ("shield.fill", P.landedText)
            case .general: return ("slider.horizontal.3", P.ink2)
            }
        }
    }

    @ObservedObject var state: AppState
    @ObservedObject var router: DesktopAppRouter
    var openOnboarding: () -> Void = {}
    @StateObject private var mic = MicrophonePermission()
    @StateObject private var perms = PermissionsModel()
    @State private var keyDraft = KeychainDraft()
    @State private var keyAccount = "OPENAI_API_KEY"
    @ObservedObject private var accessibility = AccessibilitySettings.shared

    init(state: AppState, router: DesktopAppRouter? = nil, openOnboarding: @escaping () -> Void = {}) {
        self.state = state
        self.router = router ?? DesktopAppRouter(selectedPane: .overview)
        self.openOnboarding = openOnboarding
    }

    private var activePane: Pane {
        router.selectedPane ?? .overview
    }

    var body: some View {
        NavigationSplitView {
            List(Pane.allCases, selection: $router.selectedPane) { p in
                HStack(spacing: 10) {
                    IconTile(
                        symbol: p.icon.0,
                        color: p.icon.1,
                        size: 26,
                        symbolSize: 13,
                        cornerRadius: 6,
                        filled: true,
                        weight: .semibold
                    )
                    Text(p.rawValue)
                        .font(activePane == p ? T.headline : T.body)
                        .foregroundStyle(P.ink)
                }
                .padding(.vertical, 3)
                .tag(p)
            }
            .listStyle(.sidebar)
            .navigationSplitViewColumnWidth(min: 190, ideal: 200, max: 230)
        } detail: {
            Group {
                switch activePane {
                case .overview: overview
                case .activity:
                    HistoryView(state: state, embedded: true)
                case .models: models
                case .voiceMic: voiceMic
                case .safetyPrivacy: safetyPrivacy
                case .general: general
                }
            }
            .toggleStyle(CanopySwitch())
            .safeAreaInset(edge: .top, spacing: 0) {
                HStack(spacing: 10) {
                    Text(activePane.rawValue)
                        .font(T.title)
                        .foregroundStyle(P.ink)
                    Spacer()
                }
                .padding(.horizontal, 20)
                .padding(.top, 14)
                .padding(.bottom, activePane == .activity ? 10 : 6)
                .background(activePane == .activity ? P.surface : Color.clear)
                .overlay(alignment: .bottom) {
                    if activePane == .activity {
                        Divider().overlay(P.hairline)
                    }
                }
            }
        }
        .tint(P.canopy)
        .frame(minWidth: 740, minHeight: 540)
        .onAppear {
            state.refreshMicrophones()
            perms.refresh()
            mic.refresh()
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            state.refreshMicrophones()
            perms.refresh()
            mic.refresh()
        }
    }

    // MARK: - Overview

    var overview: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                currentSetupStrip
                modesGuideSection
                inputMethodsSection
                rulesSection
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var currentSetupStrip: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                DropMark(size: 24)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Current setup")
                        .font(T.headline)
                        .foregroundStyle(P.ink)
                    Text("\(state.provider) · \(state.model)")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                        .lineLimit(1)
                }
                Spacer()
                StatusChip(label: state.readiness.chipLabel, tone: state.readiness.chipTone)
                if let title = connectButtonTitle {
                    Button(title) { state.connect() }
                        .buttonStyle(PrimaryButton(minHeight: 32))
                        .accessibilityLabel(title == "Try again" ? "Try connecting again" : "Connect to the local service")
                }
            }

            if let info = state.readiness.bannerInfo {
                let duplicateConnect = connectButtonTitle != nil && info.action == .retry
                let action = duplicateConnect ? nil : serviceAction(info.action)
                StatusBanner(
                    title: info.title,
                    detail: info.detail,
                    diagnostic: info.diagnostic,
                    style: info.style,
                    actionTitle: action == nil ? nil : info.actionTitle,
                    action: action
                )
            }
            if let err = state.lastError, !err.isEmpty {
                let displayMessage = state.lastDiagnostic.map { ConnectionCopy.plain(rawError: $0).detail } ?? err
                InlineNotice(message: displayMessage, diagnostic: state.lastDiagnostic, onDismiss: { state.dismissError() })
            }

            Divider().overlay(P.hairline)

            HStack(spacing: 16) {
                setupStat(label: "Mode", value: state.mode.title) {
                    router.selectedPane = .general
                }
                Divider().frame(height: 28).overlay(P.hairline)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Microphone")
                        .font(T.caption)
                        .foregroundStyle(P.ink3)
                    microphoneMenuButton(maxWidth: 200)
                }
                Divider().frame(height: 28).overlay(P.hairline)
                setupStat(label: "Dock", value: state.hideFromDock ? "Hidden" : "Shown") {
                    router.selectedPane = .general
                }
                Spacer(minLength: 0)
            }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(P.hairline, lineWidth: 0.5))
    }

    private func setupStat(label: String, value: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 2) {
                Text(label)
                    .font(T.caption)
                    .foregroundStyle(P.ink3)
                Text(value)
                    .font(T.headline)
                    .foregroundStyle(P.ink)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Open \(label) settings")
    }

    private var modesGuideSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("How modes differ")
                .font(T.headline)
                .foregroundStyle(P.ink)
            HStack(alignment: .top, spacing: 12) {
                modeCard(
                    mode: .guide,
                    symbol: "hand.point.up.left.fill",
                    color: P.skyText,
                    badge: "Read only",
                    summary: "Watch & explain only.",
                    detail: "Highlights where to click and tells you what to do. Never moves your mouse or types."
                )
                modeCard(
                    mode: .dryRun,
                    symbol: "play.rectangle.on.rectangle.fill",
                    color: P.holdText,
                    badge: "Preview",
                    summary: "Preview the plan.",
                    detail: "Runs the model and shows the exact clicks and keystrokes it would make, without executing them."
                )
                modeCard(
                    mode: .drive,
                    symbol: "cursorarrow.motionlines",
                    color: P.canopyText,
                    badge: "Full control",
                    summary: "Hands-free execution.",
                    detail: "Uses your real mouse and keyboard to finish the task. Asks before risky actions; press Esc twice to stop instantly."
                )
            }
            Text("Background mode is also available in the mode switcher to act in your apps without taking over your pointer.")
                .font(T.caption)
                .foregroundStyle(P.ink3)
        }
    }

    private func modeCard(mode: InputMode, symbol: String, color: Color, badge: String, summary: String, detail: String) -> some View {
        let selected = state.mode == mode
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                IconTile(symbol: symbol, color: color, size: 28, symbolSize: 14, cornerRadius: 7)
                Spacer(minLength: 4)
                Text(badge)
                    .font(T.caption)
                    .foregroundStyle(color)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(Capsule().fill(color.opacity(0.14)))
            }
            Text(mode.title)
                .font(T.headline)
                .foregroundStyle(P.ink)
            Text(summary)
                .font(T.label)
                .foregroundStyle(P.ink2)
            Text(detail)
                .font(T.callout)
                .foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(12)
        .frame(maxWidth: .infinity, minHeight: 162, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
        .overlay(
            RoundedRectangle(cornerRadius: Theme.Radius.card)
                .stroke(selected ? P.canopy : P.hairline, lineWidth: selected ? 1.5 : 0.5)
        )
        .animation(accessibility.reduceMotion ? nil : Theme.Motion.snappy, value: state.mode)
    }

    private var inputMethodsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("How talking and typing differ")
                .font(T.headline)
                .foregroundStyle(P.ink)
            VStack(spacing: 0) {
                guideRow(
                    symbol: "mic.fill",
                    color: P.canopyText,
                    title: "Push-to-talk (\(Freefall.talkShortcut))",
                    detail: "Hold to ask one task, release to run. Best for quick commands."
                )
                Divider().overlay(P.hairline)
                guideRow(
                    symbol: "waveform",
                    color: P.skyText,
                    title: "Live voice",
                    detail: "Continuous two-way voice and screen session while Freefall watches and acts. Uses Gemini Live or OpenAI Realtime."
                )
                Divider().overlay(P.hairline)
                guideRow(
                    symbol: "keyboard",
                    color: P.ink2,
                    title: "Typing",
                    detail: "Type any request in the menu bar or floating Dock bar without a microphone."
                )
            }
            .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(P.hairline, lineWidth: 0.5))
        }
    }

    private var rulesSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Rules & safety")
                .font(T.headline)
                .foregroundStyle(P.ink)
            VStack(spacing: 0) {
                ruleRow(
                    symbol: "checkmark.shield.fill",
                    color: state.confirmRisky ? P.landedText : P.holdText,
                    title: "Confirmation rule",
                    detail: state.confirmRisky
                        ? "On. Asks before sending, deleting, paying or entering a password."
                        : "Off. Runs actions without asking first.",
                    actionTitle: "Change",
                    action: { router.selectedPane = .safetyPrivacy }
                )
                Divider().overlay(P.hairline)
                ruleRow(
                    symbol: "escape",
                    color: P.cutawayText,
                    title: "Emergency stop",
                    detail: "Press Esc twice to stop any task immediately. Always on.",
                    actionTitle: nil,
                    action: nil
                )
                Divider().overlay(P.hairline)
                ruleRow(
                    symbol: "lock.fill",
                    color: P.landedText,
                    title: "Privacy rule",
                    detail: "\(state.captureMode == .screen ? "Whole screen" : "Private mode: \(state.sharedApp ?? "one app")"). \(state.sendingText).",
                    actionTitle: "Review",
                    action: { router.selectedPane = .safetyPrivacy }
                )
                Divider().overlay(P.hairline)
                ruleRow(
                    symbol: "dock.rectangle",
                    color: P.ink2,
                    title: "Dock rule",
                    detail: state.hideFromDock
                        ? "Hidden from Dock. Freefall stays in your menu bar only."
                        : "Shown in Dock and Cmd+Tab switcher.",
                    actionTitle: "Change",
                    action: { router.selectedPane = .general }
                )
            }
            .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(P.hairline, lineWidth: 0.5))
        }
    }

    private func guideRow(symbol: String, color: Color, title: String, detail: String) -> some View {
        HStack(alignment: .center, spacing: 12) {
            IconTile(symbol: symbol, color: color, size: 30, symbolSize: 14, cornerRadius: 7)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(T.headline)
                    .foregroundStyle(P.ink)
                Text(detail)
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }

    private func ruleRow(symbol: String, color: Color, title: String, detail: String, actionTitle: String?, action: (() -> Void)?) -> some View {
        HStack(alignment: .center, spacing: 12) {
            IconTile(symbol: symbol, color: color, size: 30, symbolSize: 14, cornerRadius: 7)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(T.headline)
                    .foregroundStyle(P.ink)
                Text(detail)
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            if let actionTitle, let action {
                Button(actionTitle, action: action)
                    .buttonStyle(QuietButton(minHeight: 30))
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }

    // MARK: - General & Dock

    var general: some View {
        Form {
            Section(header: FormHeader("Behaviour")) {
                LabeledContent("Default mode") {
                    ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent)
                        .frame(width: 320)
                }
                Text(state.mode.note)
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text("Speed")
                        Spacer()
                        Text("Careful").font(T.caption).foregroundStyle(P.ink3)
                        Slider(value: $state.speed, in: 0...1, step: 0.5)
                            .frame(width: 150)
                            .accessibilityLabel("Speed")
                        Text("Fast").font(T.caption).foregroundStyle(P.ink3)
                    }
                    Text("Careful waits for the screen to settle after every step. Fast moves straight through.")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                }
                Toggle("Show the buddy", isOn: $state.showBuddy)
                Toggle("Keep Drop visible while idle", isOn: $state.keepBuddyWhenIdle)
                    .disabled(!state.showBuddy)
                Toggle("Show floating Dock bar", isOn: $state.showDockBar)
                Toggle("Follow my cursor when idle", isOn: $state.followCursor)
            }
            Section(header: FormHeader("Dock & menu bar")) {
                Toggle(isOn: $state.hideFromDock) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Hide from Dock")
                        Text("On: Freefall stays in your menu bar and does not sit in the Dock, even when this window is open. Off: shows Freefall in the Dock and Cmd+Tab switcher.")
                            .font(T.callout)
                            .foregroundStyle(P.ink2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            Section(header: FormHeader("Keyboard shortcuts")) {
                LabeledContent("Push to talk") { Keycap(text: Freefall.talkShortcut) }
                LabeledContent("Stop everything") { Keycap(text: "Esc Esc") }
                LabeledContent("Confirm / cancel") { HStack { Keycap(text: "Return"); Keycap(text: "Esc") } }
            }
            Section(header: FormHeader("About")) {
                HStack(spacing: 12) {
                    DropMark(size: 36)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Freefall").font(T.title)
                        Text("Version \(Freefall.version). Open source, model-agnostic.")
                            .font(T.callout)
                            .foregroundStyle(P.ink2)
                    }
                }
            }
        }
        .formStyle(.grouped)
    }

    // MARK: - Safety & Privacy

    var safetySection: some View {
        Section(header: FormHeader("Safety")) {
            Toggle(isOn: $state.confirmRisky) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Ask before sending, deleting, paying or entering a password")
                    Text("Everything else runs without asking. Off: Freefall never asks.")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                }
            }
            Stepper(value: $state.countdown, in: 1...10) {
                HStack {
                    Text("Countdown")
                    Spacer()
                    Text("\(state.countdown) s")
                        .font(T.mono.monospacedDigit())
                        .foregroundStyle(P.ink2)
                }
            }
            Toggle(isOn: $state.driveConsent) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Allow Drive mode")
                    Text("Drive uses your real mouse and keyboard. Press Esc twice to stop.")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                }
            }
            LabeledContent("Stop") {
                Text("Esc twice, always on").foregroundStyle(P.ink2)
            }
            VStack(alignment: .leading, spacing: 4) {
                Picker("Pointer tolerance", selection: $state.pointerTolerance) {
                    ForEach(PointerTolerance.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .accessibilityLabel("Pointer tolerance")
                Text(state.pointerTolerance.note + " Used in Drive and Dry-run.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
            }
        }
    }

    var safetyPrivacy: some View {
        Form {
            safetySection
            Section(header: FormHeader("What leaves your Mac")) {
                Picker("Share", selection: $state.captureMode) {
                    Text("Whole screen").tag(CaptureMode.screen)
                    Text("Private mode: one app").tag(CaptureMode.app)
                }
                .accessibilityLabel("What to share")
                if state.captureMode == .app {
                    Picker("App to share", selection: $state.privateApp) {
                        Text("Pick an app").tag("")
                        ForEach(Self.appChoices(state.privateApp), id: \.self) { Text($0).tag($0) }
                    }
                    .accessibilityLabel("App to share in Private mode")
                }
                Text(state.sendingText + ".")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                Text(state.captureMode == .screen
                     ? "While Freefall runs, the display, your voice and the active app's text go to the model."
                     : "Only that app's windows are sent; everything else is blacked out, and Freefall reads and acts in that app only.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Section(header: FormHeader("What the model sees")) {
                Toggle("Let the model see Freefall", isOn: $state.letModelSeeFreefall)
                Text("Off: the buddy, pills and popover are hidden from screen capture.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Permissions")) {
                permissionRow("Screen Recording", perms.screen) {
                    PermissionsModel.open("Privacy_ScreenCapture")
                }
                permissionRow("Accessibility", perms.accessibility) {
                    PermissionsModel.open("Privacy_Accessibility")
                }
                permissionRow("Microphone", mic.status == .authorized,
                              button: mic.status == .notDetermined ? "Allow" : "Open") {
                    Task { await mic.resolve { PermissionsModel.open("Privacy_Microphone") } }
                }
                .disabled(mic.requesting)
            }
            .onAppear {
                perms.refresh()
                mic.refresh()
            }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                perms.refresh()
                mic.refresh()
            }
        }
        .formStyle(.grouped)
    }

    // MARK: - Models

    private var connectButtonTitle: String? {
        switch state.status {
        case .off: return "Connect"
        case .unreachable: return "Try again"
        default: return nil
        }
    }

    var models: some View {
        Form {
            Section(header: FormHeader("How model sources differ")) {
                modelSourceRow(
                    symbol: "terminal.fill",
                    color: P.canopyText,
                    title: "Coding harnesses",
                    detail: "Antigravity, ChatGPT/Codex, OpenCode, Gemini CLI — uses a CLI you already signed into on this Mac, no API key needed."
                )
                modelSourceRow(
                    symbol: "key.fill",
                    color: P.skyText,
                    title: "API keys",
                    detail: "Gemini, OpenAI, Anthropic, OpenRouter — pay-as-you-go keys stored in your Mac Keychain."
                )
                modelSourceRow(
                    symbol: "desktopcomputer",
                    color: P.landedText,
                    title: "Local models",
                    detail: "Ollama, LM Studio, vLLM — runs on your own hardware, nothing leaves this Mac."
                )
            }
            serviceSection
            Section(header: FormHeader("Subscription accounts")) {
                SubscriptionAccountsSection(state: state, title: "Signed in on this Mac", compact: false)
                Text("Use a coding harness or subscription CLI you already signed in with. No API key needed; Freefall only runs the CLI.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Action models")) {
                actionModelRow(
                    title: "Visual grounder",
                    provider: $state.grounderProvider,
                    model: $state.grounderModel,
                    extraOptions: ["Auto"],
                    fallbackNote: { _ in "Uses default visual targeting" }
                )
                actionModelRow(
                    title: "Safety & routing",
                    provider: $state.deciderProvider,
                    model: $state.deciderModel,
                    extraOptions: ["Auto", "Local (offline)"],
                    fallbackNote: { $0 == "Local (offline)" ? "Instant offline checker" : "Auto (offline without OpenAI key)" }
                )
            }
            Section(header: FormHeader("API keys")) {
                Picker("Key", selection: $keyAccount) {
                    ForEach(BrainLaunch.keyAccounts, id: \.self) { account in
                        Text(Self.keyName(account)).tag(account)
                    }
                }
                .accessibilityLabel("API key provider")
                .onChange(of: keyAccount) { _, _ in
                    keyDraft = KeychainDraft()
                }
                if KeychainStore.has(account: keyAccount) && !keyDraft.replacing {
                    LabeledContent("Saved in Keychain") {
                        Button("Replace") { keyDraft.beginReplacement() }
                            .buttonStyle(QuietButton(minHeight: 32))
                            .accessibilityLabel("Replace saved API key")
                    }
                } else {
                    HStack {
                        SecureField("Paste the key", text: $keyDraft.value)
                            .accessibilityLabel("API key value")
                        Button("Save") {
                            if keyDraft.save(using: { KeychainStore.save($0, account: keyAccount) }) {
                                state.brainSettingsChanged()
                            }
                        }
                        .buttonStyle(SecondaryButton(minHeight: 32))
                        .disabled(!keyDraft.canSave)
                    }
                }
                if keyDraft.saveFailed {
                    InlineNotice(message: "Could not save to Keychain. Try again.")
                }
                Text("Keys stay in your login Keychain. Freefall only hands them to the local helper it starts on this Mac, never over the network or to files.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
                DisclosureGroup("Details") {
                    Text("Freefall passes the selected model's key, the Live model's key when used, and the OpenAI key for voice and safety checks to its local helper for that process only. A service you start yourself uses its own settings. Saving a key or changing the model restarts that helper.")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .formStyle(.grouped)
    }

    private func modelSourceRow(symbol: String, color: Color, title: String, detail: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            IconTile(symbol: symbol, color: color, size: 28, symbolSize: 13, cornerRadius: 7)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(T.label).foregroundStyle(P.ink)
                Text(detail).font(T.callout).foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 2)
    }

    var serviceSection: some View {
        Section(header: FormHeader("Local service")) {
            if let info = state.readiness.bannerInfo {
                let duplicateConnect = connectButtonTitle != nil && info.action == .retry
                let action = duplicateConnect ? nil : serviceAction(info.action)
                StatusBanner(
                    title: info.title,
                    detail: info.detail,
                    diagnostic: info.diagnostic,
                    style: info.style,
                    actionTitle: action == nil ? nil : info.actionTitle,
                    action: action
                )
                .listRowInsets(EdgeInsets(top: 6, leading: 0, bottom: 6, trailing: 0))
            }
            if let err = state.lastError, !err.isEmpty {
                let displayMessage = state.lastDiagnostic.map { ConnectionCopy.plain(rawError: $0).detail } ?? err
                InlineNotice(message: displayMessage, diagnostic: state.lastDiagnostic, onDismiss: { state.dismissError() })
                    .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
            }
            LabeledContent("Connection") {
                HStack(spacing: 8) {
                    StatusChip(label: state.readiness.chipLabel, tone: state.readiness.chipTone)
                    if let title = connectButtonTitle {
                        Button(title) { state.connect() }
                            .buttonStyle(QuietButton(minHeight: 32))
                            .accessibilityLabel(title == "Try again" ? "Try connecting again" : "Connect to the local service")
                    }
                }
            }
            Toggle(isOn: $state.autoStartBrain) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Start the local helper automatically")
                    Text("Freefall starts a helper on this Mac when nothing answers.")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                }
            }
            LabeledContent("Provider and model") {
                HStack {
                    Picker("Provider", selection: Binding(get: { state.provider }, set: { name in
                        state.provider = name
                        state.model = BrainLaunch.provider(named: name).defaultModel
                        state.brainSettingsChanged()
                    })) {
                        ForEach(state.availableProviders, id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden()
                    .frame(width: 110)
                    .accessibilityLabel("Provider")
                    ModelSelectorButton(provider: state.provider, model: $state.model, label: "Model") {
                        state.brainSettingsChanged()
                    }
                    .frame(minWidth: 230)
                }
            }
            LabeledContent("Service address") {
                Text(Self.friendlyServiceAddress(state.brainURL))
                    .foregroundStyle(P.ink2)
            }
            DisclosureGroup("Details") {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Custom address").font(T.caption).foregroundStyle(P.ink2)
                    TextField("Local address", text: $state.brainURL)
                        .font(T.mono)
                        .textFieldStyle(.roundedBorder)
                        .accessibilityLabel("Service address")
                    Text("The local address Freefall connects to on this Mac. Change it only if you run the service yourself somewhere else.")
                        .font(T.callout)
                        .foregroundStyle(P.ink2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.top, 4)
            }
        }
    }

    // MARK: - Voice & Mic

    var voiceMic: some View {
        Form {
            Section(header: FormHeader("Microphone")) {
                HStack(spacing: 8) {
                    Picker("Microphone", selection: Binding(
                        get: { state.effectiveMicrophoneUID },
                        set: { state.microphoneUID = $0 }
                    )) {
                        Text("System default").tag("")
                        ForEach(state.availableMicrophones) { device in
                            Text(device.isDefault ? "\(device.name) (System default)" : device.name)
                                .tag(device.uid)
                        }
                    }
                    .accessibilityLabel("Microphone")
                    Button {
                        state.refreshMicrophones()
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                    .buttonStyle(SecondaryButton(minHeight: 32))
                    .help("Refresh microphone list")
                    .accessibilityLabel("Refresh microphones")
                }
                Text("Used for push-to-talk and Live voice. If an external mic is unplugged, Freefall falls back to your Mac's default mic.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Section(header: FormHeader("Input preference")) {
                Picker("Input", selection: $state.inputPreference) {
                    Text("Voice").tag(InputPreference.voice)
                    Text("Both").tag(InputPreference.both)
                    Text("Typing").tag(InputPreference.text)
                }
                .pickerStyle(.segmented)
                .accessibilityLabel("Input preference")
                Text(inputPreferenceNote)
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Spoken replies")) {
                Toggle("Speak replies", isOn: $state.voiceOn)
                Picker("Voice engine", selection: $state.voiceEngine) {
                    Text("On this Mac").tag(SpeechSettings.Engine.system)
                    Text("OpenAI (cloud)").tag(SpeechSettings.Engine.openai)
                }
                .disabled(!state.voiceOn)
                .onChange(of: state.voiceEngine) { _, _ in state.voiceName = "" }
                Picker("Voice", selection: $state.voiceName) {
                    Text("Default").tag("")
                    if state.voiceEngine == .system {
                        ForEach(SystemSpeech.voices, id: \.id) { v in Text(v.name).tag(v.id) }
                    } else {
                        ForEach(SpeechSettings.cloudVoices, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                }
                .disabled(!state.voiceOn)
                HStack {
                    Text("Rate")
                    Spacer()
                    Text("Slow").font(T.caption).foregroundStyle(P.ink3)
                    Slider(value: $state.voiceRate, in: 0...1)
                        .frame(width: 150)
                        .accessibilityLabel("Voice rate")
                    Text("Fast").font(T.caption).foregroundStyle(P.ink3)
                }
                .disabled(!state.voiceOn)
                Text(state.voiceEngine == .system
                     ? "Spoken on this Mac: no key, nothing leaves your computer. The talk keys or Esc stop it at once."
                     : (KeychainStore.has(account: "OPENAI_API_KEY")
                        ? "Each reply's text goes to OpenAI with your OpenAI key and plays as it streams. The talk keys or Esc stop it at once."
                        : "Needs an OpenAI key in Models. Until then replies are spoken on this Mac."))
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Live voice backend")) {
                Picker("Live backend", selection: $state.liveProvider) {
                    Text("Gemini Live (gemini-4-live)").tag("gemini-live:gemini-4-live")
                    Text("OpenAI Realtime (gpt-realtime-2.1)").tag("openai-realtime:gpt-realtime-2.1")
                }
                Text("Live voice needs a Gemini or OpenAI key in Models. Other tasks use the provider you picked in Models.")
                    .font(T.callout)
                    .foregroundStyle(P.ink2)
            }
        }
        .formStyle(.grouped)
        .onAppear {
            state.refreshMicrophones()
        }
    }

    private var inputPreferenceNote: String {
        switch state.inputPreference {
        case .voice: return "Voice hides typing hints so Freefall stays speech-first."
        case .both: return "Both enables typing and push-to-talk together."
        case .text: return "Typing disables microphone triggers and push-to-talk."
        }
    }

    private func microphoneMenuButton(maxWidth: CGFloat) -> some View {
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
            HStack(spacing: 4) {
                Text(state.selectedMicrophoneName)
                    .font(T.headline)
                    .foregroundStyle(P.ink)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(P.ink2)
                    .accessibilityHidden(true)
            }
            .frame(maxWidth: maxWidth, alignment: .leading)
        }
        .menuStyle(.borderlessButton)
        .fixedSize(horizontal: true, vertical: false)
        .help("Choose microphone input")
        .accessibilityLabel("Microphone, \(state.selectedMicrophoneName)")
    }

    // MARK: - Helpers

    private func serviceAction(_ action: ReadinessAction?) -> (() -> Void)? {
        guard let action else { return nil }
        switch action {
        case .finishSetup: return openOnboarding
        case .reviewSharing, .retry: return { state.connect() }
        case .openPermission(let pane): return { PermissionsModel.open(pane) }
        case .openSettings: return { router.selectedPane = .safetyPrivacy }
        case .openModels: return { router.selectedPane = .models }
        }
    }

    static func friendlyServiceAddress(_ urlString: String) -> String {
        if let local = BrainLaunch.localEndpoint(urlString) {
            return "This Mac (port \(local.port))"
        }
        if let host = URL(string: urlString)?.host, !host.isEmpty {
            return "Custom host (\(host))"
        }
        return "Custom address"
    }

    static func keyName(_ account: String) -> String {
        switch account {
        case "OPENAI_API_KEY": return "OpenAI"
        case "OPENROUTER_API_KEY": return "OpenRouter"
        case "ANTHROPIC_API_KEY": return "Anthropic"
        case "GEMINI_API_KEY": return "Gemini"
        default: return account.replacingOccurrences(of: "_API_KEY", with: "")
        }
    }

    func actionModelRow(title: String, provider: Binding<String>, model: Binding<String>,
                        extraOptions: [String], fallbackNote: (String) -> String) -> some View {
        LabeledContent(title) {
            HStack {
                Picker("\(title) provider", selection: Binding(get: { provider.wrappedValue }, set: { name in
                    provider.wrappedValue = name
                    model.wrappedValue = extraOptions.contains(name) ? "" : BrainLaunch.provider(named: name).defaultModel
                    state.brainSettingsChanged()
                })) {
                    ForEach(extraOptions, id: \.self) { Text($0).tag($0) }
                    ForEach(AppState.availableProviders(selected: provider.wrappedValue, agentAccounts: state.agentAccounts), id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                .frame(width: 120)
                .accessibilityLabel("\(title) provider")
                if !extraOptions.contains(provider.wrappedValue) {
                    ModelSelectorButton(provider: provider.wrappedValue, model: model, label: "\(title) model") {
                        state.brainSettingsChanged()
                    }
                    .frame(minWidth: 220)
                } else {
                    Text(fallbackNote(provider.wrappedValue)).font(T.callout).foregroundStyle(P.ink3)
                }
            }
        }
    }

    /// Running apps for the Private mode picker, keeping the saved one listed.
    static func appChoices(_ saved: String) -> [String] {
        var apps = AppState.shareableApps()
        if !saved.isEmpty, !apps.contains(saved) { apps.insert(saved, at: 0) }
        return apps
    }

    func permissionRow(_ name: String, _ ok: Bool, button: String = "Open", action: @escaping () -> Void) -> some View {
        LabeledContent(name) {
            HStack {
                Image(systemName: ok ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(ok ? P.landedText : P.ink3)
                    .accessibilityHidden(true)
                Button(button, action: action)
                    .buttonStyle(QuietButton(minHeight: 32))
                    .accessibilityLabel(button == "Allow" ? "Allow \(name) access" : "Open \(name) settings")
            }
        }
    }
}
