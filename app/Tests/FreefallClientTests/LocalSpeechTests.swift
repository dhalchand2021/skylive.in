import Foundation
import Testing
@testable import FreefallClient

/// The custom local voice engine (#1598): an OpenAI-style /v1/audio/speech
/// reachable only on loopback — replies never leave this Mac, no key is sent.
@Suite struct LocalSpeechTests {
    @Test func loopbackEndpointsAreAccepted() {
        for raw in [
            "http://127.0.0.1:8080/v1", "https://127.0.0.1:8080/v1",
            "http://localhost:3000", "http://[::1]:8080/v1",
        ] {
            #expect(LocalSpeech.Server(raw) != nil)
        }
    }

    @Test func nonLoopbackAndCredentialedEndpointsAreRefused() {
        for raw in [
            "https://api.openai.com/v1", "http://192.168.1.5:8080/v1", "http://0.0.0.0:8080/v1",
            "http://user:pass@127.0.0.1:8080/v1", "ftp://127.0.0.1/x", "not a url", "",
        ] {
            #expect(LocalSpeech.Server(raw) == nil)
        }
    }

    @Test func requestPostsToAudioSpeechWithNoKey() throws {
        let server = try #require(LocalSpeech.Server("http://127.0.0.1:8080/v1"))
        let speech = LocalSpeech(server: server, model: "caramel-2", voice: "sarah")
        let r = speech.request(for: "hello")
        #expect(r.url?.absoluteString == "http://127.0.0.1:8080/v1/audio/speech")
        #expect(r.httpMethod == "POST")
        #expect(r.value(forHTTPHeaderField: "Authorization") == nil)
        let body = try JSONSerialization.jsonObject(with: #require(r.httpBody)) as? [String: Any]
        #expect(body?["model"] as? String == "caramel-2")
        #expect(body?["input"] as? String == "hello")
        #expect(body?["voice"] as? String == "sarah")
        #expect(body?["response_format"] as? String == "pcm")
        #expect(speech.name == "local")
    }

    @Test func makeUsesTheLocalEngineOnlyForALoopbackServer() {
        let good = SpeechSettings(enabled: true, engine: .local, localURL: "http://127.0.0.1:8080/v1",
                                  localModel: "m")
        #expect(Speech.make(good) { nil }?.name == "local")
        let bad = SpeechSettings(enabled: true, engine: .local, localURL: "https://api.openai.com/v1",
                                 localModel: "m")
        #expect(Speech.make(bad) { nil }?.name == "system")  // refused: on-device voice instead
    }

    @Test func localSpeechStreamsPcmThroughTheSharedWorker() async throws {
        let server = try #require(LocalSpeech.Server("http://127.0.0.1:9000/v1"))
        let sink = FakeSink()
        let speech = LocalSpeech(server: server, model: "m", voice: "v", sink: sink,
                                 fetch: { _ in AsyncThrowingStream { $0.yield(Data(repeating: 1, count: 100)); $0.finish() } })
        speech.speak("hi")
        try await Task.sleep(nanoseconds: 200_000_000)
        #expect(!sink.chunks.isEmpty)
    }
}
