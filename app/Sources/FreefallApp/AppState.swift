import AppKit
import AVFoundation
import Combine
import FreefallClient
import FreefallCore

/// One executed line and its six clocks (ms), for the popover and History.
struct Step: Identifiable, Codable, Equatable {
    enum Status: String, Codable { case done, active, waiting, todo, failed }
    var id: String  // cmd_id
    var line: String
    var text: String  // plain words: "Typed \"Jev\""
    var status: Status
    var ok = true
    var via = ""
    var see: Double?, send: Double?, think: Double?, act: Double?, app: Double?, check: Double?
    var waitedMs: Double?  // confirmation wait inside Act
    var totalMs: Double { [see, send, think, act, app, check].compactMap { $0 }.reduce(0, +) }
}

struct TaskRecord: Identifiable, Codable, Equatable {
    /// A UUID the app assigns when it first sees the task. Older history.json
    /// records kept the brain's task id here; they still load.
    var id: String
    /// "<brain session>/<task id>": the brain numbers tasks from 1 in every
    /// session, so the raw task id is not unique. Nil in older records.
    var run: String?
    var title: String
    var state: String  // active | queued | done | stopped
    var started: Date
    var ended: Date?
    var mode: String
    var notes: [String] = []
    var steps: [Step] = []
    var duration: Double { (ended ?? Date()).timeIntervalSince(started) }
    var landed: Bool { state == "done" }
}

/// History bookkeeping: brain events land on the record of their own run.
enum TaskBook {
    static func run(session: String?, task: String) -> String { "\(session ?? "")/\(task)" }

    /// Applies a task update; a task first seen gets a new record (fresh
    /// UUID, start time and mode) even when an older run had the same task id.
    static func update(_ t: TaskUpdated, session: String?, mode: String, in tasks: inout [TaskRecord], now: Date = Date()) {
        let key = run(session: session, task: t.task_id)
        if let i = tasks.firstIndex(where: { $0.run == key }) {
            tasks[i].state = t.state
            tasks[i].title = t.title
            if let n = t.notes { tasks[i].notes = n }
            if t.state == "done" || t.state == "stopped" { tasks[i].ended = tasks[i].ended ?? now }
        } else {
            let ended: Date? = t.state == "done" || t.state == "stopped" ? now : nil
            tasks.insert(TaskRecord(id: UUID().uuidString, run: key, title: t.title, state: t.state, started: now, ended: ended,
                                    mode: mode, notes: t.notes ?? []), at: 0)
        }
    }

    /// The active task of this session (never a stale record from history).
    static func activeIndex(session: String?, in tasks: [TaskRecord]) -> Int? {
        let prefix = run(session: session, task: "")
        return tasks.firstIndex { $0.state == "active" && ($0.run?.hasPrefix(prefix) ?? false) }
    }

    /// Records a finished command as a step of the active task, matching
    /// command ids within that record only.
    static func record(_ step: Step, session: String?, in tasks: inout [TaskRecord]) {
        guard let i = activeIndex(session: session, in: tasks) else { return }
        if let j = tasks[i].steps.firstIndex(where: { $0.id == step.id }) { tasks[i].steps[j] = step } else { tasks[i].steps.append(step) }
    }

    /// The step a clock report belongs to: command ids restart with each
    /// brain session, so only this session's records are searched.
    static func stepIndex(cmd: String, session: String?, in tasks: [TaskRecord]) -> (Int, Int)? {
        let prefix = run(session: session, task: "")
        for i in tasks.indices where tasks[i].run?.hasPrefix(prefix) ?? false {
            if let j = tasks[i].steps.firstIndex(where: { $0.id == cmd }) { return (i, j) }
        }
        return nil
    }
}

enum ConnectionStatus: Equatable { case off, connecting, connected, unreachable(String) }

/// The single readiness model every view reads from.
struct ReadinessInputs: Equatable {
    var onboarded: Bool = false
    var disclosureAccepted: Bool = false
    var provider: String = "OpenAI"
    var missingKey: String? = nil
    var status: ConnectionStatus = .off
    var isReconnecting: Bool = false
    var reconnectAttempts: Int = 0
    var brainNote: String? = nil
    var lastError: String? = nil
    var lastDiagnostic: String? = nil
    var label: BuddyState = .idle
}

/// The brain uses Listening between tasks even when the client microphone is closed.
struct MenuBarActivity {
    let label: BuddyState
    let microphoneOpen: Bool

    var displayLabel: BuddyState {
        guard label == .idle || label == .listening else { return label }
        return microphoneOpen ? .listening : .idle
    }

    var isActive: Bool {
        microphoneOpen || label == .thinking || label == .working || label == .waiting
    }
}

/// App-wide state. Settings persist in UserDefaults, history in Application
/// Support, API keys in the Keychain (never in files).
/// Which input channels the user wants active in the UI and global hotkey.
enum InputPreference: String, CaseIterable {
    case text = "Text"
    case voice = "Voice"
    case both = "Both"

    var allowsText: Bool { self != .voice }
    var allowsVoice: Bool { self != .text }
}

final class AppState: ObservableObject {
    static let shared = AppState()

