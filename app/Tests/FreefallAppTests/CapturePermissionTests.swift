import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

private final class CapturePermissionMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var finalChunk: Data?
    private(set) var starts = 0
    private(set) var stops = 0
    func start() throws { starts += 1 }
    func stop() {
        stops += 1
        if let finalChunk { onChunk?(finalChunk) }
    }
}

private final class CapturePermissionRecognizer: OnDeviceRecognizer {
    func supportsOnDevice(_ locale: Locale) -> Bool { true }
    func authorize() async -> Bool { true }
    func transcribe(_ pcm: Data, locale: Locale) async throws -> String { "Do not submit this recording" }
}

private actor PendingCapturePermissionRecognizer: OnDeviceRecognizer {
    private var result: CheckedContinuation<String, Never>?
    private var started: CheckedContinuation<Void, Never>?
    nonisolated func supportsOnDevice(_ locale: Locale) -> Bool { true }
    func authorize() async -> Bool { true }
    func transcribe(_ pcm: Data, locale: Locale) async throws -> String {
        await withCheckedContinuation {
            result = $0
            started?.resume()
            started = nil
        }
    }

    func waitUntilStarted() async {
        if result != nil { return }
        await withCheckedContinuation { started = $0 }
    }

    func finish() {
        result?.resume(returning: "Do not submit this recording")
        result = nil
    }
}

/// Drive the real local capture-failure callback into the app. No capture,
/// permission dialog, microphone, socket or brain process is started.
@MainActor
@Suite struct CapturePermissionTests {
    func session(_ state: AppState, recognizer: OnDeviceRecognizer? = nil) -> (ClientSession, ScreenCapturer) {
        var config = SessionConfig()
        config.captureMode = .screen
        config.mode = .dryRun
        config.inputTap = false
        config.onDeviceSpeech = recognizer
        let session = ClientSession(config: config)
        let source = ScreenCapturer(options: session.configCapture(), clock: session.clock) { _ in }
        session.capturer = source
        session.capturing = true
        state.session = session
        state.wire(session)
        return (session, source)
    }

    func denied(_ session: ClientSession, _ source: ScreenCapturer) {
        session.captureStartFailed(source, error: NSError(domain: "com.apple.ScreenCaptureKit.SCStreamErrorDomain", code: -3801),
                                   permitted: false)
    }

    @Test(arguments: [false, true])
    func missingPermissionStopsTheSessionWithoutAutomaticRetry(connected: Bool) {
        let state = onboardingState()
        var retries = 0
        state.scheduleReconnect = { _, _ in retries += 1 }
        state.status = connected ? .connected : .connecting
        state.pendingText = ["Do not replay this request"]
        state.insertPending = true
        let (session, source) = session(state)

        denied(session, source)

        #expect(session.stopped && source.stopped)
        #expect(state.session == nil && state.pendingText.isEmpty)
        #expect(!state.insertPending)
        #expect(state.status == .unreachable(state.brainNote ?? ""))
        #expect(state.brainNote?.contains("Screen Recording") == true)
        #expect(state.brainNote?.contains("quit and reopen") == true)
        #expect(state.answer == state.brainNote && state.answerIsProblem)
        #expect(retries == 0 && state.reconnectAttempt == 0)
        // A reply already queued by the socket cannot make this session ready.
        session.events.connected(SessionCreated(session: "late"))
        #expect(state.session == nil && state.status != .connected)
    }

    @Test func cancelsAnOutstandingReconnectAndDoesNotReplayPendingText() {
        let state = onboardingState()
        state.status = .connected
        var retry: DispatchWorkItem?
        state.scheduleReconnect = { _, work in retry = work }
        state.recover(after: "A prior connection was lost")
        state.pendingText = ["Do not replay this request"]
        let (session, source) = session(state)
        denied(session, source)

        #expect(retry?.isCancelled == true)
        #expect(state.reconnectAttempt == 0)
        // Explicit Retry opens a new session without retaining the old request.
        var starts = 0
        state.autoStartBrain = true
        state.ensureBrain = { _, _ in starts += 1 }
        retry?.perform()
        #expect(starts == 0)
        state.connect()
        #expect(starts == 1 && state.status == .connecting)
        #expect(state.pendingText.isEmpty)
    }

    @Test func anOldSessionsPermissionFailureCannotStopItsReplacement() {
        let state = onboardingState()
        let (old, source) = session(state)
        let (current, _) = session(state)
        state.status = .connected
        denied(old, source)
        #expect(state.session === current && !current.stopped)
        #expect(state.status == .connected && state.brainNote == nil)
    }

