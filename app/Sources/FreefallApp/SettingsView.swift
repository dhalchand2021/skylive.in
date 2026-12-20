import FreefallClient
import FreefallCore
import SwiftUI

/// Settings: 700 x 520, sidebar + grouped forms.
struct SettingsView: View {
    enum Pane: String, CaseIterable, Identifiable {
        case general = "General", voice = "Voice", models = "Models", safety = "Safety", shortcuts = "Shortcuts", privacy = "Privacy", about = "About"
        var id: String { rawValue }
        var icon: (String, Color) {
            switch self {
            case .general: return ("gearshape.fill", P.ink2)
            case .voice: return ("mic.fill", P.canopyText)
            case .models: return ("cpu", P.skyText)
            case .safety: return ("shield.fill", P.holdText)
            case .shortcuts: return ("command", P.ink2)
            case .privacy: return ("lock.fill", P.landedText)
            case .about: return ("info", P.ink2)
            }
        }
    }

    @ObservedObject var state: AppState
    var openOnboarding: () -> Void = {}
    @State var pane: Pane? = .general
    @StateObject var mic = MicrophonePermission()
    @StateObject var perms = PermissionsModel()

    var body: some View {
        NavigationSplitView {
            List(Pane.allCases, selection: $pane) { p in
                Label {
                    Text(p.rawValue).font(T.body)
                } icon: {
                    Image(systemName: p.icon.0).font(.system(size: 10, weight: .semibold)).foregroundStyle(P.surface)
                        .frame(width: 20, height: 20)
                        .background(RoundedRectangle(cornerRadius: 5).fill(p.icon.1))
                }
                .tag(p)
            }
            .navigationSplitViewColumnWidth(170)
        } detail: {
            Group {
                switch pane ?? .general {
                case .general: general
                case .models: models
                case .safety: safety
                case .privacy: privacy
                case .shortcuts: shortcuts
                case .voice: voice
                case .about: about
                }
            }
            .formStyle(.grouped)
            .toggleStyle(CanopySwitch())
            .safeAreaInset(edge: .top, spacing: 0) {
                Text((pane ?? .general).rawValue).font(T.title).foregroundStyle(P.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20).padding(.top, 14)
            }
        }
        .tint(P.canopy)
        .frame(width: 700, height: 520)
    }

