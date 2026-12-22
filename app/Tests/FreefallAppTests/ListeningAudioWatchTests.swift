import Foundation
@testable import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private struct MicFailure: Error {}

private final class FakeMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var startError: Error?
    /// Tail bytes emitted inside `stop()`, like `MicStreamer.stop()` flushing its chunker.
    var flushOnStop: Data?
    private(set) var starts = 0
    private(set) var stops = 0

    func start() throws {
        starts += 1
        if let startError { throw startError }
    }

    func stop() {
        stops += 1
        if let tail = flushOnStop { onChunk?(tail) }
    }

    func emit(_ data: Data = Data([0, 0])) { onChunk?(data) }
}

private final class StubRecognizer: OnDeviceRecognizer {
    private(set) var heard: [Data] = []
    func supportsOnDevice(_ locale: Locale) -> Bool { true }
    func authorize() async -> Bool { true }
    func transcribe(_ pcm: Data, locale: Locale) async throws -> String {
        heard.append(pcm)
        return "delete everything"
    }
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
    #expect(state.overlay.model.state == .thinking)

    now += 5
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.state == .thinking, "a stopped short press never warns")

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

// MARK: - Silent-mic stall cancellation

@MainActor
private func connectedWatchState(_ mic: FakeMic, recognizer: StubRecognizer? = nil)
    -> (state: AppState, sent: () -> [Envelope])
{
    let state = watchState(mic)
    var cfg = SessionConfig()
    cfg.mode = .dryRun
    cfg.inputTap = false
    cfg.captureEnabled = false
    cfg.onDeviceSpeech = recognizer
    let session = ClientSession(config: cfg, overlay: state.overlay)
    var sent: [Envelope] = []
    session.connection.sentTap = { sent.append($0) }
    state.session = session
    state.status = .connected
    return (state, { sent })
}

@MainActor @Test func pushToTalkStallWithNoAudioDoesNotSendEndAudio() {
    let mic = FakeMic()
    let (state, sent) = connectedWatchState(mic)
    var now: TimeInterval = 10
    state.audioClock = { now }

    state.startListening()
    now = 10 + AppState.micStopAfter
    state.checkMicrophoneAudio()

    #expect(!state.listening && mic.stops == 1)
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.talkMicStopped)
    #expect(sent().filter { $0.type == EventType.inputAudioEnd }.isEmpty,
            "stalled push to talk must not send input.audio.end (which triggers audio_empty)")

    // Releasing the talk shortcut afterwards is a no-op and keeps the stall error visible.
    state.stopListening()
    #expect(sent().filter { $0.type == EventType.inputAudioEnd }.isEmpty)
    #expect(state.overlay.model.labelText == AppState.talkMicStopped)
}

@MainActor @Test func midUtteranceMicStallDropsTailAndDoesNotSubmitPartialSpeech() async throws {
    let mic = FakeMic()
    mic.flushOnStop = Data([9, 9])
    let recognizer = StubRecognizer()
    let (state, sent) = connectedWatchState(mic, recognizer: recognizer)
    let session = try #require(state.session)
    var now: TimeInterval = 20
    state.audioClock = { now }

    state.startListening()
    now += 0.5
    mic.emit(Data([1, 2, 3, 4]))
    #expect(session.connection.sentFrames == 1)
    #expect(session.talkPCM == Data([1, 2, 3, 4]))

    now += 2.1
    state.checkMicrophoneAudio()
    #expect(state.overlay.model.labelText == AppState.noAudioWarning)

    now = 20.5 + AppState.micStopAfter
    state.checkMicrophoneAudio()

    #expect(!state.listening && mic.stops == 1)
    #expect(state.overlay.model.state == .error)
    #expect(state.overlay.model.labelText == AppState.talkMicStopped)
    #expect(sent().filter { $0.type == EventType.inputAudioEnd }.isEmpty,
            "mid-utterance stall must not submit 12 s-old partial audio")
    #expect(session.connection.sentFrames == 1,
            "tail flushed by mic.stop() during abort must not be sent")
    #expect(session.talkPCM.isEmpty, "aborted partial recording must not stay kept for on-device fallback")

    // Even if a stray speech_fallback error arrives, the aborted audio is never transcribed.
    session.handle(Envelope(type: EventType.error, ts: 0,
                            data: ["code": .string("audio"), "message": .string("No speech key"),
                                   "speech_fallback": .bool(true)]))
    try await Task.sleep(nanoseconds: 30_000_000)
    #expect(recognizer.heard.isEmpty)
}

@MainActor @Test func nextPushToTalkAfterSilentMicAbortWorksNormally() throws {
    let mic = FakeMic()
    mic.flushOnStop = Data([7, 8])
    let recognizer = StubRecognizer()
    let (state, sent) = connectedWatchState(mic, recognizer: recognizer)
    let session = try #require(state.session)
    var now: TimeInterval = 50
    state.audioClock = { now }

    // First attempt stalls and aborts.
    state.startListening()
    now = 50 + AppState.micStopAfter
    state.checkMicrophoneAudio()
    #expect(!state.listening && sent().filter { $0.type == EventType.inputAudioEnd }.isEmpty)

    // Next attempt succeeds normally and keeps its flushed tail.
    now += 1
    state.startListening()
    #expect(state.listening && state.overlay.model.state == .listening)
    mic.emit(Data([5, 6]))
    state.stopListening()
    #expect(!state.listening && state.overlay.model.state == .thinking)
    #expect(sent().filter { $0.type == EventType.inputAudioEnd }.count == 1)
    #expect(session.talkPCM == Data([5, 6, 7, 8]))
}

@MainActor @Test func failedMicStartStopsKeepingTalkAudio() throws {
    let mic = FakeMic()
    mic.startError = MicFailure()
    let recognizer = StubRecognizer()
    let (state, sent) = connectedWatchState(mic, recognizer: recognizer)
    let session = try #require(state.session)

    state.startListening()
    #expect(!state.listening)
    #expect(sent().filter { $0.type == EventType.inputAudioEnd }.isEmpty)
    // Subsequent audio (for example from Live) must not accumulate into talkPCM.
    session.sendAudio(Data([1, 2, 3, 4]), seq: 1)
    #expect(session.talkPCM.isEmpty)
}
