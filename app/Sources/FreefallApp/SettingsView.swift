import FreefallClient
import FreefallCore
import SwiftUI

/// Settings: 700 x 520, sidebar + grouped forms.
struct SettingsView: View {
    enum Pane: String, CaseIterable, Identifiable {
        case general = "General", voice = "Voice", models = "Models", safety = "Safety", shortcuts = "Shortcuts", privacy = "Privacy", about = "About"
        var id: String { rawValue }
        var title: String {
            switch self {
            case .general: return L10n.t("settings.pane.general")
            case .voice: return L10n.t("settings.pane.voice")
            case .models: return L10n.t("settings.pane.models")
            case .safety: return L10n.t("settings.pane.safety")
            case .shortcuts: return L10n.t("settings.pane.shortcuts")
            case .privacy: return L10n.t("settings.pane.privacy")
            case .about: return L10n.t("settings.pane.about")
            }
        }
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
                    Text(p.title).font(T.body)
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
                Text((pane ?? .general).title).font(T.title).foregroundStyle(P.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20).padding(.top, 14)
            }
        }
        .tint(P.canopy)
        .environment(\.appLanguage, state.resolvedLanguage)
        .environment(\.locale, Locale(identifier: state.resolvedLanguage.localeIdentifier ?? "en"))
        .frame(width: 700, height: 520)
    }

    var general: some View {
        Form {
            Section(header: FormHeader(L10n.t("settings.general.behaviour"))) {
                VStack(alignment: .leading, spacing: 2) {
                    Picker(L10n.t("language.label"), selection: $state.appLanguage) {
                        ForEach(AppLanguage.allCases) { lang in
                            Text(lang.displayName()).tag(lang)
                        }
                    }
                    Text(L10n.t("language.note")).font(T.callout).foregroundStyle(P.ink2)
                }
                LabeledContent(L10n.t("settings.general.input_mode")) {
                    ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent).frame(width: 320)
                }
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text(L10n.t("settings.general.speed")).accessibilityHidden(true)
                        Spacer()
                        Text(L10n.t("common.careful")).font(T.caption).foregroundStyle(P.ink3)
                        Slider(value: $state.speed, in: 0...1, step: 0.5).frame(width: 150)
                            .accessibilityLabel(L10n.t("settings.general.speed"))
                        Text(L10n.t("common.fast")).font(T.caption).foregroundStyle(P.ink3)
                    }
                    Text(L10n.t("settings.general.speed_note")).font(T.callout).foregroundStyle(P.ink2)
                }
                Toggle(L10n.t("settings.general.show_buddy"), isOn: $state.showBuddy)
                Toggle(L10n.t("settings.general.follow_cursor"), isOn: $state.followCursor)
            }
            Section(header: FormHeader(L10n.t("settings.general.drawing"))) {
                Toggle(isOn: $state.drawingOn) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.t("settings.general.drawing_on"))
                        Text(L10n.t("settings.general.drawing_on_note"))
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Toggle(isOn: $state.drawingsVisible) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.t("settings.general.drawings_visible"))
                        Text(L10n.t("settings.general.drawings_visible_note"))
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Picker(L10n.t("settings.general.pointer_speed"), selection: $state.cursorSpeed) {
                    Text(L10n.t("common.slow")).tag(Theme.Buddy.Speed.slow)
                    Text(L10n.t("common.normal")).tag(Theme.Buddy.Speed.normal)
                    Text(L10n.t("common.fast")).tag(Theme.Buddy.Speed.fast)
                }
                .pickerStyle(.segmented)
            }
            startupSection
            safetySection
            brainSection
            Section(header: FormHeader(L10n.t("settings.general.setup"))) {
                LabeledContent(L10n.t("settings.general.onboarding")) {
                    Button(L10n.t("settings.general.run_onboarding_again")) { state.runOnboarding() }
                        .accessibilityHint(L10n.t("settings.general.run_onboarding_hint"))
                }
            }
        }
    }

    var safetySection: some View {
        Section(header: FormHeader(L10n.t("settings.safety.header"))) {
            Toggle(isOn: $state.confirmRisky) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.t("settings.safety.confirm_risky"))
                    Text(L10n.t("settings.safety.confirm_risky_note")).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Stepper(value: $state.countdown, in: 1...10) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack { Text(L10n.t("settings.safety.countdown")); Spacer(); Text(L10n.f("settings.safety.countdown_value", state.countdown)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink2) }
                    Text(L10n.t("settings.safety.countdown_note")).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Toggle(isOn: $state.driveConsent) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.t("settings.safety.allow_drive"))
                    Text(L10n.t("settings.safety.allow_drive_note")).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent(L10n.t("settings.safety.stop")) { Text(L10n.t("settings.safety.stop_always")).foregroundStyle(P.ink2) }
            VStack(alignment: .leading, spacing: 4) {
                Picker(L10n.t("settings.safety.pointer_tolerance"), selection: $state.pointerTolerance) {
                    ForEach(PointerTolerance.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                Text(L10n.f("settings.safety.pointer_tolerance_suffix", state.pointerTolerance.note)).font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var brainSection: some View {
        Section(header: FormHeader(L10n.t("settings.brain.header"))) {
            LabeledContent(L10n.t("settings.brain.label")) {
                HStack(spacing: 8) {
                    statusDot
                    TextField("", text: $state.brainURL).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 230)
                    if case .unreachable = state.status { Button(L10n.t("common.retry")) { state.connect() } }
                }
            }
            if let note = state.brainNote {
                Text(note).font(T.callout).foregroundStyle(P.ink2).textSelection(.enabled)
            }
            Toggle(isOn: $state.autoStartBrain) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.t("settings.brain.auto_start"))
                    Text(L10n.t("settings.brain.auto_start_note"))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent(L10n.t("settings.brain.provider_model")) {
                HStack {
                    Picker("", selection: Binding(get: { state.provider }, set: { name in
                        state.provider = name
                        state.model = ModelChoice.preselectedModel(provider: name)
                        state.brainSettingsChanged()
                    })) {
                        ForEach(BrainLaunch.providers, id: \.name) { Text($0.name).tag($0.name) }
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
            case .connected: return (L10n.t("state.connected"), P.landed)
            case .connecting: return (L10n.t("state.connecting"), P.hold)
            case .unreachable: return (L10n.t("state.not_reachable"), P.cutaway)
            case .off: return (L10n.t("state.not_connected"), P.ink3)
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
            Section(header: FormHeader(L10n.t("settings.models.api_keys"))) {
                Picker(L10n.t("settings.models.key"), selection: $keyAccount) {
                    ForEach(BrainLaunch.keyAccounts, id: \.self) { Text($0).font(T.mono) }
                }
                .onChange(of: keyAccount) { _, _ in
                    keyDraft = KeychainDraft()
                }
                if KeychainStore.has(account: keyAccount) && !keyDraft.replacing {
                    LabeledContent(L10n.t("settings.models.saved_in_keychain")) {
                        Button(L10n.t("common.replace")) { keyDraft.beginReplacement() }
                    }
                } else {
                    HStack {
                        SecureField(L10n.t("settings.models.paste_key"), text: $keyDraft.value)
                        Button(L10n.t("common.save")) {
                            if keyDraft.save(using: { KeychainStore.save($0, account: keyAccount) }) {
                                state.keySaved(account: keyAccount)
                            }
                        }.disabled(!keyDraft.canSave)
                    }
                }
                if keyDraft.saveFailed { Text(L10n.t("settings.models.save_failed")).foregroundStyle(.red) }
                Text(L10n.t("settings.models.keychain_note"))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var safety: some View { Form { safetySection } }

    var privacy: some View {
        Form {
            Section(header: FormHeader(L10n.t("settings.privacy.what_leaves"))) {
                Picker(L10n.t("settings.privacy.share"), selection: $state.captureMode) {
                    Text(L10n.t("settings.privacy.whole_screen")).tag(CaptureMode.screen)
                    Text(L10n.t("settings.privacy.private_one_app")).tag(CaptureMode.app)
                }
                if state.captureMode == .app {
                    Picker(L10n.t("settings.privacy.app_to_share"), selection: $state.privateApp) {
                        Text(L10n.t("settings.privacy.pick_app")).tag("")
                        ForEach(Self.appChoices(state.privateApp), id: \.self) { Text($0).tag($0) }
                    }
                }
                Text(L10n.f("common.sentence", state.sendingText)).font(T.callout).foregroundStyle(P.ink2)
                Text(state.captureMode == .screen
                     ? L10n.t("settings.privacy.screen_desc")
                     : L10n.t("settings.privacy.app_desc"))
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
            Section(header: FormHeader(L10n.t("settings.privacy.what_model_sees"))) {
                Toggle(L10n.t("settings.privacy.let_model_see_freefall"), isOn: $state.letModelSeeFreefall)
                Text(L10n.t("settings.privacy.let_model_see_freefall_note")).font(T.callout).foregroundStyle(P.ink2)
            }
            memorySection
            appNotesSection
            Section(header: FormHeader(L10n.t("settings.privacy.permissions"))) {
                let granted = state.currentPermissions()
                permissionRow(L10n.t("settings.privacy.screen_recording"), granted.screenRecordingWorks) {
                    PermissionsModel.open("Privacy_ScreenCapture")
                }
                permissionRow(ControlPermission.name(), granted.accessibility) {
                    PermissionsModel.open("Privacy_Accessibility")
                }
                if let note = ControlPermission.note() {
                    Text(note).font(T.callout).foregroundStyle(P.ink2)
                }
                if let stale = InputReadiness.staleGrantNote(granted) {
                    Text(stale).font(T.callout).foregroundStyle(P.ink2)
                }
                permissionRow(L10n.t("settings.privacy.microphone"), mic.status == .authorized,
                              button: mic.status == .notDetermined ? L10n.t("common.allow") : L10n.t("common.open")) {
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

    func permissionRow(_ name: String, _ ok: Bool, button: String? = nil, action: @escaping () -> Void) -> some View {
        LabeledContent(name) {
            HStack {
                Image(systemName: ok ? "checkmark.circle.fill" : "circle").foregroundStyle(ok ? P.landed : P.ink3)
                Button(button ?? L10n.t("common.open"), action: action)
            }
        }
    }

    var shortcuts: some View {
        Form {
            Section(header: FormHeader(L10n.t("settings.shortcuts.keys"))) {
                LabeledContent(L10n.t("settings.shortcuts.push_to_talk")) {
                    ShortcutRecorder(current: state.companion.talk, others: [state.companion.stop, state.companion.open],
                                     clearable: false) { s in
                        if let s { state.companion.talk = s }
                    }
                }
                LabeledContent(L10n.t("settings.shortcuts.open_command_box")) {
                    ShortcutRecorder(current: state.companion.open, others: [state.companion.talk, state.companion.stop],
                                     clearable: true) { s in
                        state.companion.open = s
                    }
                }
                if let note = state.openShortcutNote { Text(note).font(T.callout).foregroundStyle(P.cutaway) }
                LabeledContent(L10n.t("settings.shortcuts.stop_everything")) { Keycap(text: "Esc Esc") }
                LabeledContent(L10n.t("settings.shortcuts.also_stop_with")) {
                    ShortcutRecorder(current: state.companion.stop, others: [state.companion.talk, state.companion.open],
                                     clearable: true) { s in
                        state.companion.stop = s
                    }
                }
                LabeledContent(L10n.t("settings.shortcuts.confirm_cancel")) { HStack { Keycap(text: "Return"); Keycap(text: "Esc") } }
                if let note = state.shortcutNote { Text(note).font(T.callout).foregroundStyle(P.cutaway) }
                Text(L10n.t("settings.shortcuts.note"))
                    .font(T.callout).foregroundStyle(P.ink2)
                if state.companion.talk != .defaultTalk {
                    Button(L10n.t("settings.shortcuts.restore_default")) { state.companion.talk = .defaultTalk }.buttonStyle(LinkButton())
                }
            }
        }
    }

    @ViewState var microphoneList: [AudioInputDevice] = []

    var voice: some View {
        Form {
            Section(header: FormHeader(L10n.t("settings.voice.header"))) {
                Picker(L10n.t("settings.voice.microphone"), selection: Binding(get: { state.companion.microphoneUID ?? "" },
                                                        set: { state.companion.microphoneUID = $0.isEmpty ? nil : $0 })) {
                    Text(L10n.t("settings.voice.system_default")).tag("")
                    ForEach(microphoneList) { Text($0.name).tag($0.uid) }
                    if let uid = state.companion.microphoneUID, MicrophoneChoice.resolve(uid: uid, in: microphoneList) == nil {
                        Text(L10n.t("settings.voice.not_connected_default")).tag(uid)
                    }
                }
                LabeledContent(L10n.t("settings.voice.format")) { Text(L10n.t("settings.voice.format_value")).font(T.mono).foregroundStyle(P.ink2) }
                Text(L10n.t("settings.voice.mic_note"))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader(L10n.t("settings.voice.stt_header"))) {
                Toggle(isOn: Binding(get: { state.voiceLocal }, set: { on in state.setVoiceLocal(on) })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.t("settings.voice.local_toggle"))
                        Text(L10n.f("settings.voice.local_note", BrainLaunch.Voice.localURL))
                            .font(T.callout).foregroundStyle(P.ink2)
                        if let m = LocalSpeechModel.named(state.speechModel) {
                            // The model wins over this switch, so off here does not mean Live can start.
                            Text(L10n.f("settings.voice.local_override", m.name))
                                .font(T.callout).foregroundStyle(P.ink2)
                        }
                    }
                }
                Picker(L10n.t("settings.voice.language"), selection: Binding(get: { state.voiceLanguage }, set: { code in
                    state.voiceLanguage = code
                    state.brainSettingsChanged()
                })) {
                    ForEach(BrainLaunch.Voice.languages, id: \.code) { Text($0.name).tag($0.code) }
                }
                Text(L10n.t("settings.voice.language_note"))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            SpeechRecognitionSection(state: state)
            Section(header: FormHeader(L10n.t("settings.voice.spoken_header"))) {
                Toggle(isOn: $state.voiceOn) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(L10n.t("settings.voice.speak_replies"))
                        Text(L10n.t("settings.voice.speak_replies_note"))
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Picker(L10n.t("settings.voice.engine"), selection: $state.voiceEngine) {
                    Text(L10n.t("settings.voice.engine_mac")).tag(SpeechSettings.Engine.system)
                    Text(L10n.t("settings.voice.engine_openai_cloud")).tag(SpeechSettings.Engine.openai)
                }
                .disabled(!state.voiceOn)
                .onChange(of: state.voiceEngine) { _, _ in state.voiceName = "" }
                Picker(L10n.t("settings.voice.voice"), selection: $state.voiceName) {
                    Text(L10n.t("common.default")).tag("")
                    if state.voiceEngine == .system {
                        ForEach(SystemSpeech.voices, id: \.id) { v in Text(v.name).tag(v.id) }
                    } else {
                        ForEach(SpeechSettings.cloudVoices, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                }
                .disabled(!state.voiceOn)
                HStack {
                    Text(L10n.t("settings.voice.rate")).accessibilityHidden(true)
                    Spacer()
                    Text(L10n.t("common.slow")).font(T.caption).foregroundStyle(P.ink3)
                    Slider(value: $state.voiceRate, in: 0...1).frame(width: 150)
                        .accessibilityLabel(L10n.t("settings.voice.rate_a11y"))
                    Text(L10n.t("common.fast")).font(T.caption).foregroundStyle(P.ink3)
                }
                .disabled(!state.voiceOn)
                LabeledContent(L10n.t("settings.voice.test")) {
                    Button(L10n.t("settings.voice.play_test")) { state.playTestReply() }
                        .accessibilityHint(L10n.t("settings.voice.play_test_hint"))
                }
                .disabled(!state.voiceOn)
                Text(state.voiceEngine == .system
                     ? L10n.t("settings.voice.note_system")
                     : (KeychainStore.has(account: "OPENAI_API_KEY")
                        ? L10n.t("settings.voice.note_openai_ready")
                        : L10n.t("settings.voice.note_openai_missing")))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
        .onAppear { microphoneList = state.microphones.inputDevices() }
    }

    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?

    var startupSection: some View {
        Section(header: FormHeader(L10n.t("settings.startup.header"))) {
            Toggle(L10n.t("settings.startup.open_at_login"), isOn: Binding(get: { launchAtLogin }, set: { on in
                state.loginItem.set(on)
                launchAtLogin = state.loginItem.isOn
                launchNote = state.loginItem.note
            }))
            if let launchNote { Text(launchNote).font(T.callout).foregroundStyle(P.ink2) }
            Toggle(isOn: $state.updateDaily) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.t("settings.startup.update_daily"))
                    Text(L10n.t("settings.startup.update_daily_note"))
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
        Section(header: FormHeader(L10n.t("settings.privacy.memory"))) {
            Toggle(isOn: $state.companion.memoryEnabled) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.t("settings.privacy.memory_toggle"))
                    Text(L10n.t("settings.privacy.memory_note"))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            if memoryContents.isEmpty {
                Text(L10n.t("settings.privacy.memory_empty")).font(T.callout).foregroundStyle(P.ink3)
            } else {
                ForEach(memoryContents.preferences) { e in
                    LabeledContent(L10n.t("settings.privacy.memory_preference")) { Text(e.text).font(T.callout).lineLimit(2).textSelection(.enabled) }
                }
                ForEach(memoryContents.tasks) { e in
                    LabeledContent(L10n.t("settings.privacy.memory_task")) { Text(e.text).font(T.callout).lineLimit(1).truncationMode(.middle).textSelection(.enabled) }
                }
            }
            Button(L10n.t("settings.privacy.clear_memory")) {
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
        Section(header: FormHeader(L10n.t("settings.privacy.app_notes"))) {
            Text(L10n.t("settings.privacy.app_notes_desc"))
                .font(T.callout).foregroundStyle(P.ink2)
            Text(Disclosure.appNotesLine(recipient: state.notesRecipient)).font(T.callout).foregroundStyle(P.ink2)
            if !appNotes.answer.enabled {
                Text(L10n.t("settings.privacy.app_notes_off"))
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
                        Button(L10n.t("common.remove")) { removeNotesApp = app }
                            .disabled(appNotes.working)
                    }
                }
            }
            Picker(L10n.t("settings.privacy.app"), selection: $noteApp) {
                Text(L10n.t("settings.privacy.choose_running_app")).tag("")
                ForEach(appNotes.choices, id: \.self) { Text($0).tag($0) }
            }
            TextField(L10n.t("settings.privacy.note"), text: $noteText, prompt: Text(L10n.t("settings.privacy.note_placeholder")))
            Button(L10n.t("settings.privacy.add_note")) {
                appNotes.add(app: noteApp, note: noteText) { ok in if ok { noteText = "" } }
            }
            .disabled(appNotes.working || noteApp.isEmpty || noteText.trimmingCharacters(in: .whitespaces).isEmpty)
            if let why = appNotes.error { Text(why).font(T.callout).foregroundStyle(.red) }
        }
        .confirmationDialog(
            L10n.f("settings.privacy.remove_notes_title", removeNotesApp ?? L10n.t("settings.privacy.remove_notes_this_app")),
            isPresented: Binding(get: { removeNotesApp != nil }, set: { if !$0 { removeNotesApp = nil } }),
            titleVisibility: .visible
        ) {
            Button(L10n.t("settings.privacy.remove_notes_button"), role: .destructive) {
                if let app = removeNotesApp { appNotes.remove(app: app) }
                removeNotesApp = nil
            }
            Button(L10n.t("common.cancel"), role: .cancel) { removeNotesApp = nil }
        } message: {
            Text(L10n.t("settings.privacy.remove_notes_message"))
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
                        Text(L10n.f("settings.about.version", Freefall.version)).font(T.callout).foregroundStyle(P.ink2)
                    }
                }
            }
            Section(header: FormHeader(L10n.t("settings.about.troubleshoot"))) {
                HStack {
                    Button(L10n.t("popover.answer.copy_report")) {
                        reportNote = state.pasteboard.write(state.diagnosticReport()) ? L10n.t("common.copied") : L10n.t("common.could_not_copy")
                    }
                    if let reportNote { Text(reportNote).font(T.caption).foregroundStyle(P.ink2) }
                }
                Text(DiagnosticReport.contents).font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }
}
