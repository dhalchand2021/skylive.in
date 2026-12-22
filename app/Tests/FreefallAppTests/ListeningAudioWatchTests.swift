import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private struct MicFailure: Error {}

private final class FakeMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var startError: Error?
    private(set) var starts = 0
    private(set) var stops = 0

    func start() throws {
        starts += 1
        if let startError { throw startError }
    }

    func stop() { stops += 1 }

    func emit(_ data: Data = Data([0, 0])) { onChunk?(data) }
}

@MainActor
private func watchState(_ mic: FakeMic) -> AppState {
    KeychainStore.service = "ai.freefall.listening-watch-tests"
    let suite = "ai.freefall.app.listening-watch-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt
    s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]
    s.speechModel = ""
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.voiceOn = true
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: true)))
    s.startAudioWatch = { _ in { } }  // no timer in tests: tests call the check directly
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    return s
}

// MARK: - Pure watchdog

@Test func watchWarnsOnceAfterNoAudioAndRecoversWhenAudioReturns() {
    var watch = MicrophoneAudioWatch(timeout: 2)
    watch.start(now: 10)
    let beforeTimeout = watch.check(now: 11.9)
    #expect(!beforeTimeout)
    let first = watch.check(now: 12)
    #expect(first)
    let repeatTick = watch.check(now: 15)
    #expect(!repeatTick, "one warning per stall, not one per tick")
    let recovered = watch.pcm(now: 16)
    #expect(recovered, "audio ends the warned stall")
    let again = watch.pcm(now: 16.1)
    #expect(!again, "normal audio after recovery is not another recovery")
    let early = watch.check(now: 17.9)
    #expect(!early)
    let nextStall = watch.check(now: 18.1)
    #expect(nextStall, "a new stall warns again once")
}

@Test func watchIgnoresAudioAfterStopAndTracksQuietPCMAsAudio() {
    var watch = MicrophoneAudioWatch(timeout: 2)
    watch.start(now: 0)
    let quiet = watch.pcm(now: 1)
    #expect(!quiet, "silent PCM still counts: it is a callback")
    let quietTick = watch.check(now: 2.9)
    #expect(!quietTick)
    let stalled = watch.check(now: 3.0)
    #expect(stalled)
    watch.stop()
    let stopped = watch.check(now: 10)
    #expect(!stopped)
    let late = watch.pcm(now: 10.1)
    #expect(!late, "late PCM after stop is ignored")
    watch.start(now: 20)
    let freshTick = watch.check(now: 21.9)
    #expect(!freshTick)
    let stalledAgain = watch.check(now: 22)
    #expect(stalledAgain)
}

// MARK: - Push to talk

@MainActor @Test func pushToTalkWarnsWhenNoPCMArrivesAndClearsOnRecovery() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 100
    state.audioClock = { now }

    state.startListening()
    #expect(state.listening && mic.starts == 1)
    #expect(state.overlay.model.state == .listening)

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    // Still stalled: no repeated warning.
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    // Silent PCM still counts and clears the warning back to Listening.
    mic.emit(Data(repeating: 0, count: 1920))
    #expect(state.overlay.model.state == .listening)
    now += 1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .listening)

    state.stopListening()
    #expect(!state.listening && mic.stops == 1)
    #expect(state.overlay.model.state == .thinking)
}

@MainActor @Test func shortPressStopsWithoutWarningAndLateCallbackIsIgnored() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 10
    state.audioClock = { now }

    state.startListening()
    let oldChunk = mic.onChunk
    now += 1
    state.stopListening()
    #expect(state.overlay.model.state == .idle)

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .idle, "a stopped short press never warns")

    state.startListening()
    now += 0.5
    oldChunk?(Data([0, 0]))  // late callback from the earlier capture run
    now += 1.6  // 2.1 s since the new run started, with no new-run PCM
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)
    state.stopListening()
}

@MainActor @Test func failedMicStartDoesNotLeaveTheWatchRunning() {
    let mic = FakeMic()
    mic.startError = MicFailure()
    let state = watchState(mic)
    var now: TimeInterval = 0
    state.audioClock = { now }

    state.startListening()
    #expect(!state.listening)
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == "Microphone unavailable")

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == "Microphone unavailable")
}

// MARK: - Live

