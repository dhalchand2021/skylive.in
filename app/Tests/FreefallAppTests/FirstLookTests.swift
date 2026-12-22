import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// X, 16 Dec: OpenDive "works out of the box". Freefall asked for an agent, a
/// consent, three permissions and a voice model before a new user saw it do
/// anything. The agent page now offers "scroll down" as a dry run first: an
/// instant command (no model call) on a brain the app starts with the Demo
/// model and no keys, in a session that captures nothing. It is the one
/// session allowed before the disclosure, because nothing can leave the Mac.

@MainActor
private func firstRunState() -> (AppState, () -> [String]) {
    let s = onboardingState()
    s.consent = Disclosure.Consent()  // a first run: nothing accepted yet
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    var specs: [String] = []
    s.ensureBrain = { [unowned s] _, _ in specs.append(s.brainProviderSpec) }  // never answers: no real brain
    return (s, { specs })
}

@Test func firstLookIsOfferedOnlyWhenTheAppStartsItsOwnLocalBrainAndNothingIsOpen() {
    #expect(OnboardingFlow.firstLookAllowed(autoStartBrain: true, brainURL: "ws://127.0.0.1:8765/v1/session", sessionOpen: false))
    #expect(OnboardingFlow.firstLookAllowed(autoStartBrain: true, brainURL: "ws://localhost:8765/v1/session", sessionOpen: false))
    #expect(!OnboardingFlow.firstLookAllowed(autoStartBrain: false, brainURL: "ws://127.0.0.1:8765/v1/session", sessionOpen: false),
            "a brain the user runs could have any model")
    #expect(!OnboardingFlow.firstLookAllowed(autoStartBrain: true, brainURL: "wss://brain.example.com/v1/session", sessionOpen: false),
            "never a remote brain")
    #expect(!OnboardingFlow.firstLookAllowed(autoStartBrain: true, brainURL: "ws://127.0.0.1:8765/v1/session", sessionOpen: true))
    #expect(OnboardingFlow.firstLookProvider == "Demo")
    #expect(BrainLaunch.provider(named: OnboardingFlow.firstLookProvider).keyAccount == nil)
}

@MainActor @Test func firstLookStartsTheDemoBrainWithNoKeyBeforeTheDisclosure() {
    let (s, specs) = firstRunState()
    var disclosures = 0
    s.showDisclosure = { disclosures += 1 }
    #expect(!s.disclosureAccepted)
    #expect(s.firstLookAvailable)
    s.runFirstLook()
    #expect(disclosures == 0, "the first look does not ask for consent: it sends nothing")
    #expect(!s.needsDisclosure)
    #expect(specs() == ["fake:demo"], "the brain runs the scripted Demo model, not OpenAI")
    #expect(s.brainAccounts.isEmpty, "no Keychain key is read for it")
    #expect(s.effectiveMode == .dryRun)
    #expect(s.pendingText.map(\.text) == ["scroll down"])
    #expect(s.firstLookState == .running)
    #expect(s.provider == "OpenAI", "the user's choice is untouched")
}

@MainActor @Test func everyOtherConnectBeforeTheDisclosureStillWaitsForIt() {
    let (s, specs) = firstRunState()
    var disclosures = 0
    s.showDisclosure = { disclosures += 1 }
    s.connect()
    #expect(disclosures == 1)
    #expect(s.needsDisclosure)
    #expect(specs().isEmpty)
}

@MainActor @Test func theFirstLookSessionCapturesNothing() {
    var base = SessionConfig()
    base.captureEnabled = true
    base.inputTap = true
    base.flyToTargets = true
    base.speakLive = true
    base.speechKey = { "not-a-key" }
    let look = AppState.withoutCapture(base, drawOnScreen: true)
    #expect(!look.captureEnabled)
    #expect(look.blankFrames, "plain gray frames: no screen and no Screen Recording permission")
    #expect(!look.inputTap, "no Input Monitoring")
    #expect(!look.speakLive)
    #expect(look.speech == nil)
    #expect(look.speechKey() == nil)
    #expect(look.flyToTargets, "the companion may show where it would scroll")
    #expect(!AppState.withoutCapture(base, drawOnScreen: false).flyToTargets, "the self-test draws nothing")
}