    @Published var mode: InputMode {
        didSet {
            defaults.set(mode.rawValue, forKey: "mode")
            guard mode != oldValue else { return }
            if let active = session {
                cancelReconnect()
                active.close()
                session = nil
            }
            if onboarded && disclosureAccepted {
                connect()
            } else if status != .off {
                status = .off
            }
        }
    }
    @Published var brainURL: String { didSet { defaults.set(brainURL, forKey: "brainURL") } }
    @Published var provider: String { didSet { defaults.set(provider, forKey: "provider") } }
    @Published var model: String { didSet { defaults.set(model, forKey: "model") } }
    @Published var driveConsent: Bool { didSet { defaults.set(driveConsent, forKey: "driveConsent"); if !driveConsent && mode == .drive { mode = .background } } }
    /// Ask before sending, deleting, paying or entering credentials (default
    /// on). Off: Freefall never asks. Sent to the brain in session.create.
    @Published var confirmRisky: Bool { didSet { defaults.set(confirmRisky, forKey: "confirmRisky"); captureChanged(oldValue != confirmRisky) } }
    @Published var countdown: Int { didSet { defaults.set(countdown, forKey: "countdown") } }
    @Published var showBuddy: Bool { didSet { defaults.set(showBuddy, forKey: "showBuddy"); overlay.model.visible = showBuddy } }
    @Published var keepBuddyWhenIdle: Bool {
        didSet {
            defaults.set(keepBuddyWhenIdle, forKey: "keepBuddyWhenIdle")
            overlay.model.hideWhenIdle = !keepBuddyWhenIdle
        }
    }
    @Published var showDockBar: Bool { didSet { defaults.set(showDockBar, forKey: "showDockBar") } }
    @Published var hideFromDock: Bool { didSet { defaults.set(hideFromDock, forKey: "hideFromDock") } }
    @Published var microphoneUID: String { didSet { defaults.set(microphoneUID, forKey: "microphoneUID") } }
    @Published var availableMicrophones: [AudioInputDevice] = []
    @Published var followCursor: Bool { didSet { defaults.set(followCursor, forKey: "followCursor"); overlay.model.followPointer = followCursor } }
    @Published var speed: Double {
        didSet {
            defaults.set(speed, forKey: "speed")
            overlay.model.flySpeed = speed
            session?.setSpeed(speed)
        }
    }
    @Published var letModelSeeFreefall: Bool { didSet { defaults.set(letModelSeeFreefall, forKey: "seeFreefall") } }
    @Published var onboarded: Bool { didSet { defaults.set(onboarded, forKey: "onboarded") } }
    @Published var onboardingVisible = false
    /// `screen` (default): the whole display goes to the model. `app`: Private
    /// mode, only `privateApp`'s windows.
    @Published var captureMode: CaptureMode { didSet { defaults.set(captureMode.rawValue, forKey: "captureMode"); captureChanged(oldValue != captureMode) } }
    @Published var privateApp: String { didSet { defaults.set(privateApp, forKey: "privateApp"); captureChanged(oldValue != privateApp && captureMode == .app) } }
    /// The companies the user accepted in the disclosure (what Freefall
    /// sends, and to whom). Stored as a set, so turning Live on or switching
    /// the model to a company not in it asks again before any frame or audio
    /// goes there.
    @Published var consent: Disclosure.Consent {
        didSet { defaults.set(consent.stored, forKey: "disclosureRecipients") }
    }
    /// Live was asked for, but its company is not accepted yet: the
    /// disclosure names it, and accepting turns Live on.
    @Published var wantsLive = false
    /// Who receives data right now (with the Live model while Live is on or asked for).
    var shownRecipients: [String] { recipients(includeLive: live || wantsLive) }
    /// Accepted, and the acceptance covers everyone who would receive data now.
    /// No frame is sent before this (connect() waits for it).
    var disclosureAccepted: Bool { consent.covers(shownRecipients) }
    /// Set when something wanted to connect before the disclosure was accepted.
    @Published var needsDisclosure = false
    /// Shows the disclosure window (set by the app delegate).
    var showDisclosure: () -> Void = {}

    @Published var autoStartBrain: Bool { didSet { defaults.set(autoStartBrain, forKey: "autoStartBrain") } }
    @Published var inputPreference: InputPreference {
        didSet {
            defaults.set(inputPreference.rawValue, forKey: "inputPreference")
            if !inputPreference.allowsVoice && listening { stopListening() }
        }
    }
    // Optional per-role model overrides (Settings > Models > Action models).
    @Published var grounderProvider: String { didSet { defaults.set(grounderProvider, forKey: "grounderProvider") } }
    @Published var grounderModel: String { didSet { defaults.set(grounderModel, forKey: "grounderModel") } }
    @Published var deciderProvider: String { didSet { defaults.set(deciderProvider, forKey: "deciderProvider") } }
    @Published var deciderModel: String { didSet { defaults.set(deciderModel, forKey: "deciderModel") } }
    /// How much pointer motion counts as "you took control" in Drive and Dry-run.
    @Published var pointerTolerance: PointerTolerance {
        didSet {
            defaults.set(pointerTolerance.rawValue, forKey: "pointerTolerance")
            if pointerTolerance != oldValue, session != nil { connect() }  // the input tap reads it at session start
        }
    }

    /// The active microphone UID, or `""` (System default) when unset or unplugged.
    var effectiveMicrophoneUID: String {
        guard !microphoneUID.isEmpty,
              availableMicrophones.contains(where: { $0.uid == microphoneUID }) else {
            return ""
        }
        return microphoneUID
    }

    /// The name of the currently selected microphone, or "System default" if
    /// unset or unplugged.
    var selectedMicrophoneName: String {
        guard !microphoneUID.isEmpty,
              let device = availableMicrophones.first(where: { $0.uid == microphoneUID }) else {
            return "System default"
        }
        return device.name
    }

    func refreshMicrophones() {
        availableMicrophones = AudioInputDevices.list()
    }

    // Spoken replies (Settings > Voice). Applied to the next session.
    @Published var voiceOn: Bool { didSet { defaults.set(voiceOn, forKey: "voiceOn"); speechChanged() } }
    @Published var voiceEngine: SpeechSettings.Engine { didSet { defaults.set(voiceEngine.rawValue, forKey: "voiceEngine"); speechChanged() } }
    @Published var voiceName: String { didSet { defaults.set(voiceName, forKey: "voiceName"); speechChanged() } }
    @Published var voiceRate: Double { didSet { defaults.set(voiceRate, forKey: "voiceRate"); speechChanged() } }

    var speechSettings: SpeechSettings {
        SpeechSettings(enabled: voiceOn, engine: voiceEngine, voice: voiceName.isEmpty ? nil : voiceName, rate: voiceRate)
    }

    /// The running session keeps its engine; swap it for the new settings.
    func speechChanged() {
        session?.setSpeech(speechSettings, key: { KeychainStore.read(account: "OPENAI_API_KEY") })
    }

