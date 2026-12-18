import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Push to talk always has a path that works: when the brain's speech paths
/// fail, Apple's on-device speech transcribes the app's own copy. A fake
/// recognizer stands in for Apple's; no microphone, no window, no network.
final class FakeRecognizer: OnDeviceRecognizer {
    var onDevice: Bool
    var allowed: Bool
    var result: Result<String, Error>
    var heard: [Data] = []

    init(onDevice: Bool = true, allowed: Bool = true, result: Result<String, Error> = .success("open safari")) {
        self.onDevice = onDevice
        self.allowed = allowed
        self.result = result
    }

    func supportsOnDevice(_ locale: Locale) -> Bool { onDevice }
    func authorize() async -> Bool { allowed }
    func transcribe(_ pcm: Data, locale: Locale) async throws -> String {
        heard.append(pcm)
        return try result.get()
    }
}

final class GatedRecognizer: OnDeviceRecognizer, @unchecked Sendable {
    private let lock = NSLock()
    private let holdAuthorize: Bool
    private var authPending: [CheckedContinuation<Bool, Never>] = []
    private var transcribePending: [Int: CheckedContinuation<String, Error>] = [:]
    private var _heard: [Data] = []

    init(holdAuthorize: Bool = false) {
        self.holdAuthorize = holdAuthorize
    }

    var heard: [Data] { lock.withLock { _heard } }
    var hasPendingAuthorize: Bool { lock.withLock { !authPending.isEmpty } }

    func hasPendingTranscribe(_ index: Int) -> Bool {
        lock.withLock { transcribePending[index] != nil }
    }

    func supportsOnDevice(_ locale: Locale) -> Bool { true }

    func authorize() async -> Bool {
        guard holdAuthorize else { return true }
        return await withCheckedContinuation { c in
            lock.withLock { authPending.append(c) }
        }
    }

    func transcribe(_ pcm: Data, locale: Locale) async throws -> String {
        try await withCheckedThrowingContinuation { c in
            lock.withLock {
                let index = _heard.count
                _heard.append(pcm)
                transcribePending[index] = c
            }
        }
    }

    func resumeAuthorize(_ allowed: Bool) {
        let c = lock.withLock { authPending.isEmpty ? nil : authPending.removeFirst() }
        c?.resume(returning: allowed)
    }

    func resumeTranscribe(_ index: Int, with result: Result<String, Error>) {
        let c = lock.withLock { transcribePending.removeValue(forKey: index) }
        c?.resume(with: result)
    }
}

@MainActor @Suite struct OnDeviceSpeechTests {
    @Test func theOrderIsConfiguredThenDownloadedThenAppleThenSetUp() {
        #expect(SpeechFallback.order == [.configured, .downloadedLocal, .appleOnDevice, .setUp])
    }