@MainActor @Test func aFinishedFirstLookSaysHowLongItTookAndLeavesNoSession() {
    let (s, _) = firstRunState()
    var now: TimeInterval = 100
    s.audioClock = { now }
    s.runFirstLook()
    s.session = ClientSession(config: SessionConfig())  // as if the brain answered
    now = 100.084
    s.demoProgress(TaskUpdated(taskID: "1", state: "active", title: "scroll down"))
    #expect(s.firstLookState == .running)
    s.demoProgress(TaskUpdated(taskID: "1", state: "done", title: "scroll down"))
    #expect(s.firstLookState == .done(planned: 0, said: ""))
    #expect(s.firstLookMS == 84)
    #expect(!s.firstLook)
    #expect(s.session == nil)
    #expect(s.forcedMode == nil)
    #expect(s.demo == .idle, "the practice page's own dry run is untouched")
    #expect(s.brainProviderSpec == "openai:gpt-6-luna", "the next connect restarts the brain with the chosen model")
    #expect(!s.brainAccounts.isEmpty)
}

@MainActor @Test func aFailedFirstLookSaysWhyAndEnds() {
    let s = onboardingState()
    s.consent = Disclosure.Consent()
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    s.ensureBrain = { _, done in done(.failed(BrainLaunch.notInstalledMessage)) }
    s.runFirstLook()
    #expect(s.firstLookState == .failed(BrainLaunch.notInstalledMessage))
    #expect(!s.firstLook)
    #expect(s.pendingText.isEmpty)
    #expect(s.forcedMode == nil)
}

@MainActor @Test func theAgentPageOffersItAndSaysNothingLeavesTheMac() async {
    let (s, _) = firstRunState()
    let entries = await spoken(.agent, s)
    let look = entries.first { $0.control && $0.label == "See it work first: try scroll down" }
    #expect(look?.hint?.contains("no model, no key and no permission") == true)
    #expect(look?.hint?.contains("nothing leaves this Mac") == true)
    s.autoStartBrain = false
    let without = await spoken(.agent, s)
    #expect(!without.contains { $0.label.hasPrefix("See it work first") }, "not offered when it cannot start its own brain")
}

/// Review of e425cd6c: after the first look the Demo brain kept running, so
/// picking a model restarted it and called connect(); before the consent that
/// asked for the disclosure, and "I understand" then started a capturing
/// session before the permissions page.
@MainActor @Test func pickingAModelAfterTheFirstLookNeitherConnectsNorAsksForTheDisclosure() {
    let (s, specs) = firstRunState()
    var stops = 0
    var running = true
    s.brainIsRunning = { running }
    s.stopOwnBrain = { stops += 1; running = false }
    var disclosures = 0
    s.showDisclosure = { disclosures += 1 }
    s.runFirstLook()
    s.session = ClientSession(config: SessionConfig())
    s.demoProgress(TaskUpdated(taskID: "1", state: "done", title: "scroll down"))
    #expect(stops == 1, "the Demo brain stops when the first look ends before the consent")
    running = true  // even if it were still running
    s.chooseModel("Anthropic")
    #expect(s.provider == "Anthropic")
    #expect(!s.needsDisclosure)
    #expect(disclosures == 0)
    #expect(specs() == ["fake:demo"], "no brain start for the new model before the consent")
    #expect(stops == 2)
    #expect(s.session == nil)
}

@MainActor @Test func stopAndAModeChangeEndTheFirstLook() {
    let (s, _) = firstRunState()
    s.stopOwnBrain = {}
    s.runFirstLook()
    s.stop()
    #expect(!s.firstLook)
    #expect(s.forcedMode == nil)
    #expect(s.firstLookState == .failed("Stopped before it finished."))

    s.runFirstLook()
    #expect(s.firstLook)
    s.session = ClientSession(config: SessionConfig())
    s.mode = s.mode == .guide ? .background : .guide
    #expect(!s.firstLook)
    #expect(s.session == nil)
    #expect(s.firstLookState == .failed("Stopped: the mode changed."))
}