    @Published var status: ConnectionStatus = .off
    @Published var label: BuddyState = .idle
    @Published var tasks: [TaskRecord] = []
    @Published var draft = ""
    @Published var listening = false
    @Published var live = false
    @Published var liveDetail: String?
    @Published var liveProvider: String { didSet { defaults.set(liveProvider, forKey: "liveProvider") } }
    /// One line about the brain: who runs it, or what went wrong, in plain words.
    @Published var brainNote: String?
    /// The latest plain-English error shown in an inline notice, and the raw
    /// technical text behind it (for the Details disclosure).
    @Published var lastError: String?
    @Published var lastDiagnostic: String?
    /// A problem launching an interactive CLI sign-in (missing CLI, Terminal
    /// could not open), shown in the subscription accounts list.
    @Published var cliLoginError: String?
    /// True while a reconnect is waiting or being attempted.
    @Published var isReconnecting = false
    @Published var reconnectAttempt = 0
    /// "Use my ChatGPT plan": is the user's Codex CLI there and signed in (category only).
    @Published var chatgptSignIn: ChatGPTPlan.SignIn = .unchecked
    /// Detected local CLI coding harnesses / subscription accounts.
    @Published var agentAccounts: [AgentCLI: AgentAccount] = [:]
    /// Harness IDs currently running an interactive CLI sign-in in Terminal.
    @Published var signingIn: Set<String> = []
    /// The first-run dry run: idle = not run, else what happened.
    @Published var dryRun: DryRunState = .idle

    enum DryRunState: Equatable { case idle, running, done(planned: Int, said: String), failed(String) }

    enum Readiness: Equatable {
        case needsSetup(sharingOnly: Bool)
        case needsPermission(kind: String, detail: String)
        case needsKey(provider: String)
        case starting
        case ready
        case reconnecting(attempt: Int)
        case stopped(title: String, detail: String, diagnostic: String?, action: ConnectionCopy.ActionHint)
        case paused
    }

    let defaults: UserDefaults
    let overlay = OverlayController()
    let brain = BrainProcess()
    var pendingText: [String] = []
    var forcedMode: InputMode?
    private final class AudioSink {
        private let lock = NSLock()
        private var session: ClientSession?
        private var seq: UInt32 = 0
        private var active = false

        func configure(session: ClientSession?, active: Bool) {
            lock.withLock {
                self.session = session
                self.active = active
            }
        }

        func setSession(_ session: ClientSession?) {
            lock.withLock { self.session = session }
        }

        func setActive(_ active: Bool) {
            lock.withLock { self.active = active }
        }

        func send(_ chunk: Data) {
            let (s, nextSeq): (ClientSession?, UInt32) = lock.withLock {
                guard active, let session else { return (nil, 0) }
                seq &+= 1
                return (session, seq)
            }
            s?.sendAudio(chunk, seq: nextSeq)
        }
    }

    var session: ClientSession? {
        didSet { audioSink.setSession(session) }
    }
    let mic = MicStreamer()
    let localSpeech = LocalSpeechRecognizer()
    private var usingLocalSpeech = false
    private let audioSink = AudioSink()
    var confirmStarted: [String: Date] = [:]
    /// The brain session task and command ids belong to (set on connect).
    var brainSession: String?
    private var reconnectWork: DispatchWorkItem?
    private var wakeObserver: NSObjectProtocol?

