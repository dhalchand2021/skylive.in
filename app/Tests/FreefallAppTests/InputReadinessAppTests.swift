import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// A request made while Freefall.app lacks a grant is not queued or sent: the
/// answer card names the missing grant, and the status for `freefall-client doctor` is
/// recorded either way.
private final class CountingMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    private(set) var starts = 0
    func start() throws { starts += 1 }
    func stop() {}
}

@MainActor
private func readinessState(_ p: InputReadiness.Permissions, mic: CountingMic = CountingMic())
    -> (AppState, () -> [InputReadiness.Status]) {
    KeychainStore.service = "ai.freefall.input-readiness-tests"
    let suite = "ai.freefall.app.input-readiness-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: true)))
    s.startAudioWatch = { _ in { } }
    s.readPermissions = { p }
    var recorded: [InputReadiness.Status] = []
    s.recordReadiness = { recorded.append($0) }
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    return (s, { recorded })
}

@MainActor @Test func typedRequestWithoutScreenRecordingIsNotSentAndSaysWhatToTurnOn() {
    let (s, recorded) = readinessState(.init(screenRecording: false, accessibility: true, microphone: .allowed))
    s.draft = "open the Downloads folder"
    s.ask("open the Downloads folder")
    #expect(s.pendingText.isEmpty)
    #expect(s.answerIsProblem)
    #expect(s.answer?.contains("Screen Recording is off for Freefall") == true)
    #expect(s.draft == "open the Downloads folder", "the request can be sent again once it is fixed")
    let status = recorded().last
    #expect(status?.problems == ["screen-recording", "model-key"])
    #expect(status?.provider == "OpenAI")
}

/// The preflight said no, but this session's capture delivered a frame a
/// moment ago: Screen Recording works, so the request goes out.
@MainActor @Test func aPreflightFalseNegativeDoesNotStopARequestWhileFramesArrive() {
    let (s, recorded) = readinessState(.init(screenRecording: false, accessibility: true, microphone: .allowed))
    s.session?.noteScreenFrame()
    s.draft = "scroll down"
    s.ask("scroll down")
    #expect(!s.answerIsProblem)
    #expect(s.answer == nil)
    #expect(s.draft.isEmpty, "sent at once")
    let status = recorded().last
    #expect(status?.screenRecording == false)
    #expect(status?.screenFramesSeen == true)
    #expect(status?.problems == ["model-key"])
}

@MainActor @Test func anOldFrameIsNoProofOfScreenRecording() {
    let (s, _) = readinessState(.init(screenRecording: false, accessibility: true, microphone: .allowed))
    s.session?.noteScreenFrame(at: Date().addingTimeInterval(-60))
    s.ask("scroll down")
    #expect(s.pendingText.isEmpty)
    #expect(s.answer?.contains("Screen Recording is off for Freefall") == true)
}

@MainActor @Test func typedRequestWithoutAccessibilityIsNotSent() {
    let (s, _) = readinessState(.init(screenRecording: true, accessibility: false, microphone: .denied))
    s.ask("scroll down")
    #expect(s.pendingText.isEmpty)
    #expect(s.answer?.contains("is off for Freefall, so no screen is sent") == true)
}

@MainActor @Test func talkShortcutWithTheMicrophoneOffDoesNotShowListening() {
    let mic = CountingMic()
    let (s, recorded) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .denied), mic: mic)
    s.startListening()
    #expect(mic.starts == 0)
    #expect(!s.listening)
    #expect(s.answer?.contains("the microphone is off for Freefall") == true)
    #expect(recorded().last?.microphone == .denied)
}

@MainActor @Test func typingStillWorksWithTheMicrophoneOff() {
    let (s, _) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .denied))
    s.draft = "scroll down"
    s.ask("scroll down")  // the session is up: sent at once
    #expect(s.draft.isEmpty)
    #expect(!s.answerIsProblem)
    #expect(s.answer == nil)
}

@MainActor @Test func selfTestSessionsAreNeverStopped() {
    let (s, recorded) = readinessState(.init(screenRecording: false, accessibility: false, microphone: .denied))
    s.quietSessions = true
    #expect(s.checkReadiness(for: .typed) == nil)
    #expect(recorded().count == 1)
}

@MainActor private func disconnectedAskState() -> AppState {
    let (state, _) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .denied))
    state.session = nil
    state.status = .off
    state.mode = .dryRun
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    return state
}