@MainActor @Test func liveWarnsRecoversAndWarnsAgainOnANewStall() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 50
    state.audioClock = { now }

    state.setLive(true)
    #expect(state.live && mic.starts == 1)

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    mic.emit(Data(repeating: 0, count: 1920))
    #expect(state.overlay.model.state == .listening)

    // The stream stalls again after recovering: warn once more.
    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error)

    state.endLive(notify: false)
    #expect(!state.live && mic.stops == 1)
    #expect(state.overlay.model.state == .idle)
    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .idle, "ended Live never warns")
}

@MainActor @Test func modeChangeThatEndsLiveStopsTheWatch() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 100
    state.audioClock = { now }
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    state.ensureBrain = { _, done in done(.failed("The brain could not start.")) }

    state.setLive(true)
    #expect(state.live && mic.starts == 1)

    state.mode = .guide  // closes the session and reconnects; the brain fails
    #expect(!state.live && mic.stops == 1)

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText != AppState.noAudioWarning)
}

// MARK: - A stall that goes on (review round 2)

/// The overlay's own 4 s error reset, run through its real code path.
@MainActor
private func runOverlayErrorReset(_ state: AppState) {
    state.overlay.model.advance(pointer: .zero, now: BuddyModel.now + 5)
}

@MainActor @Test func liveStaysWarnedThroughTheOverlayResetAndThenStops() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 100
    state.audioClock = { now }
    state.setLive(true)

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    runOverlayErrorReset(state)
    #expect(state.overlay.model.state == .idle)  // the reset ran
    now += 0.25
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .error, "the warning stays while the stall goes on")
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)
    #expect(state.live && mic.stops == 0)

    now = 100 + AppState.micStopAfter - 0.1
    state.checkMicrophoneAudio()
    #expect(state.live, "not stopped before micStopAfter")

    now = 100 + AppState.micStopAfter
    state.checkMicrophoneAudio()
    #expect(!state.live && mic.stops == 1, "Live ends")
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.liveMicStopped)

    now += 30
    state.checkMicrophoneAudio()  // stopped: nothing more
    #expect(mic.stops == 1)
}

@MainActor @Test func pushToTalkStaysWarnedThroughTheOverlayResetAndThenStops() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 10
    state.audioClock = { now }
    state.startListening()

    now += 2.1
    state.checkMicrophoneAudio()
    runOverlayErrorReset(state)
    now += 0.25
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    now = 10 + AppState.micStopAfter
    state.checkMicrophoneAudio()
    #expect(!state.listening && mic.stops == 1, "push to talk stops listening")
    #expect(state.overlay.model.labelText == AppState.talkMicStopped)
}

@MainActor @Test func soundAfterTheOverlayResetShowsListeningAgain() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 50
    state.audioClock = { now }
    state.setLive(true)

    now += 2.1
    state.checkMicrophoneAudio()
    runOverlayErrorReset(state)
    #expect(state.overlay.model.state == .idle)

    mic.emit(Data(repeating: 0, count: 1920))
    #expect(state.overlay.model.state == .listening, "the mic is hearing again")
    now = 50 + AppState.micStopAfter + 1
    state.checkMicrophoneAudio()
    #expect(state.live, "sound came back: no stop")
    state.endLive(notify: false)
}

@MainActor @Test func theFirstWarningNeverAnswersAPendingConfirmation() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 0
    state.audioClock = { now }
    state.setLive(true)
    var answers: [(String, Bool)] = []
    state.overlay.model.onConfirm = { answers.append(($0, $1)) }

    // The question is already up when the stall is first noticed.
    state.overlay.model.requestConfirm(id: "c1", summary: "Send the email", countdown: 30)
    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .waiting && state.overlay.model.confirm != nil)
    #expect(answers.isEmpty, "the warning did not answer it")

    // Once the user answers (here: no) and the pill is free, the warning shows.
    state.overlay.model.answerConfirm(false)
    #expect(state.overlay.model.confirm == nil)
    state.overlay.model.set(state: .idle)
    now += 0.25
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)
    state.endLive(notify: false)
}