    /// Migrate any legacy "Demo" provider saved in UserDefaults to "OpenRouter".
    static func resolvedProviderAndModel(in d: UserDefaults) -> (provider: String, model: String) {
        let savedProvider = d.string(forKey: "provider")
        if savedProvider?.lowercased() == "demo" {
            let migratedProvider = "OpenRouter"
            let migratedModel = BrainLaunch.provider(named: migratedProvider).defaultModel
            d.set(migratedProvider, forKey: "provider")
            d.set(migratedModel, forKey: "model")
            return (migratedProvider, migratedModel)
        }
        return (savedProvider ?? "OpenAI", d.string(forKey: "model") ?? "gpt-6-luna")
    }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        let d = defaults
        let resolved = Self.resolvedProviderAndModel(in: d)
        mode = InputMode(rawValue: d.string(forKey: "mode") ?? "") ?? .background
        brainURL = d.string(forKey: "brainURL") ?? Freefall.defaultBrainURL
        provider = resolved.provider
        model = resolved.model
        driveConsent = d.bool(forKey: "driveConsent")
        confirmRisky = d.object(forKey: "confirmRisky") as? Bool ?? true
        countdown = d.object(forKey: "countdown") as? Int ?? 3
        showBuddy = d.object(forKey: "showBuddy") as? Bool ?? true
        keepBuddyWhenIdle = d.bool(forKey: "keepBuddyWhenIdle")
        showDockBar = d.object(forKey: "showDockBar") as? Bool ?? true
        hideFromDock = d.object(forKey: "hideFromDock") as? Bool ?? true
        microphoneUID = d.string(forKey: "microphoneUID") ?? ""
        followCursor = d.bool(forKey: "followCursor")
        speed = d.object(forKey: "speed") as? Double ?? 1.0
        letModelSeeFreefall = d.bool(forKey: "seeFreefall")
        onboarded = d.bool(forKey: "onboarded")
        captureMode = CaptureMode(rawValue: d.string(forKey: "captureMode") ?? "") ?? .defaultMode
        privateApp = d.string(forKey: "privateApp") ?? ""
        consent = Disclosure.Consent()
        liveProvider = LiveProviders.forApp(d.string(forKey: "liveProvider"))
        autoStartBrain = d.object(forKey: "autoStartBrain") as? Bool ?? true
        inputPreference = InputPreference(rawValue: d.string(forKey: "inputPreference") ?? "") ?? .both
        grounderProvider = d.string(forKey: "grounderProvider") ?? "Auto"
        grounderModel = d.string(forKey: "grounderModel") ?? ""
        deciderProvider = d.string(forKey: "deciderProvider") ?? "Auto"
        deciderModel = d.string(forKey: "deciderModel") ?? ""
        voiceOn = d.object(forKey: "voiceOn") as? Bool ?? true
        voiceEngine = SpeechSettings.Engine(rawValue: d.string(forKey: "voiceEngine") ?? "") ?? .system  // cloud is opt-in
        voiceName = d.string(forKey: "voiceName") ?? ""
        voiceRate = d.object(forKey: "voiceRate") as? Double ?? 0.5
        pointerTolerance = PointerTolerance(rawValue: d.string(forKey: "pointerTolerance") ?? "") ?? .standard
        tasks = HistoryStore.load()
        // Before the set existed a plain flag was stored. An old `true`
        // counts as accepted for the current recipients (Live off): turning
        // Live on, or a new company, asks again.
        consent = Disclosure.Consent.load(stored: d.stringArray(forKey: "disclosureRecipients"),
                                          legacyAccepted: d.bool(forKey: "disclosureAccepted"),
                                          legacyRecipients: { self.recipients(includeLive: false) })
        if d.object(forKey: "disclosureAccepted") != nil {
            d.set(consent.stored, forKey: "disclosureRecipients")
            d.removeObject(forKey: "disclosureAccepted")
        }
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) {
                self?.reconnectIfIdleDisconnected()
            }
        }
    }

    deinit {
        cancelReconnect()
        if let wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver)
        }
    }

    var providerSpec: String { BrainLaunch.spec(provider: provider, model: model) }

    // MARK: - What leaves the Mac

    /// Who receives data: the model's company, the Live model's (only while
    /// Live is on), and OpenAI when its key is saved (speech-to-text and the
    /// safety check).
    func recipients(includeLive: Bool) -> [String] {
        let grounder: String? = grounderProvider == "Auto" ? nil : grounderSpec
        let decider: String? = {
            guard deciderProvider != "Auto", deciderProvider != "Local (offline)" else { return nil }
            return BrainLaunch.spec(provider: deciderProvider, model: deciderModel)
        }()
        return Disclosure.recipients(provider: provider, model: model, liveProvider: includeLive ? LiveProviders.forApp(liveProvider) : nil,
                                      openAIKey: KeychainStore.has(account: "OPENAI_API_KEY"), localBaseURL: localBaseURL,
                                      grounderProvider: grounder, deciderProvider: decider)
    }

    /// Where the Local (Ollama) model runs, as the brain will read it.
    var localBaseURL: String? {
        let config = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/freefall/config.toml")
        return Disclosure.ollamaBaseURL(env: ProcessInfo.processInfo.environment,
                                        configText: try? String(contentsOf: config, encoding: .utf8))
    }

    var disclosureText: String { Disclosure.firstRun(recipients: shownRecipients) }

    /// The app Private mode shares, nil when none is picked.
    var sharedApp: String? { privateApp.isEmpty ? nil : privateApp }

    var menuBarActivity: MenuBarActivity {
        MenuBarActivity(label: status == .connected ? label : .idle, microphoneOpen: listening || live)
    }

    /// The streaming indicator line, while connected.
    var sendingText: String {
        Disclosure.indicator(capture: captureMode, targetApp: sharedApp, recipients: recipients(includeLive: live),
                             active: menuBarActivity.isActive)
    }

    /// Apps Private mode can share: running apps with a Dock icon, not Freefall.
    static func shareableApps() -> [String] {
        let own = ProcessInfo.processInfo.processIdentifier
        let names = NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy == .regular && $0.processIdentifier != own }
            .compactMap(\.localizedName)
        return Array(Set(names)).sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending }
    }

    /// A capture change takes effect on a fresh session.
    func captureChanged(_ changed: Bool) {
        guard changed, session != nil else { return }
        connect()
    }

    func acceptDisclosure() {
        let wanted = needsDisclosure  // something tried to connect before
        let liveWanted = wantsLive
        consent.accept(shownRecipients)
        needsDisclosure = false
        wantsLive = false
        if liveWanted {
            setLive(true)  // connects too when needed
        } else if wanted || !pendingText.isEmpty || dryRun == .running {
            connect()
        }
    }

    /// Shown under the disclosure when it comes back: the companies added
    /// since the user last agreed (nil on the first run).
    var disclosureNewLine: String? {
        consent.accepted == nil ? nil : Disclosure.newRecipientsLine(consent.unaccepted(shownRecipients))
    }

    /// What the session gets: Drive requires consent.
    var effectiveMode: InputMode {
        BrainLaunch.effectiveMode(requested: forcedMode ?? mode, provider: provider, driveConsent: driveConsent)
    }

    var grounderSpec: String? {
        guard grounderProvider != "Auto" else { return nil }
        return BrainLaunch.spec(provider: grounderProvider, model: grounderModel)
    }

    /// The decider spec the brain understands. OpenAI has its own decider;
    /// every other model provider goes through the structured wrapper so
    /// `get_decider()` never sees an unknown kind.
    static func deciderSpec(provider: String, model: String) -> String? {
        if provider == "Auto" { return nil }
        if provider == "Local (offline)" { return "local" }
        let spec = BrainLaunch.spec(provider: provider, model: model)
        if spec == "openai:gpt-6-luna" { return spec }
        return "structured:\(spec)"
    }

    var deciderSpec: String? {
        Self.deciderSpec(provider: deciderProvider, model: deciderModel)
    }

    /// Keychain accounts handed to the brain we start, as environment variables
    /// of that process only: the selected provider's, the Live model's, and
    /// OpenAI's (speech-to-text, safety checker). Read only for our own brain.
    var keyAccountsForBrain: [String] {
        var accounts = BrainLaunch.brainKeyAccounts(provider: provider, liveProvider: LiveProviders.forApp(liveProvider))
        for roleProvider in [grounderProvider, deciderProvider] where roleProvider != "Auto" && roleProvider != "Local (offline)" {
            if let acc = BrainLaunch.provider(named: roleProvider).keyAccount, !accounts.contains(acc) {
                accounts.append(acc)
            }
        }
        return accounts
    }

    /// What to say when the app uses a brain it did not start.
    var externalBrainNote: String {
        let account = BrainLaunch.provider(named: provider).keyAccount
        return BrainLaunch.externalBrainNote(brainURL: brainURL, provider: provider,
                                             keySaved: account.map { KeychainStore.has(account: $0) } ?? false)
    }

    /// Provider names for dropdown pickers, omitting uninstalled direct-routing
    /// coding harnesses unless already selected.
    var availableProviders: [String] {
        Self.availableProviders(selected: provider, agentAccounts: agentAccounts)
    }

    static func availableProviders(selected: String, agentAccounts: [AgentCLI: AgentAccount]) -> [String] {
        let selectedLower = selected.lowercased()
        return BrainLaunch.providers.map(\.name).filter { name in
            if name.lowercased() == selectedLower { return true }
            guard let harness = CodingHarness.byProviderName(name),
                  let cli = AgentCLI(rawValue: harness.id) else {
                return true
            }
            return agentAccounts[cli] != .missing
        }
    }

    /// Plain-words check before a real run: does the picked provider have a key (or installed CLI)?
    var missingKey: String? {
        Self.missingKeyMessage(provider: provider, agentAccounts: agentAccounts, hasKey: { KeychainStore.has(account: $0) })
    }

    static func missingKeyMessage(provider name: String,
                                  agentAccounts: [AgentCLI: AgentAccount] = [:],
                                  hasKey: (String) -> Bool) -> String? {
        if let harness = CodingHarness.byProviderName(name) {
            if let cli = AgentCLI(rawValue: harness.id), agentAccounts[cli] == .missing {
                return "\(harness.displayName) CLI is not installed yet. Install it or pick another model in Settings."
            }
            return nil
        }
        if isSubscriptionProvider(name) { return nil }
        let p = BrainLaunch.provider(named: name)
        guard let account = p.keyAccount, !hasKey(account) else { return nil }
        return "\(p.name) needs a key. Paste it in Settings > Models."
    }

    var isTaskRunning: Bool {
        current != nil || label == .working || label == .thinking
    }

    var current: TaskRecord? { tasks.first { $0.state == "active" } }
    var recent: [TaskRecord] { Array(tasks.filter { $0.state != "active" }.prefix(3)) }

    // MARK: - Unified readiness

    var readinessInputs: ReadinessInputs {
        ReadinessInputs(onboarded: onboarded,
                        disclosureAccepted: disclosureAccepted,
                        provider: provider,
                        missingKey: missingKey,
                        status: status,
                        isReconnecting: isReconnecting,
                        reconnectAttempts: reconnectAttempt,
                        brainNote: brainNote,
                        lastError: lastError,
                        lastDiagnostic: lastDiagnostic,
                        label: label)
    }

    var readiness: Readiness { Self.readiness(readinessInputs) }

    static func readiness(_ i: ReadinessInputs) -> Readiness {
        if !i.onboarded { return .needsSetup(sharingOnly: false) }
        if !i.disclosureAccepted { return .needsSetup(sharingOnly: true) }
        if i.isReconnecting { return .reconnecting(attempt: i.reconnectAttempts) }
        if i.status != .connected, let missing = i.missingKey, !missing.isEmpty {
            if missing.lowercased().contains("is not installed") {
                let copy = ConnectionCopy.plain(rawError: missing)
                return .stopped(title: copy.title, detail: copy.detail, diagnostic: missing, action: copy.action)
            }
            return .needsKey(provider: BrainLaunch.provider(named: i.provider).name)
        }
        switch i.status {
        case .connected:
            return i.label == .paused ? .paused : .ready
        case .connecting:
            return .starting
        case .unreachable(let why):
            if why.lowercased().contains("input monitoring") {
                let copy = ConnectionCopy.plain(rawError: why)
                return .needsPermission(kind: "Input Monitoring", detail: copy.detail)
            }
            let copy = ConnectionCopy.plain(rawError: why)
            let diagnostic = i.lastDiagnostic ?? (why.isEmpty ? i.brainNote : why) ?? i.lastError
            return .stopped(title: copy.title, detail: copy.detail, diagnostic: diagnostic, action: copy.action)
        case .off:
            let raw = i.lastDiagnostic ?? i.brainNote ?? i.lastError ?? ""
            let copy = ConnectionCopy.plain(rawError: raw.isEmpty ? "Not connected" : raw)
            let diagnostic = i.lastDiagnostic
                ?? (i.brainNote?.isEmpty == false ? i.brainNote : nil)
                ?? (i.lastError?.isEmpty == false ? i.lastError : nil)
            return .stopped(title: copy.title, detail: copy.detail, diagnostic: diagnostic, action: copy.action)
        }
    }

    func dismissError() {
        lastError = nil
        lastDiagnostic = nil
    }

    // MARK: - Session

    private var connectionAttempt = UUID()

    private func cancelReconnect() {
        reconnectWork?.cancel()
        reconnectWork = nil
    }

    static let maxReconnectAttempts = 5

    @discardableResult
    private func scheduleReconnect() -> Bool {
        guard autoStartBrain, reconnectAttempt < Self.maxReconnectAttempts, disclosureAccepted,
              BrainLaunch.localEndpoint(brainURL) != nil else {
            isReconnecting = false
            return false
        }
        cancelReconnect()
        reconnectAttempt += 1
        isReconnecting = true
        let delays: [TimeInterval] = [1, 2, 4, 8, 15]
        let delay = delays[min(reconnectAttempt - 1, delays.count - 1)]
        let work = DispatchWorkItem { [weak self] in
            guard let self, case .unreachable = self.status else { return }
            self.connect()
        }
        reconnectWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
        return true
    }

    static func isRetryableConnectionError(_ why: String) -> Bool {
        let lower = why.lowercased()
        if why == BrainLaunch.notInstalledMessage { return false }
        if lower.contains("input monitoring") { return false }
        if lower.contains("invalid session.create") { return false }
        if lower.contains("invalid service address") { return false }
        if lower.contains("must be private") { return false }
        if lower.contains("chmod 700 ~/.freefall") { return false }
        return true
    }

    /// Quietly heals an idle or post-sleep drop when the Mac wakes or the user
    /// opens Freefall.
    func reconnectIfIdleDisconnected() {
        guard onboarded, disclosureAccepted, !isReconnecting,
              case .unreachable(let why) = status,
              Self.isRetryableConnectionError(why) else { return }
        reconnectAttempt = 0
        connect()
    }

    static let startingLocalServiceNote = "Starting the local service"

    /// Start the local brain if needed (and allowed), then open the session.
    func connect() {
        cancelReconnect()
        lastError = nil
        lastDiagnostic = nil
        let attempt = UUID()
        connectionAttempt = attempt
        session?.close()
        session = nil
        // Nothing is captured or sent before the user accepted the disclosure.
        guard disclosureAccepted else {
            isReconnecting = false
            status = .off
            needsDisclosure = true
            showDisclosure()
            return
        }
        guard let url = BrainLaunch.sessionURL(brainURL) else {
            let why = "Invalid service address in Settings."
            isReconnecting = false
            status = .unreachable(why)
            brainNote = why
            lastDiagnostic = why
            failPending(why)
            return
        }
        status = .connecting
        guard autoStartBrain, BrainLaunch.localEndpoint(url.absoluteString) != nil else {
            brainNote = brain.running ? nil : externalBrainNote  // keys are never pushed to a brain we did not start
            openSession(at: url)
            return
        }
        brainNote = brain.running ? nil : Self.startingLocalServiceNote
        let accounts = keyAccountsForBrain
        brain.ensure(brainURL: url.absoluteString, providerSpec: providerSpec,
                     deciderSpec: deciderSpec, grounderSpec: grounderSpec,
                     keys: { KeychainStore.keys(for: accounts) }) { [weak self] outcome in
            // A newer connect() owns the session now; this completion is stale.
            guard let self, self.connectionAttempt == attempt else { return }
            switch outcome {
            case .started:
                self.brainNote = nil
                self.openSession(at: url)
            case .alreadyRunning:
                self.brainNote = self.brain.running ? nil : self.externalBrainNote
                self.openSession(at: url)
            case .failed(let why):
                self.brainNote = why
                self.lastDiagnostic = why
                self.status = .unreachable(why)
                self.stopActiveCaptureOnFailure()
                self.failPending(why)
                if Self.isRetryableConnectionError(why) && self.scheduleReconnect() {
                    self.lastError = nil
                } else {
                    self.isReconnecting = false
                    self.lastError = ConnectionCopy.plain(rawError: why).detail
                }
            }
        }
    }

    /// A key or the model changed: restart the brain we started so it picks them up.
    func brainSettingsChanged() {
        cancelReconnect()
        let attempt = UUID()
        connectionAttempt = attempt  // invalidates any in-flight connect completion
        session?.close()
        session = nil
        brainNote = nil
        reconnectAttempt = 0
        isReconnecting = false
        guard onboarded && disclosureAccepted else {
            status = .off
            return
        }
        if brain.running {
            status = .connecting
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                self?.brain.stop()
                DispatchQueue.main.async {
                    guard let self, self.connectionAttempt == attempt else { return }
                    self.connect()
                }
            }
        } else {
            connect()
        }
    }

    func failPending(_ why: String) {
        if !pendingText.isEmpty {
            let dropped = pendingText.joined(separator: "\n")
            pendingText.removeAll()
            let existing = draft.trimmingCharacters(in: .whitespacesAndNewlines)
            draft = existing.isEmpty ? dropped : existing + "\n" + dropped
        }
        if dryRun == .running {
            dryRun = .failed(why)
            forcedMode = nil  // the next session uses the mode the user picked
        }
    }

    func openSession(at url: URL) {
        session?.close()
        var cfg = SessionConfig()
        cfg.brainURL = url
        cfg.mode = effectiveMode
        cfg.driveConsent = driveConsent
        cfg.speed = speed
        cfg.captureMode = captureMode
        cfg.targetApp = captureMode == .app ? sharedApp : nil  // Private mode: input and capture stay in that app
        cfg.confirmations = confirmRisky
        cfg.captureEnabled = disclosureAccepted
        cfg.pointerTolerance = pointerTolerance
        cfg.capture.includeOwnWindows = letModelSeeFreefall
        overlay.setVisibleToCapture(letModelSeeFreefall)
        overlay.model.flySpeed = speed
        cfg.speakLive = true
        cfg.speech = speechSettings
        // Read only when the cloud voice is picked; it stays in this process.
        cfg.speechKey = { KeychainStore.read(account: "OPENAI_API_KEY") }
        let s = ClientSession(config: cfg, overlay: overlay)
        s.events.connected = { [weak self, weak s] c in
            guard let self, let s, self.session === s else { return }
            self.reconnectAttempt = 0
            self.isReconnecting = false
            self.cancelReconnect()
            self.status = .connected
            self.brainSession = c.session
            let queued = self.pendingText
            self.pendingText.removeAll()
            queued.forEach { self.session?.sendText($0) }
            if self.live { s.startLive(provider: LiveProviders.forApp(self.liveProvider)) }  // a reconnect keeps Live on
        }
        s.events.disconnected = { [weak self, weak s] why in
            // A session we closed on purpose (reconnect, dry run) reports late; ignore it.
            guard let self, let s, self.session === s else { return }
            self.status = .unreachable(why)
            self.lastDiagnostic = why
            self.failPending(why)
            if self.live { self.endLive(notify: false) }
            let retryable = Self.isRetryableConnectionError(why)
            if retryable && self.scheduleReconnect() {
                // Keep idle/transient reconnects calm; only surface an error if retries exhaust.
                self.lastError = nil
            } else {
                self.isReconnecting = false
                self.lastError = ConnectionCopy.plain(rawError: why).detail
            }
        }
        s.events.error = { [weak self, weak s] err in
            guard let self, let s, self.session === s else { return }
            let plain = ConnectionCopy.plain(rawError: err.message)
            self.lastError = plain.detail
            self.lastDiagnostic = "\(err.code): \(err.message)"
            self.overlay.model.showError(plain.title)
            if self.current == nil && !self.live { self.label = .idle }
        }
        s.events.liveState = { [weak self, weak s] l in
            guard let self, let s, self.session === s else { return }
            if l.on {
                self.liveDetail = l.provider.map { "\($0.split(separator: ":").last ?? "") · \(Int((l.fps ?? 1).rounded())) fps" }
            } else {
                if let err = l.error {
                    let plain = ConnectionCopy.plain(rawError: err)
                    self.lastError = plain.detail
                    self.lastDiagnostic = err
                    if self.live {
                        self.endLive(notify: false, keepDetail: plain.title)
                    } else {
                        self.liveDetail = plain.title
                    }
                    self.overlay.model.showError(plain.title)
                } else if self.live {
                    self.endLive(notify: false, keepDetail: nil)
                }
            }
        }
        s.events.say = { [weak self] text in self?.dryRunSaid = text }
        s.events.label = { [weak self] l in self?.label = BuddyState(label: l.label) }
        s.events.task = { [weak self] t in self?.taskUpdated(t) }
        s.events.commandDone = { [weak self] c, out in self?.commandDone(c, out) }
        s.events.clock = { [weak self] c in self?.clock(c) }
        s.events.log = { NSLog("Freefall: %@", $0) }
        status = .connecting
        session = s
        s.start()
    }

    func ask(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        lastError = nil
        lastDiagnostic = nil
        if let session, status == .connected, disclosureAccepted {
            session.sendText(t)  // also resumes input after a stop
        } else {
            // Sent once the session is up (the brain may take a few seconds to start).
            pendingText.append(t)
            if status != .connecting { connect() }
        }
        draft = ""
    }

    func cycleMode() {
        switch mode {
        case .dryRun: mode = .background
        case .background: mode = driveConsent ? .drive : .guide
        case .drive: mode = .guide
        case .guide: mode = .dryRun
        }
    }

    // MARK: - First-run dry run

    var dryRunSaid = ""
    var dryRunTaskID: String?

    /// A safe first run: a dry-run session (nothing is posted to any app) with
    /// the picked model.
    func runDryRun() {
        if let missing = missingKey {
            dryRun = .failed(missing)
            return
        }
        dryRun = .running
        dryRunInstant = false
        dryRunSaid = ""
        dryRunTaskID = nil
        forcedMode = .dryRun
        pendingText = ["Find the most obvious button on screen and say what it does. Dry run: do not change anything."]
        connect()
    }

    /// The first value moment, before any key: an instant command in a dry
    /// run. The brain matches "scroll down" before any model call, so it
    /// works with no model key and makes no network call.
    var dryRunInstant = false
    static let instantDryRunText = "scroll down"

    func runInstantDryRun() {
        dryRun = .running
        dryRunInstant = true
        dryRunSaid = ""
        dryRunTaskID = nil
        forcedMode = .dryRun
        pendingText = [Self.instantDryRunText]
        connect()
    }

    /// Called from task updates; finishes the dry run and returns to the chosen mode.
    func dryRunProgress(_ t: TaskUpdated) {
        guard dryRun == .running else { return }
        if dryRunTaskID == nil { dryRunTaskID = t.task_id }
        guard t.task_id == dryRunTaskID, t.state == "done" || t.state == "stopped" else { return }
        let key = TaskBook.run(session: brainSession, task: t.task_id)
        let planned = tasks.first { $0.run == key }?.steps.count ?? 0
        dryRun = t.state == "done" ? .done(planned: planned, said: dryRunSaid)
            : .failed(t.notes?.last ?? "The dry run stopped before it finished.")
        forcedMode = nil
        connect()
    }

    func stop() {
        pendingText.removeAll()  // a request still waiting for the brain is dropped too
        session?.userStop()
    }

    // MARK: - Live

    /// Live on: the mic streams continuously to the live model, which watches
    /// the screen and acts through the same safety gate and modes.
    func setLive(_ on: Bool) {
        if on == live { return }
        if !on { wantsLive = false; endLive(notify: true); return }
        // The Live model's company must be in what the user accepted; if it
        // is new, ask first (accepting turns Live on). No audio or frame before.
        guard consent.covers(recipients(includeLive: true)) else {
            wantsLive = true
            needsDisclosure = true
            showDisclosure()
            return
        }
        if listening { stopListening() }
        let sink = audioSink
        sink.configure(session: session, active: true)
        mic.onLevel = { [weak self] lv in DispatchQueue.main.async { self?.overlay.model.setMicLevel(lv) } }
        mic.onChunk = { [weak sink] c in sink?.send(c) }
        do { try mic.start(deviceUID: microphoneUID) } catch {
            sink.setActive(false)
            overlay.model.showError("Microphone unavailable")
            return
        }
        live = true
        liveDetail = "Starting"
        if let session, status == .connected { session.startLive(provider: LiveProviders.forApp(liveProvider)) } else if status != .connecting { connect() }
        overlay.model.set(state: .listening)
    }

    func endLive(notify: Bool, keepDetail: String? = nil) {
        guard live else { return }
        live = false
        liveDetail = keepDetail
        audioSink.setActive(false)
        mic.stop()
        if notify { session?.stopLive() }
        overlay.model.setMicLevel(0)
        overlay.model.set(state: .idle)
    }

    private func stopActiveCaptureOnFailure() {
        if live { endLive(notify: false) }
        if listening {
            if usingLocalSpeech {
                localSpeech.stop()
                usingLocalSpeech = false
            } else {
                audioSink.setActive(false)
                mic.stop()
            }
            listening = false
            overlay.model.setMicLevel(0)
            overlay.model.set(state: .idle)
        }
    }

    /// Push to talk: hold ⌃Space (or tap the mic button for auto-send on pause).
    /// Uses on-device macOS Speech Recognition automatically when no OpenAI STT key is saved.
    func startListening(autoStopOnSilence: Bool = false) {
        guard inputPreference.allowsVoice else { return }
        session?.stopSpeaking()  // the talk shortcut silences Freefall at once
        guard !listening, !live else { return }
        guard disclosureAccepted else { needsDisclosure = true; showDisclosure(); return }
        if session == nil || status != .connected { connect() }
        session?.resumeInput()

        let hasOpenAIKey = KeychainStore.has(account: "OPENAI_API_KEY")
        if !hasOpenAIKey {
            usingLocalSpeech = true
            listening = true
            overlay.model.set(state: .listening)
            localSpeech.onLevel = { [weak self] lv in
                self?.overlay.model.setMicLevel(lv)
            }
            localSpeech.onPartial = { [weak self] text in
                self?.draft = text
            }
            localSpeech.onFinal = { [weak self] text in
                guard let self else { return }
                self.listening = false
                self.usingLocalSpeech = false
                self.overlay.model.setMicLevel(0)
                if !text.isEmpty {
                    self.ask(text)
                } else {
                    self.overlay.model.set(state: .idle)
                }
            }
            localSpeech.onError = { [weak self] msg in
                guard let self else { return }
                self.listening = false
                self.usingLocalSpeech = false
                self.overlay.model.setMicLevel(0)
                let plain = ConnectionCopy.plain(rawError: msg)
                self.lastError = plain.detail
                self.lastDiagnostic = msg
                self.overlay.model.showError(plain.title)
            }
            localSpeech.start(autoStopOnSilence: autoStopOnSilence, deviceUID: microphoneUID)
            return
        }

        usingLocalSpeech = false
        let sink = audioSink
        sink.configure(session: session, active: true)
        mic.onLevel = { [weak self] lv in DispatchQueue.main.async { self?.overlay.model.setMicLevel(lv) } }
        mic.onChunk = { [weak sink] c in sink?.send(c) }
        do {
            try mic.start(deviceUID: microphoneUID)
            listening = true
            overlay.model.set(state: .listening)
        } catch {
            sink.setActive(false)
            overlay.model.showError("Microphone unavailable")
        }
    }

    func stopListening() {
        guard listening, !live else { return }
        if usingLocalSpeech {
            localSpeech.stop()
            return
        }
        audioSink.setActive(false)
        mic.stop()
        listening = false
        session?.endAudio()
        overlay.model.set(state: .thinking)
    }

    // MARK: - Task bookkeeping

    func taskUpdated(_ t: TaskUpdated) {
        TaskBook.update(t, session: brainSession, mode: effectiveMode.rawValue, in: &tasks)
        HistoryStore.save(tasks)
        dryRunProgress(t)
    }

    func commandDone(_ c: WireCommand, _ out: ExecOutcome) {
        var s = Step(id: c.cmd_id, line: c.line, text: Step.words(for: c.line), status: out.ok ? .done : .failed, ok: out.ok, via: out.via)
        if let w = confirmStarted.removeValue(forKey: c.cmd_id) { s.waitedMs = Date().timeIntervalSince(w) * 1000 }
        TaskBook.record(s, session: brainSession, in: &tasks)
    }

    func clock(_ c: ClockReport) {
        guard let (i, j) = TaskBook.stepIndex(cmd: c.cmd_id, session: brainSession, in: tasks) else { return }
        tasks[i].steps[j].see = c.obs
        tasks[i].steps[j].send = c.net
        tasks[i].steps[j].think = c.inf
        tasks[i].steps[j].act = c.disp
        tasks[i].steps[j].app = c.app
        tasks[i].steps[j].check = c.fb
        HistoryStore.save(tasks)
    }
}