@MainActor private func connectAndRecordAsks(_ state: AppState) -> () -> [String] {
    let session = ClientSession(config: SessionConfig())
    var requests: [String] = []
    session.connection.sentTap = {
        if $0.type == EventType.inputTextAppend, let text = $0.data["text"]?.string { requests.append(text) }
    }
    state.session = session
    state.wire(session)
    session.events.connected(SessionCreated(session: "fixture"))
    return { requests }
}

@MainActor @Test func aSecondAskWhileConnectingStaysInTheDraft() {
    let state = disconnectedAskState()
    var launches = 0
    state.ensureBrain = { _, _ in launches += 1 }  // leave the first request waiting; no real brain

    state.draft = "Read the report total"
    state.ask(state.draft)
    #expect(state.status == .connecting)
    #expect(state.pendingText.map(\.text) == ["Read the report total"])
    #expect(state.draft.isEmpty)

    state.draft = "Find the invoice date"
    state.ask(state.draft)
    #expect(launches == 1)
    #expect(state.pendingText.map(\.text) == ["Read the report total"])
    #expect(state.draft == "Find the invoice date")
    #expect(state.answerIsProblem)
    #expect(state.answer?.contains("still waiting for the brain") == true)

    let requests = connectAndRecordAsks(state)
    #expect(requests() == ["Read the report total"])
    #expect(state.pendingText.isEmpty)
    #expect(state.draft == "Find the invoice date")

    // On the idle connection, the retained draft is available to submit again.
    state.ask(state.draft)
    #expect(requests() == ["Read the report total", "Find the invoice date"])
    #expect(state.draft.isEmpty)
}

@MainActor @Test(arguments: ["", "Find the invoice date"])
func changingModeWhileConnectingReleasesTheWaitingAsk(existingDraft: String) {
    let (state, _) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .allowed))
    state.mode = .background
    let old = ClientSession(config: SessionConfig())
    state.session = old
    state.status = .connecting
    state.wire(old)
    var launches = 0
    state.ensureBrain = { _, _ in launches += 1 }

    let first = "Read the report total"
    state.draft = first
    state.ask(state.draft)
    #expect(state.pendingText.map(\.text) == [first])
    state.draft = existingDraft

    state.mode = .dryRun
    #expect(state.session == nil)
    #expect(state.status == .off)
    #expect(state.pendingText.isEmpty)
    #expect(state.draft == (existingDraft.isEmpty ? first : existingDraft))
    #expect(state.answerIsProblem)
    #expect(state.answer?.contains("mode changed") == true)

    old.events.connected(SessionCreated(session: "stale fixture"))
    #expect(state.session == nil)
    let retry = state.draft
    state.ask(retry)
    #expect(launches == 1)
    #expect(state.status == .connecting)
    #expect(state.pendingText.map(\.text) == [retry])
    #expect(state.draft.isEmpty)
}

@MainActor @Test func changingModeDuringBrainLaunchReleasesTheWaitingAsk() {
    let state = disconnectedAskState()
    var failLaunch: (() -> Void)?
    var launches = 0
    state.ensureBrain = { _, finish in
        launches += 1
        failLaunch = { finish(.failed("Late startup failure")) }
    }

    state.draft = "Read the total"
    state.ask(state.draft)
    #expect(state.status == .connecting && state.session == nil)
    let newer = "  Find the invoice date  "
    state.draft = newer
    state.ask(state.draft)
    #expect(launches == 1)

    state.mode = .background
    #expect(state.pendingText.isEmpty && state.draft == newer)
    #expect(state.status == .off)
    #expect(state.brainNote == nil)
    failLaunch?()
    #expect(state.status == .off && state.draft == newer)

    state.ask(state.draft)
    #expect(launches == 2)
    #expect(state.pendingText.map(\.text) == ["Find the invoice date"])
}

@MainActor @Test(arguments: [false, true])
func anAskWaitingForDisclosureOnlyRunsInItsOriginalMode(changeMode: Bool) {
    let state = disconnectedAskState()
    state.consent = Disclosure.Consent()
    state.ensureBrain = { _, _ in }  // complete the connection in memory below
    state.draft = "Read the total"
    state.ask(state.draft)
    #expect(state.needsDisclosure && state.status == .off && state.session == nil)
    #expect(state.pendingText.map(\.text) == ["Read the total"])

    state.draft = "Find the invoice date"
    state.ask(state.draft)
    if changeMode {
        state.mode = .background
        #expect(state.pendingText.isEmpty)
    }
    state.acceptDisclosure()
    #expect(state.disclosureAccepted && state.status == .connecting)

    let requests = connectAndRecordAsks(state)
    #expect(requests() == (changeMode ? [] : ["Read the total"]))
    #expect(state.pendingText.isEmpty)
    #expect(state.draft == "Find the invoice date")
}