@MainActor @Test func aPendingConfirmationIsNeverOverriddenByTheMicState() {
    let mic = FakeMic()
    let state = watchState(mic)
    var now: TimeInterval = 0
    state.audioClock = { now }
    state.setLive(true)

    now += 2.1
    state.checkMicrophoneAudio()
    state.overlay.model.requestConfirm(id: "c1", summary: "Send the email", countdown: 30)
    #expect(state.overlay.model.state == .waiting)

    now += 0.25
    state.checkMicrophoneAudio()  // the warning does not cover the question
    #expect(state.overlay.model.state == .waiting && state.overlay.model.confirm != nil)
    mic.emit(Data(repeating: 0, count: 1920))  // nor does the recovery
    #expect(state.overlay.model.state == .waiting && state.overlay.model.confirm != nil)
    state.endLive(notify: false)
}

@MainActor
@Test func holdToTalkWaitsForReleaseAndKeepsTasksRunning() throws {
    let mic = FakeMic()
    let state = watchState(mic)
    let session = try #require(state.session)
    #expect(!state.companion.continuousListening)
    #expect(!(try JSONDecoder().decode(CompanionSettings.self, from: Data("{}".utf8))).continuousListening)
    state.talkKeyDown()
    state.talkKeyDown()
    let initial = session.connection.sentEvents
    mic.emit(PCMChunker.littleEndian(Array(repeating: 2000, count: 960)))
    for _ in 0..<60 { mic.emit(Data(count: 1920)) }
    #expect(state.listening && session.connection.sentEvents == initial)
    state.pendingText = ["queued"]
    state.talkKeyUp()
    #expect(state.pendingText.count == 1)
    #expect(!state.listening && mic.stops == 1)
    #expect(session.connection.sentEvents == initial + 1)
    #expect(!session.stopped)
    state.companion.continuousListening = true
    #expect(CompanionSettings.load(from: state.defaults).continuousListening)
    state.toggleListening()
    state.companion.continuousListening = false
    #expect(!state.listening && !session.stopped)
    #expect(state.pendingText.count == 1)
    state.stop()
    #expect(session.stopped && state.pendingText.isEmpty)
}

@MainActor
@Test func talkShortcutTogglesOnlyOnDistinctPresses() {
    let mic = FakeMic()
    let state = watchState(mic)
    state.companion.continuousListening = true
    for cycle in 1...2 {
        state.talkKeyDown()
        state.talkKeyDown()
        state.talkKeyUp()
        #expect(state.listening && mic.starts == cycle)
        state.talkKeyDown()
        state.talkKeyDown()
        state.talkKeyUp()
        #expect(!state.listening && mic.stops == cycle)
        #expect(state.session?.stopped == false)
        #expect(state.overlay.model.state == .idle)
    }
}

@MainActor
@Test func talkShortcutCancelsWhenSessionStops() throws {
    let mic = FakeMic()
    let state = watchState(mic)
    state.companion.continuousListening = true
    let session = try #require(state.session)
    state.wire(session)
    state.talkKeyDown()
    state.talkKeyUp()
    session.userStop()
    #expect(!state.listening && mic.stops == 1)
    #expect(state.overlay.model.state != .thinking)
    state.talkKeyDown()
    state.talkKeyUp()
    state.status = .off  // avoid scheduling a reconnect in this test
    session.events.disconnected("Test disconnect")
    #expect(!state.listening && mic.stops == 2)
}

@MainActor @Test func pausesSendSuccessiveRequestsWithoutClosingTheMic() throws {
    let mic = FakeMic()
    let state = watchState(mic)
    state.companion.continuousListening = true
    let connection = try #require(state.session?.connection)
    let voice = PCMChunker.littleEndian(Array(repeating: 2000, count: 960))
    let quiet = Data(count: 1920)
    state.startListening()
    let initial = connection.sentEvents
    for _ in 0..<160 { mic.emit(quiet) }
    #expect(connection.sentEvents == initial)
    #expect(connection.sentFrames == 0)
    for turn in 1...2 {
        for _ in 0..<160 { mic.emit(voice) }
        for _ in 0..<37 { mic.emit(quiet) }
        mic.emit(voice)
        for _ in 0..<37 { mic.emit(quiet) }
        #expect(connection.sentEvents == initial + turn - 1)
        mic.emit(quiet)
        #expect(connection.sentEvents == initial + turn)
        #expect(state.listening && mic.stops == 0)
    }
    for _ in 0..<200 { mic.emit(quiet) }
    state.stopListening()
    #expect(connection.sentEvents == initial + 2)
    #expect(!state.listening && mic.stops == 1)
    state.startListening()
    mic.emit(voice)
    state.stopListening()
    #expect(connection.sentEvents == initial + 3)
    #expect(state.overlay.model.state == .thinking)
}

