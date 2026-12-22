import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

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

@MainActor @Test func stopAndEditWaitsForAnExplicitResubmission() throws {
    let (state, _) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .denied))
    state.tasks = []
    state.brainSession = "correction"
    let request = TaskUpdated(taskID: "1", state: "active", title: "Open the blue folder", origin: "user")
    TaskBook.update(request, session: state.brainSession, mode: "dry-run", in: &state.tasks)
    let task = try #require(state.current)
    #expect(state.stopAndEdit(task))
    #expect(state.session?.stopped == true)
    #expect(state.draft == request.title && state.pendingText.isEmpty)
    state.draft = "Open the green folder"
    state.ask(state.draft)
    #expect(state.session?.stopped == true)
    #expect(state.draft == "Open the green folder" && state.pendingText.isEmpty)
    var stopped = request
    stopped.state = "stopped"
    TaskBook.update(stopped, session: state.brainSession, mode: "dry-run", in: &state.tasks)
    #expect(state.session?.stopped == true)
    state.ask(state.draft)
    #expect(state.draft.isEmpty && state.session?.stopped == false)
}

@MainActor @Test func activePlannerRecordDoesNotBlockANewTypedRequest() {
    let (state, _) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .denied))
    state.tasks = []
    state.brainSession = "idle"
    let record = TaskUpdated(taskID: "2", state: "active", title: "Planner suggestion", origin: "model")
    TaskBook.update(record, session: state.brainSession, mode: "dry-run", in: &state.tasks)
    state.draft = "Open the green folder"
    state.ask(state.draft)
    #expect(state.draft.isEmpty && !state.answerIsProblem)
}

@MainActor @Test(arguments: ["model", "unknown", "old session", "superseded", "draft", "finished"])
func stopAndEditRejectsStaleOrUntrustedRequestsAndKeepsDrafts(_ reason: String) throws {
    let (state, _) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .denied))
    state.tasks = []
    state.brainSession = "current"
    let origin = reason == "unknown" ? nil : (reason == "model" ? "model" : "user")
    var request = TaskUpdated(taskID: "1", state: "active", title: "Open the blue folder", origin: origin)
    TaskBook.update(request, session: state.brainSession, mode: "dry-run", in: &state.tasks)
    let task = try #require(state.current)
    if reason == "old session" { state.brainSession = "new" }
    if reason == "superseded" { request.task_id = "2" }
    if reason == "finished" { request.state = "done" }
    if reason == "draft" { state.draft = "An unfinished request" }
    TaskBook.update(request, session: "current", mode: "dry-run", in: &state.tasks)
    let draft = state.draft
    #expect(!state.stopAndEdit(task))
    #expect(state.draft == draft && state.pendingText.isEmpty)
    #expect(state.session?.stopped == false)
}
