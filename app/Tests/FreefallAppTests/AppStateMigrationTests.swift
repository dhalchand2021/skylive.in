import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@Suite struct AppStateMigrationTests {
    private func freshDefaults() -> (UserDefaults, String) {
        let suite = "freefall.test.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        return (d, suite)
    }

    @Test func migratesLegacyDemoProviderToOpenRouter() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        d.set("Demo", forKey: "provider")
        d.set("demo", forKey: "model")

        let resolved = AppState.resolvedProviderAndModel(in: d)
        let expectedModel = BrainLaunch.provider(named: "OpenRouter").defaultModel
        #expect(resolved.provider == "OpenRouter")
        #expect(resolved.model == expectedModel)
        #expect(d.string(forKey: "provider") == "OpenRouter")
        #expect(d.string(forKey: "model") == expectedModel)
    }

    @Test func preservesValidSavedProviders() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        d.set("Antigravity", forKey: "provider")
        d.set("gemini-4-neon", forKey: "model")

        let resolved = AppState.resolvedProviderAndModel(in: d)
        #expect(resolved.provider == "Antigravity")
        #expect(resolved.model == "gemini-4-neon")
    }

    @Test func defaultsWhenNoProviderIsSaved() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        let resolved = AppState.resolvedProviderAndModel(in: d)
        #expect(resolved.provider == "OpenAI")
        #expect(resolved.model == "gpt-6-luna")
    }

    @Test func dryRunDefaultsAndInstantText() {
        #expect(AppState.instantDryRunText == "scroll down")
        let state: AppState.DryRunState = .done(planned: 2, said: "Checked")
        #expect(state != .idle)
        #expect(state != .running)
    }

    @Test func mapsAgentAccountToChatGPTStatus() {
        #expect(AppState.chatGPTStatus(from: .signedIn) == .chatgpt)
        #expect(AppState.chatGPTStatus(from: .apiKeyOnly) == .apiKey)
        #expect(AppState.chatGPTStatus(from: .signedOut) == .signedOut)
        #expect(AppState.chatGPTStatus(from: .missing) == .missing)
        #expect(AppState.chatGPTStatus(from: .timedOut) == .unknown)
        #expect(AppState.chatGPTStatus(from: nil) == .unknown)
    }
}