@MainActor @Test func noFirstLookWithAUserRunBrain() {
    let (s, specs) = firstRunState()
    s.autoStartBrain = false
    #expect(!s.firstLookAvailable)
    s.runFirstLook()
    #expect(!s.firstLook)
    #expect(specs().isEmpty)
    #expect(s.firstLookState == .idle)
}

/// Wires an offline session to `state` and delivers `session.created`, returning
/// the session and every outgoing envelope it sent (no socket, no screen capture).
@MainActor
private func connectFirstLook(_ state: AppState, created: SessionCreated) throws -> (ClientSession, () -> [Envelope]) {
    var cfg = AppState.withoutCapture(SessionConfig(), drawOnScreen: false)
    cfg.mode = state.effectiveMode
    cfg.blankFrames = false
    let client = ClientSession(config: cfg)
    var sent: [Envelope] = []
    client.connection.sentTap = { sent.append($0) }
    state.session = client
    state.status = .connecting
    state.wire(client)
    client.opened()
    client.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: try JSONValue.from(created)))
    return (client, { sent })
}

@MainActor @Test func firstLookConnectsAndSendsScrollDownBeforeDisclosure() throws {
    let (s, _) = firstRunState()
    var disclosures = 0
    s.showDisclosure = { disclosures += 1 }
    s.runFirstLook()
    let (client, sent) = try connectFirstLook(s, created: SessionCreated(
        session: "s-look", provider: "fake:demo", decider: "local", stt: "off", voice_local: false))
    defer { client.close() }

    #expect(disclosures == 0 && !s.needsDisclosure)
    #expect(s.status == .connected && s.session === client && !client.stopped)
    #expect(s.firstLook && s.firstLookState == .running)
    #expect(s.pendingText.isEmpty)
    let appended = sent().filter { $0.type == EventType.inputTextAppend }
    #expect(appended.count == 1)
    let payload = try appended.first?.payload(InputTextAppend.self)
    #expect(payload?.text == AppState.instantDemoText)
    #expect(!sent().contains { $0.type == EventType.memorySet }, "the first look never sends memory")
}

@MainActor @Test func firstLookFailsClosedWhenBrainReportsRemoteOrUnknownRecipient() throws {
    let unexpected: [SessionCreated] = [
        SessionCreated(session: "s-dec", provider: "fake:demo", decider: "gemini-decision:gemini-decision-2",
                       stt: "off", voice_local: false),
        SessionCreated(session: "s-prov", provider: "openai:gpt-6-luna", decider: "local",
                       stt: "off", voice_local: false),
        SessionCreated(session: "s-stt", provider: "fake:demo", decider: "local",
                       stt: "openai:gpt-4o-mini-transcribe", voice_local: false),
        SessionCreated(session: "s-old-stt", provider: "fake:demo", decider: "local"),
        SessionCreated(session: "s-no-prov", provider: nil, decider: "local", stt: "off", voice_local: false),
        SessionCreated(session: "s-no-dec", provider: "fake:demo", decider: nil, stt: "off", voice_local: false),
        SessionCreated(session: "s-empty"),
    ]
    for created in unexpected {
        let (s, _) = firstRunState()
        var disclosures = 0
        s.showDisclosure = { disclosures += 1 }
        var stops = 0
        s.brainIsRunning = { true }
        s.stopOwnBrain = { stops += 1 }
        s.runFirstLook()
        let (client, sent) = try connectFirstLook(s, created: created)
        defer { client.close() }

        #expect(client.stopped, "session \(created.session) must close before sending anything")
        #expect(s.session == nil && s.status == .off)
        #expect(!s.firstLook && s.forcedMode == nil)
        if case .failed = s.firstLookState { } else { Issue.record("expected failed state for \(created.session), got \(s.firstLookState)") }
        #expect(s.pendingText.isEmpty)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(disclosures == 0 && !s.needsDisclosure)
        #expect(stops == 1)
        #expect(s.brainReportsDecider == nil && s.brainReportsSpecs.isEmpty && s.brainReportsVoiceLocal == nil)
    }

    // Even after earlier consent (Run onboarding again), first look still refuses remote recipients.
    let (consented, _) = firstRunState()
    consented.consent = Disclosure.Consent(accepted: ["OpenAI"])
    #expect(consented.disclosureAccepted)
    consented.runFirstLook()
    let (client, sent) = try connectFirstLook(consented, created: SessionCreated(
        session: "s-consented-remote", provider: "openai:gpt-6-luna", decider: "local",
        stt: "off", voice_local: false))
    defer { client.close() }
    #expect(client.stopped && consented.session == nil && !consented.firstLook)
    if case .failed = consented.firstLookState { } else { Issue.record("expected failed state, got \(consented.firstLookState)") }
    #expect(!sent().contains { $0.type == EventType.inputTextAppend })
}