@MainActor @Test func configuredPauseSendsOverBackgroundHumAndRearms() async throws {
    let mic = FakeMic()
    let state = watchState(mic)
    state.companion.continuousListening = true
    let connection = try #require(state.session?.connection)
    let voice = PCMChunker.littleEndian(Array(repeating: 2000, count: 960))
    let hum = PCMChunker.littleEndian(Array(repeating: 300, count: 960))
    state.startListening()
    let initial = connection.sentEvents
    state.companion.pauseSeconds = 1
    #expect(CompanionSettings.load(from: state.defaults).pauseSeconds == 1)
    for turn in 1...2 {
        if turn == 2 { state.overlay.model.set(state: .done) }
        for _ in 0..<20 { mic.emit(voice) }
        for _ in 0..<24 { mic.emit(hum) }
        #expect(connection.sentEvents == initial + turn - 1)
        mic.emit(hum)
        #expect(connection.sentEvents == initial + turn)
        let frames = connection.sentFrames
        for _ in 0..<100 { mic.emit(hum) }
        #expect(connection.sentFrames == frames)
        await withCheckedContinuation { continuation in
            DispatchQueue.main.async { continuation.resume() }
        }
        #expect(state.overlay.model.state == .thinking)
    }
    state.stopListening()
    #expect(connection.sentEvents == initial + 2)
}

@MainActor @Test func automaticLiveUsesOnlyAvailableOpenAIKeyAndRespectsExplicitChoice() {
    let state = watchState(FakeMic())
    state.keyIsSaved = { $0 == "OPENAI_API_KEY" }
    state.applyBrainSettings = {}
    #expect(state.liveProvider == LiveProviders.openAI)
    #expect(!state.keyAccountsForBrain.contains("GEMINI_API_KEY"))
    #expect(!state.recipients(includeLive: true).contains("Google"))
    state.chooseLiveProvider(LiveProviders.appDefault)
    #expect(state.liveProvider == LiveProviders.appDefault)
    #expect(state.defaults.string(forKey: "liveProvider") == LiveProviders.appDefault)
    state.chooseLiveProvider(nil)
    #expect(state.liveProvider == LiveProviders.openAI)
    #expect(state.defaults.string(forKey: "liveProvider") == nil)
    state.setLive(true)
    state.keyIsSaved = { _ in true }
    #expect(state.liveProvider == LiveProviders.openAI)
    state.setLive(false)
    #expect(state.liveProvider == LiveProviders.appDefault)
}

@MainActor @Test func liveStartupErrorSurvivesMicShutdownAndRetry() throws {
    let mic = FakeMic()
    let state = watchState(mic)
    state.setLive(true)
    let failure = try Envelope.decode(#"{"type":"live.state","id":"e1","ts":1,"data":{"on":false,"error":"ProviderError: no Gemini API key (set GEMINI_API_KEY)"}}"#)
    state.receiveLiveState(try failure.payload(LiveState.self))
    #expect(!state.live && mic.stops == 1)
    #expect(state.liveDetail != nil && state.overlay.model.state == .error)
    #expect(state.answerIsProblem && state.answer?.contains("Gemini API key") == true)
    state.setLive(true)
    #expect(state.live && state.liveDetail == "Starting")
    state.setLive(false)
}

@MainActor @Test func mutingLiveKeepsTheSessionAndTasksRunning() throws {
    let mic = FakeMic()
    let state = watchState(mic)
    let session = try #require(state.session)
    state.setLive(true)
    let initial = session.connection.sentEvents
    state.talkKeyDown()
    state.talkKeyUp()
    #expect(state.live && !state.microphoneOpen && mic.stops == 1)
    #expect(!session.stopped && session.connection.sentEvents == initial)
    state.toggleListening()
    #expect(state.live && state.microphoneOpen && mic.starts == 2)
    state.setLive(false)
    #expect(!state.live && mic.stops == 2)
}
