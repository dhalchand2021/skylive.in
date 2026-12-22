import Foundation
import Testing
@testable import FreefallClient

struct VoiceboxTests {
    let profiles = Data(#"[{"id":"abc","name":"Example","language":"en","default_engine":"kokoro"}]"#.utf8)

    @Test func localProfileAndHistoryFreeRequest() async throws {
        let wav = Data("RIFF0000WAVE".utf8)
        let result = try await VoiceboxAPI.render("abc", "Sample") { request in
            #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
            if request.httpMethod == "GET" {
                #expect(request.url?.absoluteString == "http://127.0.0.1:17493/profiles")
                return profiles
            }
            #expect(request.httpMethod == "POST")
            #expect(request.url?.absoluteString == "http://127.0.0.1:17493/generate/stream")
            let body = try #require(request.httpBody)
            let fields = try #require(JSONSerialization.jsonObject(with: body) as? [String: Any])
            #expect(fields["engine"] as? String == "kokoro")
            #expect(fields["profile_id"] as? String == "abc")
            #expect(fields["text"] as? String == "Sample")
            #expect(fields["language"] as? String == "en")
            return wav
        }
        #expect(result == wav)
    }

    @Test func missingProfileNeverPostsText() async {
        await #expect(throws: URLError.self) {
            _ = try await VoiceboxAPI.render("deleted", "Sample") { request in
                #expect(request.httpMethod == "GET")
                return profiles
            }
        }
    }

    @Test func rejectsNonAudio() async {
        await #expect(throws: URLError.self) {
            _ = try await VoiceboxAPI.render("abc", "Sample") { _ in profiles }
        }
    }

    @MainActor @Test func optInWithoutCloudKey() {
        var s = SpeechSettings(engine: .voicebox, voice: "abc")
        #expect(Speech.make(s, openAIKey: { nil }) == nil)
        s.enabled = true
        let engine = Speech.make(s) { Issue.record("Unexpected cloud key access"); return nil }
        #expect(engine?.name == "voicebox")
    }

    @MainActor @Test func queueAndFallback() async throws {
        let fallback = FakeSpeech()
        var played: [String] = []
        let speaker = VoiceboxSpeech(fallback: fallback, render: { line in
            if line == "offline" { throw URLError(.cannotConnectToHost) }
            return Data(line.utf8)
        }, play: { played.append(String(decoding: $0, as: UTF8.self)) })
        for text in ["one", " ", "two", "offline"] { speaker.speak(text) }
        for _ in 0..<200 where fallback.spoken.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        #expect(played == ["one", "two"])
        #expect(fallback.spoken == ["offline"])
    }

    @MainActor @Test func cancellationDropsPendingReplies() async throws {
        let fallback = FakeSpeech()
        var played: [String] = []
        let speaker = VoiceboxSpeech(fallback: fallback, render: { line in
            if line == "slow" { try await Task.sleep(for: .seconds(30)) }
            return Data(line.utf8)
        }, play: { played.append(String(decoding: $0, as: UTF8.self)) })
        speaker.speak("slow")
        speaker.speak("discard")
        try await Task.sleep(for: .milliseconds(30))
        speaker.stop()
        speaker.speak("new")
        for _ in 0..<200 where played.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        #expect(played == ["new"])
        #expect(fallback.spoken.isEmpty)
        #expect(fallback.stops == 1)
    }
}