    @Test func appleIsChosenOnlyWhenTheBrainAskedAndItRunsOnDevice() async {
        let en = Locale(identifier: "en-US")
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: FakeRecognizer(), locale: en, hasAudio: true)
            == .appleOnDevice)
        #expect(await SpeechFallback.choose(brainAsked: false, recognizer: FakeRecognizer(), locale: en, hasAudio: true)
            == .setUp)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: nil, locale: en, hasAudio: true) == .setUp)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: FakeRecognizer(), locale: en, hasAudio: false)
            == .setUp)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: FakeRecognizer(allowed: false), locale: en,
                                            hasAudio: true) == .setUp)
    }

    @Test func aLanguageWithoutOnDeviceRecognitionNeverGoesToAServer() async {
        let r = FakeRecognizer(onDevice: false)
        #expect(await SpeechFallback.choose(brainAsked: true, recognizer: r, locale: Locale(identifier: "xx"),
                                            hasAudio: true) == .setUp)
        #expect(r.heard.isEmpty)
    }

    @Test func theRealRequestIsAlwaysOnDevice() {
        let request = AppleOnDeviceSpeech.request()
        #expect(request.requiresOnDeviceRecognition)
        #expect(!request.shouldReportPartialResults)
    }

    @Test func pushToTalkPCMBecomesA24kMonoBuffer() throws {
        let pcm = PCMChunker.littleEndian([1, -2, 300])
        let b = try #require(AppleOnDeviceSpeech.buffer(pcm))
        #expect(b.format.sampleRate == 24_000 && b.format.channelCount == 1)
        #expect(b.frameLength == 3)
        let s = try #require(b.int16ChannelData?[0])
        #expect([s[0], s[1], s[2]] == [1, -2, 300])
        #expect(AppleOnDeviceSpeech.buffer(Data()) == nil)
    }

    @Test func theLocaleIsTheVoiceLanguageElseTheMacs() {
        #expect(SpeechFallback.locale(voiceLanguage: "fr").identifier == "fr")
        #expect(SpeechFallback.locale(voiceLanguage: "") == Locale.current)
    }

    // MARK: - Through the session

    func session(_ r: OnDeviceRecognizer?) -> (ClientSession, () -> [Envelope], () -> [ErrorEvent]) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.inputTap = false
        cfg.captureEnabled = false
        cfg.onDeviceSpeech = r
        let s = ClientSession(config: cfg, overlay: OverlayController())
        var sent: [Envelope] = []
        var errors: [ErrorEvent] = []
        s.connection.sentTap = { sent.append($0) }
        s.events.error = { errors.append($0) }
        return (s, { sent }, { errors })
    }

    func audioError(_ s: ClientSession, fallback: Bool?) {
        var data: JSONValue = ["code": .string("audio"), "message": .string("No key for OpenAI speech. See Settings.")]
        if let fallback { data = ["code": .string("audio"), "message": data["message"]!, "speech_fallback": .bool(fallback)] }
        s.handle(Envelope(type: EventType.error, ts: 0, data: data))
    }

    func talk(_ s: ClientSession) {
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([100, -100, 200]), seq: 1)
        s.sendAudio(PCMChunker.littleEndian([50]), seq: 2)
        s.endAudio()
    }

    func waitFor(_ done: () -> Bool) async throws {
        for _ in 0..<200 where !done() { try await Task.sleep(nanoseconds: 5_000_000) }
    }

    func drainTasks() async throws {
        for _ in 0..<5 {
            await Task.yield()
            try await Task.sleep(nanoseconds: 10_000_000)
        }
    }

    @Test func aRecordingTheBrainCouldNotTranscribeIsSentAsTextFromAppleOnDevice() async throws {
        let r = FakeRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { sent().contains { $0.type == EventType.inputTextAppend } }
        let text = try #require(sent().last { $0.type == EventType.inputTextAppend })
        #expect(text.data["text"]?.string == "open safari")
        #expect(text.data["spoken"]?.bool == true)  // handled as speech: a stop word stops
        #expect(r.heard == [PCMChunker.littleEndian([100, -100, 200, 50])])  // the whole recording, once
        #expect(errors().isEmpty)
        #expect(s.talkPCM.isEmpty)  // not kept after use
    }

    @Test func whenAppleCannotHearItTheBrainsMessageShows() async throws {
        let (s, sent, errors) = session(FakeRecognizer(result: .failure(OnDeviceSpeechError.nothingHeard)))
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { !errors().isEmpty }
        #expect(errors().map(\.message) == ["No key for OpenAI speech. See Settings."])
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
    }

    @Test func withoutTheBrainsFlagNothingIsTranscribedHere() {
        let r = FakeRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: nil)
        #expect(errors().count == 1 && r.heard.isEmpty)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
    }

    @Test func aClientWithoutTheRecognizerKeepsNoAudio() {
        let (s, _, errors) = session(nil)
        talk(s)
        #expect(s.talkPCM.isEmpty)
        audioError(s, fallback: true)
        #expect(errors().count == 1)
    }

    @Test func eachPushToTalkStartsAFreshCopy() {
        let (s, _, _) = session(FakeRecognizer())
        talk(s)
        s.beginTalk()
        #expect(s.talkPCM.isEmpty)
        s.sendAudio(PCMChunker.littleEndian([7]), seq: 3)
        #expect(s.talkPCM == PCMChunker.littleEndian([7]))
        s.endAudio()
        s.sendAudio(PCMChunker.littleEndian([8]), seq: 4)  // after release (Live streams this way): not kept
        #expect(s.talkPCM == PCMChunker.littleEndian([7]))
    }

    @Test func lateTranscriptAfterUserStopIsIgnored() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        #expect(r.hasPendingTranscribe(0))
        s.userStop()
        r.resumeTranscribe(0, with: .success("open safari"))
        try await drainTasks()
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
        #expect(!s.saidOnDeviceNotice)
        #expect(s.overlay?.model.bubble == nil)
    }

    @Test func lateFailureAfterUserStopDoesNotReportError() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        #expect(r.hasPendingTranscribe(0))
        s.userStop()
        r.resumeTranscribe(0, with: .failure(OnDeviceSpeechError.nothingHeard))
        try await drainTasks()
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
        #expect(!s.saidOnDeviceNotice)
        #expect(s.overlay?.model.state != .error)
    }

    @Test func lateTranscriptAfterDoubleEscapeKeepsPausedOverlay() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        #expect(r.hasPendingTranscribe(0))
        s.userInput(.killAll)
        r.resumeTranscribe(0, with: .success("open safari"))
        try await drainTasks()
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
        #expect(s.overlay?.model.state == .paused)
    }

    @Test func newRecordingAfterStopSendsWhileEarlierLateTranscriptIsIgnored() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        #expect(r.hasPendingTranscribe(0))
        s.userStop()
        s.resumeInput()
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(1) }
        #expect(r.hasPendingTranscribe(1))
        r.resumeTranscribe(1, with: .success("open notes"))
        try await waitFor { sent().contains { $0.type == EventType.inputTextAppend } }
        r.resumeTranscribe(0, with: .success("open safari"))
        try await drainTasks()
        let appended = sent().filter { $0.type == EventType.inputTextAppend }
        #expect(appended.count == 1)
        #expect(appended.first?.data["text"]?.string == "open notes")
        #expect(appended.first?.data["spoken"]?.bool == true)
        #expect(errors().isEmpty)
    }

    @Test func userStopDuringAuthorizeSkipsTranscribe() async throws {
        let r = GatedRecognizer(holdAuthorize: true)
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingAuthorize }
        #expect(r.hasPendingAuthorize)
        s.userStop()
        r.resumeAuthorize(true)
        try await drainTasks()
        #expect(r.heard.isEmpty)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
    }

    @Test func lateTranscriptAfterCloseIsIgnored() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        #expect(r.hasPendingTranscribe(0))
        s.close()
        r.resumeTranscribe(0, with: .success("open safari"))
        try await drainTasks()
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
    }

    @Test func audioFallbackErrorArrivingAfterStopDoesNotTranscribeOrError() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        s.userStop()
        audioError(s, fallback: true)
        try await drainTasks()
        #expect(r.heard.isEmpty)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
        #expect(s.talkPCM.isEmpty)
    }

    @Test func audioFallbackErrorWithEmptyPCMAfterStopDoesNotError() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        s.userStop()
        #expect(s.talkPCM.isEmpty)
        audioError(s, fallback: true)
        try await drainTasks()
        #expect(r.heard.isEmpty)
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(s.stopped)
        #expect(errors().isEmpty)
    }

    @Test func newPushToTalkInvalidatesInFlightTranscript() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        #expect(r.hasPendingTranscribe(0))
        s.beginTalk()
        r.resumeTranscribe(0, with: .success("open safari"))
        try await drainTasks()
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(errors().isEmpty)
        #expect(!s.saidOnDeviceNotice)
    }

    @Test func pausedLabelCancelsInFlightTranscript() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string("Paused")]))
        r.resumeTranscribe(0, with: .success("open safari"))
        try await drainTasks()
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
        #expect(errors().isEmpty)
    }

    @Test func listeningLabelDoesNotCancelInFlightTranscript() async throws {
        let r = GatedRecognizer()
        let (s, sent, errors) = session(r)
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { r.hasPendingTranscribe(0) }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string("Listening")]))
        r.resumeTranscribe(0, with: .success("open safari"))
        try await waitFor { sent().contains { $0.type == EventType.inputTextAppend } }
        #expect(sent().last { $0.type == EventType.inputTextAppend }?.data["text"]?.string == "open safari")
        #expect(errors().isEmpty)
    }
}