extension Step {
    /// Plain words for a command line ("click 712 116" -> "Clicked").
    static func words(for line: String) -> String {
        guard let c = CommandParser.parse(line)?.command else { return line }
        switch c {
        case .type(let t): return "Typed \"\(t)\""
        case .click: return "Clicked"
        case .double: return "Double-clicked"
        case .press(let k): return "Pressed \(k.joined(separator: "+"))"
        case .scroll: return "Scrolled"
        case .drag: return "Dragged"
        case .move: return "Moved"
        case .wait(let ms): return "Waited \(ms) ms"
        case .say(let t): return "Said \"\(t)\""
        case .done(let t): return t.isEmpty ? "Done" : t
        case .inspect: return "Looked closer"
        case .pressElement: return "Pressed"
        case .typeElement(_, let t): return "Typed \"\(t)\""
        case .focusElement: return "Focused"
        case .open(let name): return "Opened \(name)"
        case .pointAt(_, _, let l), .pointElement(_, let l): return l.isEmpty ? "Pointed" : "Pointed at \"\(l)\""
        case .circle: return "Circled"
        case .arrow: return "Drew an arrow"
        case .highlight: return "Highlighted"
        case .clearInk: return "Cleared the drawings"
        default: return line
        }
    }
}

enum HistoryStore {
    private static let ioQueue = DispatchQueue(label: "freefall.history", qos: .utility)

