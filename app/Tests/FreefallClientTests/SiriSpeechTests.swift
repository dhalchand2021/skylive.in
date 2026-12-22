import Foundation
import Testing
@testable import FreefallClient

struct SiriSpeechTests {
    @Test func recognizesSiriIdentifiers() {
        #expect(SystemSpeech.isSiriVoice("com.apple.siri.natural.Sandra"))
        #expect(SystemSpeech.isSiriVoice("com.apple.ttsbundle.gryphon_Sandra_pt-BR_premium"))
        #expect(!SystemSpeech.isSiriVoice("com.apple.voice.compact.pt-BR.Luciana"))
    }

    @Test func catalogLabelsAndDeduplicatesSiri() {
        let entries = [
            ["com.apple.siri.natural.Sandra", "Voice 2", "pt-BR"],
            ["com.apple.ttsbundle.gryphon_Sandra_pt-BR_premium", "Voice 2", "pt-BR"]
        ]
        let catalog = SystemSpeech.voiceCatalog(entries)
        #expect(catalog.count == 1)
        #expect(catalog.first?.id == entries[0][0])
        #expect(catalog.first?.name == "Siri (Voice 2) (pt-BR)")
    }

    @Test @MainActor func playsSelectedSiriVoiceWhenRequested() async throws {
        guard ProcessInfo.processInfo.environment["FREEFALL_TEST_SIRI_AUDIO"] == "1" else { return }
        #expect(SystemSpeech.voices.contains { $0.id == "com.apple.siri.natural.Sandra" && $0.name.contains("Siri (Voice 2)") })
        let settings = SpeechSettings(enabled: true, voice: "com.apple.siri.natural.Sandra", pronunciations: "Hako = Ráco")
        let speech = try #require(Speech.make(settings, openAIKey: { nil }))
        let local = try #require((speech as? PronouncedSpeech)?.engine as? SystemSpeech)
        speech.speak("Hako, esta é uma ação de teste. A pronúncia está correta?")
        try await Task.sleep(for: .milliseconds(700))
        let process = local.siriProcess
        #expect(process?.isRunning == true)
        try await Task.sleep(for: .seconds(7))
        if let process, !process.isRunning { #expect(process.terminationStatus == 0) }
        speech.stop()
    }
}
