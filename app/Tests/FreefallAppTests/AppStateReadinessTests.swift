import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@Suite struct AppStateReadinessTests {
    private func freshDefaults() -> (UserDefaults, String) {
        let suite = "freefall.test.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        return (d, suite)
    }

    @Test func deciderSpecUsesStructuredWrapperForModelProviders() {
        #expect(AppState.deciderSpec(provider: "Auto", model: "") == nil)
        #expect(AppState.deciderSpec(provider: "Local (offline)", model: "") == "local")
        #expect(AppState.deciderSpec(provider: "OpenAI", model: "gpt-6-luna") == "openai:gpt-6-luna")
        #expect(AppState.deciderSpec(provider: "OpenAI", model: "gpt-4o") == "structured:openai:gpt-4o")
        #expect(AppState.deciderSpec(provider: "OpenRouter", model: "deepseek/deepseek-v4.1-flash-1214")
            == "structured:openrouter:deepseek/deepseek-v4.1-flash-1214")
        #expect(AppState.deciderSpec(provider: "Gemini", model: "gemini-helium")
            == "structured:gemini:gemini-helium")
        #expect(AppState.deciderSpec(provider: "Anthropic", model: "claude-haiku-5-5")
            == "structured:anthropic:claude-haiku-5-5")
        #expect(AppState.deciderSpec(provider: "Antigravity", model: "gemini-helium-low")
            == "structured:antigravity:gemini-helium-low")
    }

    @Test func readinessMapsNeedsSetup() {
        var inputs = ReadinessInputs()
        #expect(AppState.readiness(inputs) == .needsSetup(sharingOnly: false))

        inputs.onboarded = true
        #expect(AppState.readiness(inputs) == .needsSetup(sharingOnly: true))

        inputs.disclosureAccepted = true
        inputs.status = .connected
        #expect(AppState.readiness(inputs) == .ready)
    }

    @Test func readinessMapsMissingKey() {
        var inputs = ReadinessInputs(onboarded: true, disclosureAccepted: true, provider: "OpenRouter",
                                     missingKey: "OpenRouter needs a key.", status: .off)
        #expect(AppState.readiness(inputs) == .needsKey(provider: "OpenRouter"))

        inputs.status = .connected
        #expect(AppState.readiness(inputs) == .ready)
    }

    @Test func readinessMapsInputMonitoringPermission() {
        let inputs = ReadinessInputs(onboarded: true, disclosureAccepted: true, provider: "Local",
                                     status: .unreachable("Drive requires Input Monitoring"))
        let readiness = AppState.readiness(inputs)
        guard case .needsPermission(let kind, let detail) = readiness else {
            Issue.record("expected needsPermission, got \(readiness)")
            return
        }
        #expect(kind == "Input Monitoring")
        #expect(detail == ConnectionCopy.plain(rawError: "Drive requires Input Monitoring").detail)
    }

    @Test func readinessMapsReconnecting() {
        let inputs = ReadinessInputs(onboarded: true, disclosureAccepted: true, provider: "Local",
                                     status: .unreachable("closed (1006)"), isReconnecting: true,
                                     reconnectAttempts: 2)
        #expect(AppState.readiness(inputs) == .reconnecting(attempt: 2))
    }

    @Test func readinessMapsStopped() {
        let inputs = ReadinessInputs(onboarded: true, disclosureAccepted: true, provider: "Local",
                                     status: .unreachable("closed (1006)"), isReconnecting: false)
        #expect(AppState.readiness(inputs) == .stopped(title: "Connection dropped",
                                                       detail: "Freefall lost its local connection.",
                                                       diagnostic: "closed (1006)", action: .retry))
    }

    @Test func readinessMapsStartingAndPaused() {
        var inputs = ReadinessInputs(onboarded: true, disclosureAccepted: true, provider: "Local", status: .connecting)
        #expect(AppState.readiness(inputs) == .starting)

        inputs.status = .connected
        inputs.label = .paused
        #expect(AppState.readiness(inputs) == .paused)
    }

    @Test func failPendingRestoresDroppedTextToDraft() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }
        let state = AppState(defaults: d)

        state.draft = ""
        state.pendingText = ["Open Safari", "Search for Jev"]
        state.failPending("Connection dropped")
        #expect(state.pendingText.isEmpty)
        #expect(state.draft == "Open Safari\nSearch for Jev")

        state.draft = "Keep this"
        state.pendingText = ["And this"]
        state.failPending("Connection dropped")
        #expect(state.draft == "Keep this\nAnd this")
    }

    @Test func appStateReadinessUsesUnifiedModel() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }
        let state = AppState(defaults: d)
        state.onboarded = false
        #expect(state.readiness == .needsSetup(sharingOnly: false))
        state.onboarded = true
        state.consent = Disclosure.Consent()
        #expect(state.readiness == .needsSetup(sharingOnly: true))
        state.consent.accept(state.shownRecipients)
        state.provider = "Local"
        state.status = .connected
        state.label = .idle
        #expect(state.readiness == .ready)
    }

    @Test func retryableConnectionErrorClassification() {
        #expect(!AppState.isRetryableConnectionError(BrainLaunch.notInstalledMessage))
        #expect(!AppState.isRetryableConnectionError("Invalid service address in Settings."))
        #expect(!AppState.isRetryableConnectionError("~/.freefall must be private (0700)"))
        #expect(!AppState.isRetryableConnectionError("The folder ~/.freefall is shared with other users. Run: chmod 700 ~/.freefall"))
        #expect(!AppState.isRetryableConnectionError("Drive requires Input Monitoring"))
        #expect(!AppState.isRetryableConnectionError("closed (1008): invalid session.create or missing consent"))
        #expect(AppState.isRetryableConnectionError("closed (1006)"))
        #expect(AppState.isRetryableConnectionError("The local service did not start. See ~/Library/Logs/Freefall/brain.log"))
    }
}
