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
            case .general: return ("gearshape.fill", .gray)
            case .voice: return ("mic.fill", P.canopy)
            case .models: return ("cpu", P.sky)
            case .safety: return ("shield.fill", P.hold)
            case .shortcuts: return ("command", .gray)
            case .privacy: return ("lock.fill", P.landed)
            case .about: return ("info", .gray)
            }
        }
    }

    @ObservedObject var state: AppState
    @AppStorage(InterfaceLanguage.preferenceKey) private var interfaceLanguage = InterfaceLanguage.system
    @ViewState var pane: Pane? = .general
    @StateObject var mic = MicrophonePermission()
    @StateObject var appNotes = AppNotesModel()
    @ViewState var reportNote: String?
    @ViewState var noteApp = ""
    @ViewState var noteText = ""
    /// The app whose notes Remove is about to delete (asks first).
    @ViewState var removeNotesApp: String?

    var body: some View {
        NavigationSplitView {
            List(Pane.allCases, selection: $pane) { p in
                Label {
                    Text(L10n.text(p.rawValue)).font(T.body)
                } icon: {
                    Image(systemName: p.icon.0).font(.system(size: 10, weight: .semibold)).foregroundStyle(.white)
                        .frame(width: 20, height: 20)
                        .background(RoundedRectangle(cornerRadius: 5).fill(p.icon.1.opacity(0.85)))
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
                Text(L10n.text((pane ?? .general).rawValue)).font(T.title).foregroundStyle(P.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20).padding(.top, 14)
            }
        }
        .tint(P.canopy)
        .frame(width: 700, height: 520)
    }

    var general: some View {
        Form {
            Section(header: FormHeader(L10n.text("Interface language"))) {
                Picker(L10n.text("Interface language"), selection: $interfaceLanguage) {
                    ForEach(InterfaceLanguage.allCases) { language in
                        Text(language.displayName).tag(language)
                    }
                }
                Text(L10n.text("Language changes take effect the next time Freefall opens."))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader(L10n.text("Behaviour"))) {
                LabeledContent(L10n.text("Input mode")) {
                    ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent).frame(width: 320)
                }
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text(L10n.text("Speed")).accessibilityHidden(true)
                        Spacer()
                        Text(L10n.text("Careful")).font(T.caption).foregroundStyle(P.ink3)
                        Slider(value: $state.speed, in: 0...1, step: 0.5).frame(width: 150)
                            .accessibilityLabel(L10n.text("Speed"))
                        Text(L10n.text("Fast")).font(T.caption).foregroundStyle(P.ink3)
                    }
                    Text(L10n.text("Careful waits for the screen to settle after every step.")).font(T.callout).foregroundStyle(P.ink2)
                }
                Toggle(L10n.text("Show the buddy"), isOn: $state.showBuddy)
                Toggle(L10n.text("Follow my cursor when idle"), isOn: $state.followCursor)
            }
            Section(header: FormHeader(L10n.text("Drawing on screen"))) {
                Toggle(isOn: $state.drawingOn) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.text("Let Freefall draw on my screen"))
                        Text(L10n.text("Boxes, arrows, numbered steps, notes and written answers. Esc clears them; click one to dismiss it."))
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Toggle(isOn: $state.drawingsVisible) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.text("Let the model see its drawings"))
                        Text(L10n.text("On: the drawings are in the screenshots, so the model can check where it drew. Private mode never includes them."))
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Picker(L10n.text("Pointer speed"), selection: $state.cursorSpeed) {
                    Text(L10n.text("Slow")).tag(Theme.Buddy.Speed.slow)
                    Text(L10n.text("Normal")).tag(Theme.Buddy.Speed.normal)
                    Text(L10n.text("Fast")).tag(Theme.Buddy.Speed.fast)
                }
                .pickerStyle(.segmented)
            }
            startupSection
            safetySection
            brainSection
            Section(header: FormHeader(L10n.text("Setup"))) {
                LabeledContent(L10n.text("Onboarding")) {
                    Button(L10n.text("Run onboarding again")) { state.runOnboarding() }
                        .accessibilityHint(L10n.text("Opens the first-run setup from the start. Your settings and consent stay."))
                }
            }
        }
    }

    var safetySection: some View {
        Section(header: FormHeader(L10n.text("Safety"))) {
            Toggle(isOn: $state.confirmRisky) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.text("Ask before sending, deleting, paying or entering a password"))
                    Text(L10n.text("Off: Freefall asks only before quitting an app or closing a window or tab.")).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Stepper(value: $state.countdown, in: 1...10) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack { Text(L10n.text("Countdown")); Spacer(); Text("\(state.countdown) s").font(T.mono.monospacedDigit()).foregroundStyle(P.ink2) }
                    Text(L10n.text("How long a confirmation waits. If you don't choose Now, Freefall does not do it.")).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Toggle(isOn: $state.driveConsent) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.text("Allow Drive mode"))
                    Text(L10n.text("Drive uses your real mouse and keyboard. Press Esc twice to stop.")).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent(L10n.text("Stop")) { Text(L10n.text("Esc twice, always on")).foregroundStyle(P.ink2) }
            VStack(alignment: .leading, spacing: 4) {
                Picker(L10n.text("Pointer tolerance"), selection: $state.pointerTolerance) {
                    ForEach(PointerTolerance.allCases, id: \.self) { Text(L10n.text($0.title)).tag($0) }
                }
                .pickerStyle(.segmented)
                Text(state.pointerTolerance.note + L10n.text(" Used in Drive and Dry-run.")).font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var brainSection: some View {
        Section(header: FormHeader(L10n.text("Brain"))) {
            LabeledContent(L10n.text("Brain")) {
                HStack(spacing: 8) {
                    statusDot
                    TextField("", text: $state.brainURL).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 230)
                    if case .unreachable = state.status { Button(L10n.text("Retry")) { state.connect() } }
                }
            }
            if let note = state.brainNote {
                Text(note).font(T.callout).foregroundStyle(P.ink2).textSelection(.enabled)
            }
            Toggle(isOn: $state.autoStartBrain) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.text("Start the brain automatically"))
                    Text(L10n.text("When nothing answers at a local brain URL, Freefall starts one with your model and keys."))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent(L10n.text("Provider and model")) {
                HStack {
                    Picker("", selection: Binding(get: { state.provider }, set: { name in
                        state.provider = name
                        state.model = ModelChoice.preselectedModel(provider: name)
                        state.brainSettingsChanged()
                    })) {
                        ForEach(BrainLaunch.providers, id: \.name) { Text(L10n.text($0.name)).tag($0.name) }
                    }.labelsHidden().frame(width: 110)
                    TextField("", text: $state.model).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 130)
                        .onSubmit { state.brainSettingsChanged() }
                }
            }
            ModelPicksNote(provider: state.provider, model: state.model)
            ChatGPTPlanRow(state: state)
        }
    }

    var statusDot: some View {
        let (text, color): (String, Color) = {
            switch state.status {
            case .connected: return (L10n.text("Connected"), P.landed)
            case .connecting: return (L10n.text("Connecting"), P.hold)
            case .unreachable: return (L10n.text("Not reachable"), P.cutaway)
            case .off: return (L10n.text("Not connected"), P.ink3)
            }
        }()
        return HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(text).font(T.caption).foregroundStyle(P.ink2)
        }
    }

    @ViewState var keyDraft = KeychainDraft()
    @ViewState var keyAccount = "OPENAI_API_KEY"

    var models: some View {
        Form {
            brainSection
            Section(header: FormHeader(L10n.text("API keys"))) {
                Picker(L10n.text("Key"), selection: $keyAccount) {
                    ForEach(BrainLaunch.keyAccounts, id: \.self) { Text($0).font(T.mono) }
                }
                .onChange(of: keyAccount) { _, _ in
                    keyDraft = KeychainDraft()
                }
                if KeychainStore.has(account: keyAccount) && !keyDraft.replacing {
                    LabeledContent(L10n.text("Saved in Keychain")) {
                        Button(L10n.text("Replace")) { keyDraft.beginReplacement() }
                    }
                } else {
                    HStack {
                        SecureField(L10n.text("Paste the key"), text: $keyDraft.value)
                        Button(L10n.text("Save")) {
                            if keyDraft.save(using: { KeychainStore.save($0, account: keyAccount) }) {
                                state.keySaved(account: keyAccount)
                            }
                        }.disabled(!keyDraft.canSave)
                    }
                }
                if keyDraft.saveFailed { Text(L10n.text("Could not save to Keychain. Try again.")).foregroundStyle(.red) }
                Text(L10n.text("Keys stay in your login Keychain. Freefall hands the selected model's key (and the OpenAI key, for voice) only to the brain it starts on this Mac, as that process's environment: never over the network, never to files or logs. Saving a key or changing the model restarts that brain. A brain you start yourself, or a remote one, uses its own environment."))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var safety: some View { Form { safetySection } }

    var privacy: some View {
        Form {
            Section(header: FormHeader(L10n.text("What leaves your Mac"))) {
                Picker(L10n.text("Share"), selection: $state.captureMode) {
                    Text(L10n.text("Whole screen")).tag(CaptureMode.screen)
                    Text(L10n.text("Private mode: one app")).tag(CaptureMode.app)
                }
                if state.captureMode == .app {
                    Picker(L10n.text("App to share"), selection: $state.privateApp) {
                        Text(L10n.text("Pick an app")).tag("")
                        ForEach(Self.appChoices(state.privateApp), id: \.self) { Text($0).tag($0) }
                    }
                }
                Text(state.sendingText + ".").font(T.callout).foregroundStyle(P.ink2)
                Text(state.captureMode == .screen
                     ? L10n.text("Every window on the display you are using streams to the model while Freefall runs, plus your voice and the text of the app you are using.")
                     : L10n.text("Only that app's windows are sent; everything else is blacked out, and Freefall reads and acts in that app only."))
                    .font(T.callout).foregroundStyle(P.ink2)
                if state.companion.memoryEnabled {
                    Text(state.shownRecipients.isEmpty ? Disclosure.memoryLocal : Disclosure.memorySent)
                        .font(T.callout).foregroundStyle(P.ink2)
                }
                if appNotes.answer.enabled, !appNotes.answer.apps.isEmpty {
                    Text(Disclosure.appNotesLine(recipient: state.notesRecipient))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Section(header: FormHeader(L10n.text("What the model sees"))) {
                Toggle(L10n.text("Let the model see Freefall"), isOn: $state.letModelSeeFreefall)
                Text(L10n.text("Off: the buddy, pills and popover are hidden from screen capture.")).font(T.callout).foregroundStyle(P.ink2)
            }
            memorySection
            appNotesSection
            Section(header: FormHeader(L10n.text("Permissions"))) {
                let granted = state.currentPermissions()
                permissionRow(L10n.text("Screen Recording"), granted.screenRecordingWorks) {
                    PermissionsModel.open("Privacy_ScreenCapture")
                }
                permissionRow(L10n.text(ControlPermission.name()), granted.accessibility) {
                    PermissionsModel.open("Privacy_Accessibility")
                }
                if let note = ControlPermission.note() {
                    Text(note).font(T.callout).foregroundStyle(P.ink2)
                }
                if let stale = InputReadiness.staleGrantNote(granted) {
                    Text(stale).font(T.callout).foregroundStyle(P.ink2)
                }
                permissionRow(L10n.text("Microphone"), mic.status == .authorized,
                              button: mic.status == .notDetermined ? L10n.text("Allow") : L10n.text("Open")) {
                    Task { await mic.resolve { PermissionsModel.open("Privacy_Microphone") } }
                }
                .disabled(mic.requesting)
                .onAppear { mic.refresh() }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                    mic.refresh()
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

    func permissionRow(_ name: String, _ ok: Bool, button: String = L10n.text("Open"), action: @escaping () -> Void) -> some View {
        LabeledContent(name) {
            HStack {
                Image(systemName: ok ? "checkmark.circle.fill" : "circle").foregroundStyle(ok ? P.landed : P.ink3)
                Button(button, action: action)
            }
        }
    }

    var shortcuts: some View {
        Form {
            Section(header: FormHeader(L10n.text("Keys"))) {
                LabeledContent(L10n.text("Push to talk (hold)")) {
                    ShortcutRecorder(current: state.companion.talk, others: [state.companion.stop, state.companion.open],
                                     clearable: false) { s in
                        if let s { state.companion.talk = s }
                    }
                }
                LabeledContent(L10n.text("Open the command box")) {
                    ShortcutRecorder(current: state.companion.open, others: [state.companion.talk, state.companion.stop],
                                     clearable: true) { s in
                        state.companion.open = s
                    }
                }
                if let note = state.openShortcutNote { Text(note).font(T.callout).foregroundStyle(P.cutaway) }
                LabeledContent(L10n.text("Stop everything")) { Keycap(text: "Esc Esc") }
                LabeledContent(L10n.text("Also stop with")) {
                    ShortcutRecorder(current: state.companion.stop, others: [state.companion.talk, state.companion.open],
                                     clearable: true) { s in
                        state.companion.stop = s
                    }
                }
                LabeledContent(L10n.text("Confirm / cancel")) { HStack { Keycap(text: L10n.text("Return")); Keycap(text: "Esc") } }
                if let note = state.shortcutNote { Text(note).font(T.callout).foregroundStyle(P.cutaway) }
                Text(L10n.text("Esc twice always stops everything and cannot be changed. Shortcuts macOS already uses (Spotlight, screenshots, app switching and others) are refused."))
                    .font(T.callout).foregroundStyle(P.ink2)
                if state.companion.talk != .defaultTalk {
                    Button(L10n.text("Restore ⌃Space")) { state.companion.talk = .defaultTalk }.buttonStyle(LinkButton())
                }
            }
        }
    }

    @ViewState var microphoneList: [AudioInputDevice] = []

    var voice: some View {
        Form {
            Section(header: FormHeader(L10n.text("Voice"))) {
                Picker(L10n.text("Microphone"), selection: Binding(get: { state.companion.microphoneUID ?? "" },
                                                        set: { state.companion.microphoneUID = $0.isEmpty ? nil : $0 })) {
                    Text(L10n.text("System default")).tag("")
                    ForEach(microphoneList) { Text($0.name).tag($0.uid) }
                    if let uid = state.companion.microphoneUID, MicrophoneChoice.resolve(uid: uid, in: microphoneList) == nil {
                        Text(L10n.text("Not connected (system default)")).tag(uid)
                    }
                }
                LabeledContent(L10n.text("Format")) { Text(L10n.text("24 kHz mono, 40 ms chunks")).font(T.mono).foregroundStyle(P.ink2) }
                Text(L10n.text("The microphone opens while you hold the talk keys, and stays open while Live is on. A chosen microphone that is unplugged falls back to the system default."))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader(L10n.text("Speech to text"))) {
                Toggle(isOn: Binding(get: { state.voiceLocal }, set: { on in state.setVoiceLocal(on) })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.text("Voice stays on this Mac"))
                        Text(L10n.format("Your speech is turned into text by a Whisper server on this Mac (%1$@), never sent to a cloud service. The text of your request still goes to the model you picked. Live mode stays off while this is on, because it streams your voice to its model. Set up the server once: the README section Voice that stays on your Mac.", String(describing: BrainLaunch.Voice.localURL)))
                            .font(T.callout).foregroundStyle(P.ink2)
                        if let m = LocalSpeechModel.named(state.speechModel) {
                            // The model wins over this switch, so off here does not mean Live can start.
                            Text(L10n.format("%1$@ is picked below, in Speech recognition. Live mode stays off while it is, even with this switch off.", String(describing: m.name)))
                                .font(T.callout).foregroundStyle(P.ink2)
                        }
                    }
                }
                Picker(L10n.text("Language"), selection: Binding(get: { state.voiceLanguage }, set: { code in
                    state.voiceLanguage = code
                    state.brainSettingsChanged()
                })) {
                    ForEach(BrainLaunch.Voice.languages, id: \.code) { Text($0.name).tag($0.code) }
                }
                Text(L10n.text("The language you speak. It goes to speech to text and tells the model how to read your request. Applies to the brain Freefall starts."))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            SpeechRecognitionSection(state: state)
            Section(header: FormHeader(L10n.text("Spoken replies"))) {
                Toggle(isOn: $state.voiceOn) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.text("Speak replies"))
                        Text(L10n.text("Off by default. Answers are always written on screen; this reads them out loud too."))
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Picker(L10n.text("Voice engine"), selection: $state.voiceEngine) {
                    Text(L10n.text("On this Mac")).tag(SpeechSettings.Engine.system)
                    Text(L10n.text("OpenAI (cloud)")).tag(SpeechSettings.Engine.openai)
                }
                .disabled(!state.voiceOn)
                .onChange(of: state.voiceEngine) { _, _ in state.voiceName = "" }
                Picker(L10n.text("Voice"), selection: $state.voiceName) {
                    Text(L10n.text("Default")).tag("")
                    if state.voiceEngine == .system {
                        ForEach(SystemSpeech.voices, id: \.id) { v in Text(v.name).tag(v.id) }
                    } else {
                        ForEach(SpeechSettings.cloudVoices, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                }
                .disabled(!state.voiceOn)
                HStack {
                    Text(L10n.text("Rate")).accessibilityHidden(true)
                    Spacer()
                    Text(L10n.text("Slow")).font(T.caption).foregroundStyle(P.ink3)
                    Slider(value: $state.voiceRate, in: 0...1).frame(width: 150)
                        .accessibilityLabel(L10n.text("Speech rate"))
                    Text(L10n.text("Fast")).font(T.caption).foregroundStyle(P.ink3)
                }
                .disabled(!state.voiceOn)
                LabeledContent(L10n.text("Test")) {
                    Button(L10n.text("Play a test reply")) { state.playTestReply() }
                        .accessibilityHint(L10n.text("Speaks one sample line in the chosen voice. No microphone needed."))
                }
                .disabled(!state.voiceOn)
                Text(state.voiceEngine == .system
                     ? L10n.text("Spoken on this Mac: no key, nothing leaves your computer. The talk keys or Esc stop it at once.")
                     : (KeychainStore.has(account: "OPENAI_API_KEY")
                        ? L10n.text("Each reply's text goes to OpenAI with your OpenAI key and plays as it streams. The talk keys or Esc stop it at once.")
                        : L10n.text("Needs an OpenAI key (Settings > Models). Until then replies are spoken on this Mac.")))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
        .onAppear { microphoneList = state.microphones.inputDevices() }
    }

    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?

    var startupSection: some View {
        Section(header: FormHeader(L10n.text("Startup"))) {
            Toggle(L10n.text("Open Freefall at login"), isOn: Binding(get: { launchAtLogin }, set: { on in
                state.loginItem.set(on)
                launchAtLogin = state.loginItem.isOn
                launchNote = state.loginItem.note
            }))
            if let launchNote { Text(launchNote).font(T.callout).foregroundStyle(P.ink2) }
            Toggle(isOn: $state.updateDaily) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.text("Check for updates once a day"))
                    Text(L10n.text("Asks GitHub for a newer signed release and only tells you; nothing downloads without your OK. Off: Freefall checks only when you pick Check for Updates in the menu-bar icon's right-click menu."))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
        }
        .onAppear {
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
        }
    }

    @ViewState var memoryContents = MemoryStore.Contents()

    var memorySection: some View {
        Section(header: FormHeader(L10n.text("Memory"))) {
            Toggle(isOn: $state.companion.memoryEnabled) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.text("Remember my recent tasks and preferences"))
                    Text(L10n.text("Kept only on this Mac in ~/.freefall/memory.json (readable by you alone). A short summary goes to the model you picked with each request, so it plans with your context. Nothing else leaves the Mac."))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            if memoryContents.isEmpty {
                Text(L10n.text("Nothing remembered yet.")).font(T.callout).foregroundStyle(P.ink3)
            } else {
                ForEach(memoryContents.preferences) { e in
                    LabeledContent(L10n.text("Preference")) { Text(e.text).font(T.callout).lineLimit(2).textSelection(.enabled) }
                }
                ForEach(memoryContents.tasks) { e in
                    LabeledContent(L10n.text("Task")) { Text(e.text).font(T.callout).lineLimit(1).truncationMode(.middle).textSelection(.enabled) }
                }
            }
            Button(L10n.text("Clear memory")) {
                state.clearMemory()
                memoryContents = state.memory.load()
            }
            .disabled(memoryContents.isEmpty)
        }
        .onAppear { memoryContents = state.memory.load() }
    }

    /// Per-app notes (#143): the brain keeps them and sends an app's notes
    /// only while that app is the one Freefall works in or the one in front.
    var appNotesSection: some View {
        Section(header: FormHeader(L10n.text("Notes for one app"))) {
            Text(L10n.text("Instructions the model follows in one app only, such as how to sign emails in your mail app. An app's notes are sent only with requests while that app is the one Freefall works in or the one in front, never for other apps. They never turn confirmations off."))
                .font(T.callout).foregroundStyle(P.ink2)
            Text(Disclosure.appNotesLine(recipient: state.notesRecipient)).font(T.callout).foregroundStyle(P.ink2)
            if !appNotes.answer.enabled {
                Text(L10n.text("Notes are off in the brain's config (app_notes = false), so none are sent."))
                    .font(T.callout).foregroundStyle(P.ink3)
            }
            ForEach(appNotes.answer.appNames, id: \.self) { app in
                LabeledContent(app) {
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 2) {
                            // Keyed by position, never by the text: two equal notes
                            // would make SwiftUI log a fault that quotes them.
                            ForEach(Array((appNotes.answer.apps[app] ?? []).enumerated()), id: \.offset) { _, line in
                                Text(line).font(T.callout).lineLimit(2).textSelection(.enabled)
                            }
                        }
                        Button(L10n.text("Remove")) { removeNotesApp = app }
                            .disabled(appNotes.working)
                    }
                }
            }
            Picker(L10n.text("App"), selection: $noteApp) {
                Text(L10n.text("Choose a running app")).tag("")
                ForEach(appNotes.choices, id: \.self) { Text($0).tag($0) }
            }
            TextField(L10n.text("Note"), text: $noteText, prompt: Text(L10n.text("One line, up to 200 characters")))
            Button(L10n.text("Add note")) {
                appNotes.add(app: noteApp, note: noteText) { ok in if ok { noteText = "" } }
            }
            .disabled(appNotes.working || noteApp.isEmpty || noteText.trimmingCharacters(in: .whitespaces).isEmpty)
            if let why = appNotes.error { Text(why).font(T.callout).foregroundStyle(.red) }
        }
        .confirmationDialog(
            L10n.format("Remove all notes for %1$@?", String(describing: removeNotesApp ?? L10n.text("this app"))),
            isPresented: Binding(get: { removeNotesApp != nil }, set: { if !$0 { removeNotesApp = nil } }),
            titleVisibility: .visible
        ) {
            Button(L10n.text("Remove all notes"), role: .destructive) {
                if let app = removeNotesApp { appNotes.remove(app: app) }
                removeNotesApp = nil
            }
            Button(L10n.text("Cancel"), role: .cancel) { removeNotesApp = nil }
        } message: {
            Text(L10n.text("Every note for this app is deleted. This cannot be undone."))
        }
        .onAppear {
            appNotes.refreshChoices()
            appNotes.refresh()
        }
    }

    var about: some View {
        Form {
            Section {
                HStack(spacing: 12) {
                    DropMark(size: 36)
                    VStack(alignment: .leading) {
                        Text("Freefall").font(T.title)
                        Text(L10n.format("Version %1$@. Open source, model-agnostic.", String(describing: Freefall.version))).font(T.callout).foregroundStyle(P.ink2)
                    }
                }
            }
            Section(header: FormHeader(L10n.text("Something not working?"))) {
                HStack {
                    Button(L10n.text("Copy a report")) { reportNote = state.pasteboard.write(state.diagnosticReport()) ? L10n.text("Copied") : L10n.text("Could not copy") }
                    if let reportNote { Text(reportNote).font(T.caption).foregroundStyle(P.ink2) }
                }
                Text(DiagnosticReport.contents).font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }
}
