import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@Suite struct CodingHarnessUITests {
    private func freshDefaults() -> (UserDefaults, String) {
        let suite = "freefall.test.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        return (d, suite)
    }

    @Test func allDirectRoutingHarnessesAreSubscriptionProvidersWithoutKeys() {
        let direct = CodingHarness.all.filter(\.supportsDirectRouting)
        #expect(direct.count >= 4)

        for harness in direct {
            #expect(AppState.isSubscriptionProvider(harness.providerName))
            #expect(AppState.missingKeyMessage(provider: harness.providerName, hasKey: { _ in false }) == nil)
            let spec = AppState.deciderSpec(provider: harness.providerName, model: "")
            #expect(spec == "structured:\(harness.vendor):\(harness.defaultModel)")
        }
        #expect(!AppState.isSubscriptionProvider("OpenAI"))
        #expect(!AppState.isSubscriptionProvider("Anthropic"))
        #expect(AppState.missingKeyMessage(provider: "OpenAI", hasKey: { _ in false }) != nil)
    }

    @Test func geminiCLIAndOpenCodeMapCleanly() {
        #expect(AppState.isSubscriptionProvider("Gemini CLI"))
        #expect(AppState.isSubscriptionProvider("OpenCode"))
        #expect(AppState.deciderSpec(provider: "Gemini CLI", model: "gemini-helium")
            == "structured:gemini-cli:gemini-helium")
        #expect(AppState.deciderSpec(provider: "OpenCode", model: "default")
            == "structured:opencode:default")
    }

    @Test func useCodingHarnessSwitchesAndPreservesPreviousNonSubscriptionProvider() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        let state = AppState(defaults: d)
        state.provider = "OpenRouter"
        state.model = "google/gemini-3.1-flash-lite"

        state.useCodingHarness(.geminiCLI)
        #expect(state.provider == "Gemini CLI")
        #expect(state.model == CodingHarness.geminiCLI.defaultModel)
        #expect(d.string(forKey: "providerBeforeChatGPT") == "OpenRouter")
        #expect(d.string(forKey: "modelBeforeChatGPT") == "google/gemini-3.1-flash-lite")

        // Switching from one direct-routing harness to another keeps the saved non-subscription provider.
        state.useCodingHarness(.opencode)
        #expect(state.provider == "OpenCode")
        #expect(state.model == CodingHarness.opencode.defaultModel)
        #expect(d.string(forKey: "providerBeforeChatGPT") == "OpenRouter")

        // Non-direct harnesses cannot be activated directly.
        state.useCodingHarness(.claude)
        #expect(state.provider == "OpenCode")
    }

    @Test func signInTracksHarnessIDsAndHandlesEmptyLoginArguments() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        let state = AppState(defaults: d)
        #expect(!state.isSigningIn(.codex))
        state.signingIn.insert(CodingHarness.codex.id)
        #expect(state.isSigningIn(.codex))
        #expect(!state.isSigningIn(.antigravity))

        state.signIn(to: .geminiCLI)
        #expect(state.cliLoginError?.contains("gemini") == true)
        #expect(!state.isSigningIn(.geminiCLI))
    }

    @Test func availableProvidersAndMissingCLIReadiness() {
        let accounts: [AgentCLI: AgentAccount] = [
            .antigravity: .signedIn,
            .codex: .missing,
            .geminiCLI: .installed,
            .opencode: .missing,
            .claude: .missing,
        ]

        // Uninstalled direct harnesses are hidden unless already selected.
        let list = AppState.availableProviders(selected: "OpenAI", agentAccounts: accounts)
        #expect(list.contains("Antigravity"))
        #expect(list.contains("Gemini CLI"))
        #expect(list.contains("Anthropic"))  // API-key provider must never be hidden by missing claude CLI
        #expect(!list.contains("ChatGPT plan"))
        #expect(!list.contains("OpenCode"))

        // If already selected, the uninstalled harness remains in the list.
        let selectedList = AppState.availableProviders(selected: "OpenCode", agentAccounts: accounts)
        #expect(selectedList.contains("OpenCode"))
        #expect(!selectedList.contains("ChatGPT plan"))

        // Missing-CLI readiness check returns a plain-English message instead of nil.
        let missingMsg = AppState.missingKeyMessage(provider: "OpenCode", agentAccounts: accounts, hasKey: { _ in true })
        #expect(missingMsg?.contains("OpenCode CLI is not installed yet") == true)
        #expect(AppState.missingKeyMessage(provider: "Gemini CLI", agentAccounts: accounts, hasKey: { _ in false }) == nil)
        #expect(AppState.missingKeyMessage(provider: "Antigravity", agentAccounts: accounts, hasKey: { _ in false }) == nil)

        // Readiness maps a missing-CLI message to CLI not installed (.openModels), not "key needed".
        let inputs = ReadinessInputs(onboarded: true, disclosureAccepted: true, provider: "OpenCode",
                                     missingKey: missingMsg, status: .off)
        guard case .stopped(let title, _, let diagnostic, let action) = AppState.readiness(inputs) else {
            Issue.record("expected .stopped for missing CLI, got \(AppState.readiness(inputs))")
            return
        }
        #expect(title == "CLI not installed")
        #expect(diagnostic == missingMsg)
        #expect(action == .openModels)
    }

    @Test func partitionSeparatesInstalledNonDirectCheckingAndMore() {
        let accounts: [AgentCLI: AgentAccount] = [
            .antigravity: .signedIn,
            .codex: .signedOut,
            .geminiCLI: .missing,
            .opencode: .checking,
            .claude: .checking,
        ]
        let future = CodingHarness(
            id: "future-cli",
            displayName: "Future CLI",
            accountName: "Future",
            providerName: "Future CLI",
            vendor: "future",
            binary: "future",
            explicitEnvVar: nil,
            statusArguments: ["--version"],
            loginArguments: ["login"],
            defaultModel: "default",
            models: [ModelOption(id: "default", name: "Default")],
            company: nil,
            installHint: "brew install future",
            keyHint: "Uses Future CLI",
            cardLine: "Future harness.",
            buttonTitle: "Use Future CLI",
            explainer: "Future harness.",
            supportsDirectRouting: true,
            verifiesSignIn: false
        )

        let parts = SubscriptionAccountsSection.partition(CodingHarness.all + [future], accounts: accounts)
        #expect(parts.installedDirect.map(\.id) == ["antigravity", "codex"])
        #expect(parts.installedNonDirect.isEmpty)
        #expect(parts.checking.map(\.id) == ["opencode"])
        // Non-direct Claude Code stays visible under "More coding harnesses" even while .checking.
        #expect(parts.more.map(\.id) == ["gemini-cli", "claude", "future-cli"])

        // When installed, Claude Code moves to installedNonDirect and .installed OpenCode moves to installedDirect.
        let resolvedAccounts: [AgentCLI: AgentAccount] = [
            .antigravity: .signedIn,
            .codex: .signedOut,
            .geminiCLI: .missing,
            .opencode: .installed,
            .claude: .signedIn,
        ]
        let resolvedParts = SubscriptionAccountsSection.partition(CodingHarness.all, accounts: resolvedAccounts)
        #expect(resolvedParts.installedDirect.map(\.id) == ["antigravity", "codex", "opencode"])
        #expect(resolvedParts.installedNonDirect.map(\.id) == ["claude"])
        #expect(resolvedParts.more.map(\.id) == ["gemini-cli"])
    }

    @Test func plainEnglishCopyAndAccessibilityHelpers() {
        #expect(AppState.startingLocalServiceNote == "Starting the local service")
        #expect(!AppState.startingLocalServiceNote.lowercased().contains("brain"))

        #expect(FreefallComposer.placeholderText(running: false) == "Ask or type a command")
        #expect(FreefallComposer.placeholderText(running: true) == "Steer this task or type a command")

        let localLabel = SettingsView.friendlyServiceAddress("ws://127.0.0.1:8765")
        #expect(!localLabel.contains("ws://"))
        #expect(localLabel.contains("8765"))
        #expect(!SettingsView.friendlyServiceAddress("wss://example.com:9000").contains("wss://"))

        let step = Step(id: "s1", line: "click 10 20", text: "Clicked", status: .done, ok: true,
                        see: 11, send: 22, think: 33, act: 44, app: 55, check: 66, waitedMs: 1200)
        let spoken = HistoryView.spokenClockLabel(number: 1, step: step)
        for name in ["see 11", "send 22", "think 33", "act 44", "app 55", "check 66", "waited 1.2 seconds"] {
            #expect(spoken.contains(name))
        }
    }
}
