import Foundation
import FreefallClient
@testable import FreefallCore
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

@MainActor @Test func theChatGPTPlanAndCloudTranscriptionHaveSeparateRequirements() throws {
    let (s, recorded) = readinessState(.init(screenRecording: true, accessibility: true, microphone: .allowed))
    s.session = nil
    s.status = .off
    s.provider = ChatGPTPlan.providerName
    s.speechModel = ""
    s.voiceLocal = false
    s.autoStartBrain = true
    #expect(s.cloudTranscriptionHint?.contains("OpenAI API") == true)
    var lookups = 0
    s.keyIsSaved = { _ in
        lookups += 1
        return false
    }
    s.status = .connecting
    #expect(s.cloudTranscriptionHint == "Checking cloud transcription settings…")
    #expect(lookups == 0)
    s.status = .off
    s.keyIsSaved = { $0 == "OPENAI_API_KEY" }
    #expect(s.cloudTranscriptionHint == nil)
    s.keyIsSaved = { _ in false }
    s.voiceLocal = true
    #expect(s.cloudTranscriptionHint == nil)
    s.voiceLocal = false
    s.speechModel = LocalSpeechModel.defaultID
    #expect(s.cloudTranscriptionHint == nil)
    s.speechModel = ""
    s.provider = "DeepSeek"
    #expect(s.cloudTranscriptionHint == nil)
    s.provider = ChatGPTPlan.providerName
    s.firstLook = true
    #expect(s.cloudTranscriptionHint == nil)
    s.firstLook = false
    s.autoStartBrain = false
    #expect(s.cloudTranscriptionHint == nil)

    let client = ClientSession(config: SessionConfig())
    s.session = client
    s.brainIsRunning = { false }
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    s.wire(client)
    client.events.connected(SessionCreated(session: "a", stt: "off", voice_local: false))
    #expect(s.cloudTranscriptionHint != nil)
    #expect(s.cloudTranscriptionHint?.contains("OpenAI API") == false)
    let status = try #require(recorded().last)
    #expect(status.problems == ["cloud-speech-off"])
    #expect(status.modelKey == "not-needed")
    #expect(s.checkReadiness(for: .typed) == nil)

    s.brainIsRunning = { true }
    #expect(s.cloudTranscriptionHint?.contains("OpenAI API") == true)
    s.keyIsSaved = { _ in true }
    #expect(s.cloudTranscriptionHint?.contains("OpenAI API") == false)
    s.keyIsSaved = { _ in false }
    client.events.connected(SessionCreated(session: "b", stt: "whisper-local", voice_local: true))
    #expect(s.cloudTranscriptionHint == nil)
    #expect(recorded().last?.problems.isEmpty == true)
    client.events.connected(SessionCreated(session: "c", stt: "openai:gpt-4o-mini-transcribe", voice_local: false))
    #expect(s.cloudTranscriptionHint == nil)
}