    var general: some View {
        Form {
            Section(header: FormHeader("Behaviour")) {
                LabeledContent("Input mode") {
                    ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent).frame(width: 320)
                }
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text("Speed")
                        Spacer()
                        Text("Careful").font(T.caption).foregroundStyle(P.ink3)
                        Slider(value: $state.speed, in: 0...1, step: 0.5).frame(width: 150)
                            .accessibilityLabel("Speed")
                        Text("Fast").font(T.caption).foregroundStyle(P.ink3)
                    }
                    Text("Careful waits for the screen to settle after every step.").font(T.callout).foregroundStyle(P.ink2)
                }
                Toggle("Show the buddy", isOn: $state.showBuddy)
                Toggle("Keep Drop visible while idle", isOn: $state.keepBuddyWhenIdle)
                    .disabled(!state.showBuddy)
                Toggle("Show floating Dock bar", isOn: $state.showDockBar)
                Toggle("Follow my cursor when idle", isOn: $state.followCursor)
            }
        }
    }

    var safetySection: some View {
        Section(header: FormHeader("Safety")) {
            Toggle(isOn: $state.confirmRisky) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Ask before sending, deleting, paying or entering a password")
                    Text("Everything else runs without asking. Off: Freefall never asks.").font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Stepper(value: $state.countdown, in: 1...10) {
                HStack { Text("Countdown"); Spacer(); Text("\(state.countdown) s").font(T.mono.monospacedDigit()).foregroundStyle(P.ink2) }
            }
            Toggle(isOn: $state.driveConsent) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Allow Drive mode")
                    Text("Drive uses your real mouse and keyboard. Press Esc twice to stop.").font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent("Stop") { Text("Esc twice, always on").foregroundStyle(P.ink2) }
            VStack(alignment: .leading, spacing: 4) {
                Picker("Pointer tolerance", selection: $state.pointerTolerance) {
                    ForEach(PointerTolerance.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .accessibilityLabel("Pointer tolerance")
                Text(state.pointerTolerance.note + " Used in Drive and Dry-run.").font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    // MARK: - Service (Models pane)

    private var connectButtonTitle: String? {
        switch state.status {
        case .off: return "Connect"
        case .unreachable: return "Try again"
        default: return nil
        }
    }

    var serviceSection: some View {
        Section(header: FormHeader("Service")) {
            if let info = state.readiness.bannerInfo {
                let duplicateConnect = connectButtonTitle != nil && info.action == .retry
                let action = duplicateConnect ? nil : serviceAction(info.action)
                StatusBanner(title: info.title, detail: info.detail, diagnostic: info.diagnostic,
                             style: info.style,
                             actionTitle: action == nil ? nil : info.actionTitle,
                             action: action)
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
                    Text("Freefall starts a helper on this Mac when nothing answers.").font(T.callout).foregroundStyle(P.ink2)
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
                        .font(T.callout).foregroundStyle(P.ink2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.top, 4)
            }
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

    private func serviceAction(_ action: ReadinessAction?) -> (() -> Void)? {
        guard let action else { return nil }
        switch action {
        case .finishSetup: return openOnboarding
        case .reviewSharing: return { state.connect() }
        case .openPermission(let pane): return { PermissionsModel.open(pane) }
        case .retry: return { state.connect() }
        case .openSettings, .openModels: return nil
        }
    }

    @State var keyDraft = KeychainDraft()
    @State var keyAccount = "OPENAI_API_KEY"

    var models: some View {
        Form {
            serviceSection
            Section(header: FormHeader("Subscription accounts")) {
                SubscriptionAccountsSection(state: state, title: "Signed in on this Mac", compact: false)
                Text("Use a coding harness or subscription CLI you already signed in with. No API key needed; Freefall only runs the CLI.")
                    .font(T.callout).foregroundStyle(P.ink2)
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
                    .font(T.callout).foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
                DisclosureGroup("Details") {
                    Text("Freefall passes the selected model's key, the Live model's key when used, and the OpenAI key for voice and safety checks to its local helper for that process only. A service you start yourself uses its own settings. Saving a key or changing the model restarts that helper.")
                        .font(T.callout).foregroundStyle(P.ink2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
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

    var safety: some View { Form { safetySection } }

    var privacy: some View {
        Form {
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
                Text(state.sendingText + ".").font(T.callout).foregroundStyle(P.ink2)
                Text(state.captureMode == .screen
                     ? "While Freefall runs, the display, your voice and the active app's text go to the model."
                     : "Only that app's windows are sent; everything else is blacked out, and Freefall reads and acts in that app only.")
                    .font(T.callout).foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Section(header: FormHeader("What the model sees")) {
                Toggle("Let the model see Freefall", isOn: $state.letModelSeeFreefall)
                Text("Off: the buddy, pills and popover are hidden from screen capture.").font(T.callout).foregroundStyle(P.ink2)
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

    var shortcuts: some View {
        Form {
            Section(header: FormHeader("Keys")) {
                LabeledContent("Push to talk") { Keycap(text: Freefall.talkShortcut) }
                LabeledContent("Stop everything") { Keycap(text: "Esc Esc") }
                LabeledContent("Confirm / cancel") { HStack { Keycap(text: "Return"); Keycap(text: "Esc") } }
            }
        }
    }

    var voice: some View {
        Form {
            Section(header: FormHeader("Voice")) {
                LabeledContent("Microphone") { Text("System default").foregroundStyle(P.ink2) }
                Text("The microphone opens while you hold the talk keys, and stays open while Live is on.").font(T.callout).foregroundStyle(P.ink2)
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
                    Slider(value: $state.voiceRate, in: 0...1).frame(width: 150)
                        .accessibilityLabel("Voice rate")
                    Text("Fast").font(T.caption).foregroundStyle(P.ink3)
                }
                .disabled(!state.voiceOn)
                Text(state.voiceEngine == .system
                     ? "Spoken on this Mac: no key, nothing leaves your computer. The talk keys or Esc stop it at once."
                     : (KeychainStore.has(account: "OPENAI_API_KEY")
                        ? "Each reply's text goes to OpenAI with your OpenAI key and plays as it streams. The talk keys or Esc stop it at once."
                        : "Needs an OpenAI key in Models. Until then replies are spoken on this Mac."))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Live mode")) {
                Picker("Live backend", selection: $state.liveProvider) {
                    Text("Gemini Live (gemini-4-live)").tag("gemini-live:gemini-4-live")
                    Text("OpenAI Realtime (gpt-realtime-2.1)").tag("openai-realtime:gpt-realtime-2.1")
                }
                Text("Live mode needs a Gemini or OpenAI key in Models. Other tasks use the provider you picked in Models.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var about: some View {
        Form {
            Section {
                HStack(spacing: 12) {
                    DropMark(size: 36)
                    VStack(alignment: .leading) {
                        Text("Freefall").font(T.title)
                        Text("Version \(Freefall.version). Open source, model-agnostic.").font(T.callout).foregroundStyle(P.ink2)
                    }
                }
            }
        }
    }
}
