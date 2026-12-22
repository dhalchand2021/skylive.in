import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

/// #137: the backup model picked in Settings > Models is persisted, gets its
/// key handed only to the app's own brain, and becomes a serve argument.
@MainActor
@Test func backupModelSettingsPersistAndBecomeServeArguments() throws {
    let suite = "ai.freefall.app.provider-fallback-tests"
    guard let store = UserDefaults(suiteName: suite) else { return }
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("freefall-fallback-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: dir) }

    let state = AppState(store: store)
    state.configURL = dir.appendingPathComponent("config.toml")
    state.provider = "OpenAI"
    state.model = "gpt-6-luna"
    #expect(state.backupSpec == nil && !state.brainArguments.contains("--fallback"))

    state.backupProvider = "Anthropic"
    state.backupModel = "claude-haiku-5-5"
    #expect(state.backupSpec == "anthropic:claude-haiku-5-5")
    #expect(state.brainArguments.suffix(2) == ["--fallback", "anthropic:claude-haiku-5-5"])
    #expect(state.keyAccountsForBrain.contains("ANTHROPIC_API_KEY"))
    #expect(state.keyAccountsForBrain.contains("OPENAI_API_KEY"))
    #expect(state.backupNote.contains("same screen frames and request") && state.backupNote.contains("Anthropic"))

    let again = AppState(store: store)
    again.configURL = state.configURL
    #expect(again.backupProvider == "Anthropic" && again.backupModel == "claude-haiku-5-5")

    // The scripted Demo model never forwards its screen to a backup.
    again.provider = "Demo"
    #expect(again.backupSpec == nil && !again.brainArguments.contains("--fallback"))

    // config.toml fallback lists are honored when the picker is None, and named in Settings/Privacy.
    again.provider = "OpenAI"
    again.backupProvider = ""
    try "fallback = [\"deepseek:deepseek-flash\"]\n".write(to: again.configURL, atomically: true, encoding: .utf8)
    #expect(again.backupSpec == nil)
    #expect(again.configuredFallbackSpecs == ["deepseek:deepseek-flash"])
    #expect(again.brainArguments.isEmpty)  // the brain reads config.toml itself
    #expect(again.backupNote.contains("deepseek:deepseek-flash"))
    #expect(again.backupPrivacyLine?.contains("deepseek:deepseek-flash") == true)
}