@MainActor @Test func endFirstLookClearsDemoBrainReportsSoDisclosureSeesRealSettings() throws {
    let (s, _) = firstRunState()
    s.stopOwnBrain = {}
    let configuredDecider = s.deciderSpec
    s.runFirstLook()
    let (client, sent) = try connectFirstLook(s, created: SessionCreated(
        session: "s-loc-voice", provider: "fake:demo", decider: "local",
        stt: "openai:gpt-4o-mini-transcribe", voice_local: true))
    defer { client.close() }

    #expect(s.status == .connected)
    #expect(sent().contains { $0.type == EventType.inputTextAppend })
    #expect(s.brainReportsDecider == "local")
    #expect(s.brainReportsVoiceLocal == true)
    #expect(!s.brainReportsSpecs.isEmpty)

    s.demoProgress(TaskUpdated(taskID: "1", state: "done", title: "scroll down"))
    #expect(!s.firstLook && s.session == nil && s.status == .off)
    #expect(s.brainReportsDecider == nil)
    #expect(s.brainReportsSpecs.isEmpty)
    #expect(s.brainReportsVoiceLocal == nil)
    #expect(!s.voiceStaysLocal)
    #expect(s.deciderSpec == configuredDecider, "Demo's local decider must not hide the configured decider")
    #expect(!s.disclosureText.contains("Your voice stays on this Mac"))
}

@MainActor @Test func stoppingFirstLookDuringBrainStartupClearsNoteAndIgnoresLateCompletion() {
    let (s, _) = firstRunState()
    s.stopOwnBrain = {}
    var completions: [(BrainProcess.Outcome) -> Void] = []
    s.ensureBrain = { _, done in completions.append(done) }

    s.runFirstLook()
    #expect(s.status == .connecting)
    #expect(s.brainNote == "Starting the brain")
    #expect(completions.count == 1)

    s.stop()
    #expect(!s.firstLook)
    #expect(s.status == .off)
    #expect(s.brainNote == nil, "canceling startup must not leave a stale Starting the brain note")
    #expect(s.firstLookState == .failed("Stopped before it finished."))

    // Late outcomes from the canceled launch are ignored.
    completions[0](.failed("late failure"))
    #expect(s.status == .off)
    #expect(s.brainNote == nil)
    #expect(s.firstLookState == .failed("Stopped before it finished."))

    completions[0](.started)
    #expect(s.status == .off && s.session == nil && s.brainNote == nil)

    // A fresh retry still reports its own failure cleanly.
    s.runFirstLook()
    #expect(s.firstLook && s.status == .connecting && s.brainNote == "Starting the brain")
    #expect(completions.count == 2)
    completions[1](.failed("fresh failure"))
    #expect(!s.firstLook)
    #expect(s.firstLookState == .failed("fresh failure"))
    #expect(s.brainNote == "fresh failure")
    #expect(s.status == .off)
}