    private func listeningState(_ mic: CapturePermissionMic) -> AppState {
        let state = onboardingState(mic: mic)
        state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: true)))
        state.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
        state.recordReadiness = { _ in }
        state.startAudioWatch = { _ in { } }
        return state
    }

    @Test func permissionFailureEndsLiveAndStopsTheMicrophone() throws {
        let mic = CapturePermissionMic()
        let state = listeningState(mic)
        let (session, source) = session(state)
        state.status = .connected
        state.setLive(true)
        try #require(state.live && !state.listening && mic.starts == 1 && mic.stops == 0)
        let lateChunk = mic.onChunk
        let frames = session.connection.sentFrames

        denied(session, source)

        #expect(!state.live && !state.listening && mic.stops == 1)
        #expect(state.session == nil && session.stopped)
        lateChunk?(Data([1, 0]))
        #expect(session.connection.sentFrames == frames)
    }

    @Test func permissionFailureDiscardsPushToTalkWithoutSubmitting() throws {
        let mic = CapturePermissionMic()
        let state = listeningState(mic)
        let (session, source) = session(state, recognizer: CapturePermissionRecognizer())
        state.status = .connected
        state.startListening()
        try #require(state.listening && !state.live && mic.starts == 1 && mic.stops == 0)
        let pcm = PCMChunker.littleEndian([100, -100, 200, 50])
        mic.onChunk?(pcm)
        mic.finalChunk = PCMChunker.littleEndian([25])
        try #require(session.talkPCM == pcm)
        let lateChunk = mic.onChunk
        let frames = session.connection.sentFrames
        var sent: [Envelope] = []
        session.connection.sentTap = { sent.append($0) }

        denied(session, source)

        #expect(!state.listening && !state.live && mic.stops == 1)
        #expect(state.session == nil && session.stopped)
        #expect(session.talkPCM.isEmpty, "permission failure discards the local fallback recording")
        #expect(!sent.contains { $0.type == EventType.inputAudioEnd || $0.type == EventType.inputTextAppend })
        state.stopListening()  // releasing the shortcut after cancellation submits nothing
        lateChunk?(pcm)
        #expect(mic.stops == 1 && session.connection.sentFrames == frames)
        #expect(session.talkPCM.isEmpty)
        #expect(!sent.contains { $0.type == EventType.inputAudioEnd || $0.type == EventType.inputTextAppend })
    }

    @Test func releasingPushToTalkStillSubmitsTheRecordingOnce() {
        let mic = CapturePermissionMic()
        let state = listeningState(mic)
        let (session, _) = session(state, recognizer: CapturePermissionRecognizer())
        state.status = .connected
        state.startListening()
        let pcm = PCMChunker.littleEndian([100, -100])
        mic.onChunk?(pcm)
        let tail = PCMChunker.littleEndian([50])
        mic.finalChunk = tail
        var sent: [Envelope] = []
        session.connection.sentTap = { sent.append($0) }

        state.stopListening()
        state.stopListening()

        #expect(!state.listening && mic.starts == 1 && mic.stops == 1)
        #expect(sent.filter { $0.type == EventType.inputAudioEnd }.count == 1)
        #expect(session.talkPCM == pcm + tail, "normal submission keeps the flushed tail for the on-device fallback")
        session.close()
    }

    @Test(.timeLimit(.minutes(1)))
    func permissionFailureCannotSubmitAnOnDeviceTranscriptionAlreadyInFlight() async throws {
        let mic = CapturePermissionMic()
        let state = listeningState(mic)
        let recognizer = PendingCapturePermissionRecognizer()
        let (session, source) = session(state, recognizer: recognizer)
        state.status = .connected
        state.startListening()
        mic.onChunk?(PCMChunker.littleEndian([100, -100]))
        try #require(state.listening && !session.talkPCM.isEmpty)
        let error = try Envelope(type: EventType.error, ts: 0, data: [
            "code": .string("audio"), "message": .string("Use the local fallback"), "speech_fallback": .bool(true),
        ]).payload(ErrorEvent.self)
        var sent: [Envelope] = []
        session.connection.sentTap = { sent.append($0) }
        let pending = Task { await session.transcribeOnDevice(session.talk.take(), after: error) }
        await recognizer.waitUntilStarted()

        denied(session, source)
        await recognizer.finish()
        await pending.value

        #expect(state.session == nil && session.stopped)
        #expect(mic.stops == 1 && !state.listening)
        #expect(!sent.contains { $0.type == EventType.inputAudioEnd || $0.type == EventType.inputTextAppend })
    }

    @Test func privateWindowRefusalKeepsTheSessionForItsExistingRetry() {
        let state = onboardingState()
        var config = SessionConfig()
        config.captureMode = .app
        config.targetApp = "CaptureTestTarget"
        let session = ClientSession(config: config)
        let source = ScreenCapturer(options: session.configCapture(), clock: session.clock) { _ in }
        session.capturer = source
        session.capturing = true
        state.session = session
        state.wire(session)
        state.status = .connected

        session.captureStartFailed(source, error: NSError(domain: "Freefall", code: 2), permitted: true)

        #expect(state.session === session && !session.stopped && !source.stopped)
        #expect(state.status == .connected && !session.capturing)
        #expect(state.brainNote == nil)
    }
}
