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

    func session(_ r: FakeRecognizer?) -> (ClientSession, () -> [Envelope], () -> [ErrorEvent]) {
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

    @Test func fallbackDoesNotUseTheRejectedRecording() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8]), seq: 3)  // B
        s.endAudio()
        s.handle(Envelope(type: EventType.error, ts: 0, data: [
            "code": .string("audio_busy"), "message": .string("Still transcribing, try again"),
        ]))
        audioError(s, fallback: true)  // A
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([100, -100, 200, 50])])
    }

    @Test func aFallbackWhileTheNextTalkIsStillHeldGetsItsOwnRecording() async throws {
        let r = FakeRecognizer()
        let (s, _, errors) = session(r)
        talk(s)  // A
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8]), seq: 3)  // B, key still held
        audioError(s, fallback: true)  // A fails before B is released
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([100, -100, 200, 50])])
        s.sendAudio(PCMChunker.littleEndian([9]), seq: 4)
        s.endAudio()
        audioError(s, fallback: true)  // B
        try await waitFor { r.heard.count == 2 }
        #expect(r.heard == [PCMChunker.littleEndian([100, -100, 200, 50]), PCMChunker.littleEndian([7, 8, 9])])
        #expect(errors().isEmpty)
    }

    @Test func aTaskEndingWhileTheNextTranscriptionIsPendingLosesNoFallback() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A transcribes and starts a task
        s.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": .number(1), "state": .string("active"),
                                                                    "title": .string("open safari")]))
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string("Thinking")]))
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8]), seq: 3)  // B, released while A runs
        s.endAudio()
        // A finishes before B's transcription is answered.
        s.handle(Envelope(type: EventType.taskUpdated, ts: 1, data: ["task_id": .number(1), "state": .string("done"),
                                                                   "title": .string("open safari")]))
        s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": .string("Listening")]))
        audioError(s, fallback: true)  // B
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([7, 8])])
    }

    @Test func aRecordingTheBrainAnsweredIsNotOfferedToALaterFallback() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A
        audioError(s, fallback: nil)  // A was answered (no speech heard, no fallback offered)
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8]), seq: 3)  // B
        s.endAudio()
        audioError(s, fallback: true)  // B
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([7, 8])])
    }

    @Test func aStopDropsTheRecordingWhoseTranscriptionWasPending() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A, transcription still pending on the server
        s.userStop()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": .string("Paused")]))
        s.resumeInput()
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8, 9]), seq: 3)  // C
        s.endAudio()
        audioError(s, fallback: true)  // C
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([7, 8, 9])])
    }

    @Test func aLatePausedAfterANewTalkBeganKeepsTheNewRecording() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A, transcription still pending on the server
        s.userStop()
        s.resumeInput()
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8]), seq: 3)  // C begins before the Paused acknowledgement
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": .string("Paused")]))
        s.sendAudio(PCMChunker.littleEndian([9]), seq: 4)
        s.endAudio()
        audioError(s, fallback: true)  // C
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([7, 8, 9])])
    }

    @Test func aLatePausedAfterTheNewTalkEndedKeepsTheNewRecording() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A, transcription still pending on the server
        s.userInput(.killAll)  // Esc twice
        s.resumeInput()
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8, 9]), seq: 3)  // C, released before Paused arrives
        s.endAudio()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": .string("Paused")]))
        audioError(s, fallback: true)  // C
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([7, 8, 9])])
    }

    @Test func anActiveTaskRetiresAStopAcknowledgementThatNeverCame() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        talk(s)  // A
        s.userStop()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string("Paused")]))
        // A second Stop while the brain is still Paused: no Paused label comes.
        s.resumeInput()
        talk(s)
        s.userStop()
        s.resumeInput()
        // An ordinary task runs and ends.
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": .string("Thinking")]))
        s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": .string("Listening")]))
        // B is transcribed as the spoken word "stop": the brain sends a fresh Paused.
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([4, 4]), seq: 5)
        s.endAudio()
        s.handle(Envelope(type: EventType.labelUpdated, ts: 3, data: ["label": .string("Paused")]))
        // C asks for the fallback: it is C that must be transcribed, not B.
        s.beginTalk()
        s.sendAudio(PCMChunker.littleEndian([7, 8, 9]), seq: 6)
        s.endAudio()
        audioError(s, fallback: true)
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [PCMChunker.littleEndian([7, 8, 9])])
    }

    @Test func whenAppleCannotHearItTheBrainsMessageShows() async throws {
        let (s, sent, errors) = session(FakeRecognizer(result: .failure(OnDeviceSpeechError.nothingHeard)))
        talk(s)
        audioError(s, fallback: true)
        try await waitFor { !errors().isEmpty }
        #expect(errors().map(\.message) == ["No key for OpenAI speech. See Settings."])
        #expect(!sent().contains { $0.type == EventType.inputTextAppend })
    }

    @Test func aHeldTalkWithTheSamplesOfTheAnsweredOneKeepsAllItsAudio() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        let a = PCMChunker.littleEndian([100, -100, 200, 50])
        talk(s)  // A: the samples below
        // B starts with the same samples as A while its key is still held.
        s.beginTalk()
        s.sendAudio(a, seq: 3)
        audioError(s, fallback: true)  // A fails while B is still held
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [a])
        // B keeps its own live samples after A's fallback took A.
        s.endAudio()
        audioError(s, fallback: true)  // B
        try await waitFor { r.heard.count == 2 }
        #expect(r.heard == [a, a])
    }

    @Test func aHeldTalkWithTheSamplesOfASettledOneKeepsAllItsAudio() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        let a = PCMChunker.littleEndian([100, -100, 200, 50])
        talk(s)  // A
        // B starts with the same samples as A and is still held when A's transcription succeeds.
        s.beginTalk()
        s.sendAudio(a, seq: 3)
        s.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": .number(1), "state": .string("active"),
                                                                      "title": .string("open safari")]))
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string("Thinking")]))
        s.endAudio()  // B is released after A's events
        audioError(s, fallback: true)  // B's transcription asks for the fallback
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [a])
    }

    @Test func aQueuedTalkIsSettledOnlyOnceByTheActiveTaskAndTheThinkingLabel() async throws {
        let r = FakeRecognizer()
        let (s, _, _) = session(r)
        let b = PCMChunker.littleEndian([7, 8, 9])
        talk(s)  // A
        s.beginTalk()
        s.sendAudio(b, seq: 3)
        s.endAudio()  // B is already queued when A's events arrive
        s.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": .number(1), "state": .string("active"),
                                                                      "title": .string("open safari")]))
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string("Thinking")]))
        audioError(s, fallback: true)  // B's transcription asks for the fallback
        try await waitFor { !r.heard.isEmpty }
        #expect(r.heard == [b])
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
}