    static var url: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Freefall")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("history.json")
    }
    static func load() -> [TaskRecord] {
        guard let d = try? Data(contentsOf: url) else { return [] }
        return (try? JSONDecoder().decode([TaskRecord].self, from: d)) ?? []
    }
    static func save(_ t: [TaskRecord]) {
        let snapshot = Array(t.prefix(200))
        ioQueue.async {
            if let d = try? JSONEncoder().encode(snapshot) { try? d.write(to: url, options: .atomic) }
        }
    }
}

/// Permission checks; none of these prompt.
final class PermissionsModel: ObservableObject {
    @Published var screen = CGPreflightScreenCaptureAccess()
    @Published var accessibility = AXIsProcessTrusted()
    // Microphone state lives in MicrophonePermission (FreefallClient/Audio.swift).
    private var timer: Timer?

    func poll() {
        stopPolling()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
    }
    func stopPolling() {
        timer?.invalidate()
        timer = nil
    }
    deinit { timer?.invalidate() }
    func refresh() {
        screen = CGPreflightScreenCaptureAccess()
        accessibility = AXIsProcessTrusted()
    }
    static func open(_ pane: String) {
        // macOS lists an app under a privacy setting only after the app has asked for it.
        switch pane {
        case "Privacy_Microphone":
            if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
                AVCaptureDevice.requestAccess(for: .audio) { _ in }
                return
            }
        case "Privacy_ScreenCapture":
            if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
        case "Privacy_Accessibility":
            if !AXIsProcessTrusted() {
                _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
            }
        default: break
        }
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") { NSWorkspace.shared.open(u) }
    }
}
