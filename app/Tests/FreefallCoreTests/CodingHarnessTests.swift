import Testing
@testable import FreefallCore

@Suite struct CodingHarnessTests {
    @Test func registryContainsAllFiveHarnessesWithUniqueKeysAndLookups() {
        #expect(CodingHarness.all.map(\.id) == [
            "antigravity",
            "codex",
            "gemini-cli",
            "opencode",
            "claude",
        ])
        #expect(Set(CodingHarness.all.map(\.id)).count == CodingHarness.all.count)
        #expect(Set(CodingHarness.all.map(\.vendor)).count == CodingHarness.all.count)
        #expect(Set(CodingHarness.all.map(\.binary)).count == CodingHarness.all.count)

        for harness in CodingHarness.all {
            #expect(CodingHarness.byID(harness.id) == harness)
            #expect(CodingHarness.byID(harness.id.uppercased()) == harness)
            #expect(CodingHarness.byVendor(harness.vendor) == harness)
            #expect(CodingHarness.byVendor(harness.vendor.uppercased()) == harness)
            #expect(!harness.displayName.isEmpty)
            #expect(!harness.accountName.isEmpty)
            #expect(!harness.installHint.isEmpty)
            #expect(!harness.keyHint.isEmpty)
            #expect(!harness.cardLine.isEmpty)
            #expect(!harness.buttonTitle.isEmpty)
            #expect(!harness.models.isEmpty)
            #expect(harness.models.contains { $0.id == harness.defaultModel })
        }

        #expect(CodingHarness.byID("missing") == nil)
        #expect(CodingHarness.byVendor("missing") == nil)
        #expect(CodingHarness.byProviderName("OpenCode") == .opencode)
        #expect(CodingHarness.byProviderName("Anthropic") == nil)
        #expect(CodingHarness.opencode.company == "your OpenCode provider")
        #expect(CodingHarness.antigravity.verifiesSignIn == true)
        #expect(CodingHarness.codex.verifiesSignIn == true)
        #expect(CodingHarness.claude.verifiesSignIn == true)
        #expect(CodingHarness.geminiCLI.verifiesSignIn == false)
        #expect(CodingHarness.opencode.verifiesSignIn == false)
        #expect(CodingHarness.claude.supportsDirectRouting == false)
        #expect(CodingHarness.all.filter(\.supportsDirectRouting).map(\.id) == [
            "antigravity",
            "codex",
            "gemini-cli",
            "opencode",
        ])
    }

    @Test func brainLaunchProvidersIncludeDirectRoutingHarnesses() {
        let providerNames = BrainLaunch.providers.map(\.name)
        #expect(providerNames.contains("Antigravity"))
        #expect(providerNames.contains("ChatGPT plan"))
        #expect(providerNames.contains("Gemini CLI"))
        #expect(providerNames.contains("OpenCode"))
        #expect(providerNames.first == "OpenRouter")

        let geminiCLI = BrainLaunch.provider(named: "Gemini CLI")
        #expect(geminiCLI.vendor == "gemini-cli")
        #expect(geminiCLI.keyAccount == nil)
        #expect(geminiCLI.defaultModel == "gemini-helium")
        #expect(BrainLaunch.spec(provider: "Gemini CLI", model: "") == "gemini-cli:gemini-helium")

        let opencode = BrainLaunch.provider(named: "OpenCode")
        #expect(opencode.vendor == "opencode")
        #expect(opencode.keyAccount == nil)
        #expect(opencode.defaultModel == "default")
        #expect(BrainLaunch.spec(provider: "OpenCode", model: "") == "opencode:default")

        // Claude Code routes to the manual Anthropic key rather than direct subscription routing.
        #expect(BrainLaunch.provider(named: "Anthropic").keyAccount == "ANTHROPIC_API_KEY")
        #expect(BrainLaunch.providers.filter { $0.vendor == "anthropic" }.count == 1)
    }

    @Test func disclosureUsesRegistryForHarnessVendors() {
        #expect(Disclosure.company(vendor: "gemini-cli") == "Google")
        #expect(Disclosure.company(vendor: "antigravity") == "Google")
        #expect(Disclosure.company(vendor: "chatgpt") == "OpenAI")
        #expect(Disclosure.company(vendor: "opencode") == "your OpenCode provider")
        #expect(Disclosure.company(vendor: "anthropic") == "Anthropic")
        // Legacy aliases still resolve.
        #expect(Disclosure.company(vendor: "agy") == "Google")
        #expect(Disclosure.company(vendor: "codex") == "OpenAI")

        #expect(Disclosure.recipients(provider: "Gemini CLI", liveProvider: nil, openAIKey: false) == ["Google"])
        let openCodeRecipients = Disclosure.recipients(provider: "OpenCode", liveProvider: nil, openAIKey: false)
        #expect(openCodeRecipients == ["your OpenCode provider"])
        #expect(!Disclosure.firstRun(recipients: openCodeRecipients).contains("on this Mac only"))
    }

    @Test func modelCatalogReturnsHarnessModelsAutomatically() {
        let geminiCLI = ModelCatalog.curatedPresets(for: "Gemini CLI")
        #expect(geminiCLI == CodingHarness.geminiCLI.models)
        #expect(geminiCLI.contains { $0.id == "gemini-helium" })

        #expect(ModelCatalog.curatedPresets(for: "OpenCode") == CodingHarness.opencode.models)
        #expect(ModelCatalog.curatedPresets(for: "Antigravity") == CodingHarness.antigravity.models)
        #expect(ModelCatalog.curatedPresets(for: "ChatGPT plan") == CodingHarness.codex.models)
        #expect(ModelCatalog.curatedPresets(for: "Anthropic") == CodingHarness.claude.models)
        #expect(ModelCatalog.curatedPresets(for: "Claude Code") == CodingHarness.claude.models)
    }

    @Test func agentCLIDelegatesToHarnessAndClassifiesAllFive() {
        for cli in AgentCLI.allCases {
            #expect(cli.rawValue == cli.harness.id)
            #expect(cli.binary == cli.harness.binary)
            #expect(cli.statusArguments == cli.harness.statusArguments)
            #expect(cli.accountName == cli.harness.accountName)
            #expect(cli.explicitVariable == cli.harness.explicitEnvVar)
            #expect(cli.cardLine == cli.harness.cardLine)
            #expect(cli.buttonTitle == cli.harness.buttonTitle)
            if cli.harness.supportsDirectRouting {
                #expect(cli.route == .provider(cli.harness.providerName))
            } else {
                #expect(cli.route == .manual(cli.harness.providerName))
            }
        }

        // Antigravity
        #expect(AgentCLI.antigravity.classify(exitCode: 0, output: "Signed in") == .signedIn)
        #expect(AgentCLI.antigravity.classify(exitCode: 0, output: "Not logged in") == .signedOut)
        #expect(AgentCLI.antigravity.classify(exitCode: 1, output: "") == .signedOut)

        // Codex
        #expect(AgentCLI.codex.classify(exitCode: 0, output: "Logged in using ChatGPT") == .signedIn)
        #expect(AgentCLI.codex.classify(exitCode: 0, output: "Logged in using an API key - sk-***1") == .apiKeyOnly)
        #expect(AgentCLI.codex.classify(exitCode: 1, output: "Not logged in") == .signedOut)
        #expect(AgentCLI.codex.classify(exitCode: 0, output: "") == .unknown)

        // Gemini CLI (--version probe: installed only, not verified signed in)
        let geminiStatus = AgentCLI.geminiCLI.classify(exitCode: 0, output: "0.1.0")
        #expect(geminiStatus == .installed)
        #expect(!geminiStatus.signedIn)
        #expect(geminiStatus.isAvailable)
        #expect(AgentCLI.geminiCLI.classify(exitCode: 127, output: "") == .unknown)

        // OpenCode (--version probe: installed only, not verified signed in)
        let opencodeStatus = AgentCLI.opencode.classify(exitCode: 0, output: "2.6.3")
        #expect(opencodeStatus == .installed)
        #expect(!opencodeStatus.signedIn)
        #expect(opencodeStatus.isAvailable)
        #expect(AgentCLI.opencode.classify(exitCode: 1, output: "error") == .unknown)

        // Claude Code (JSON auth status)
        #expect(AgentCLI.claude.classify(exitCode: 0, output: "{\"loggedIn\": true}") == .signedIn)
        #expect(AgentCLI.claude.classify(exitCode: 0, output: "{\"loggedIn\": false}") == .signedOut)
        #expect(AgentCLI.claude.classify(exitCode: 0, output: "not json") == .unknown)
        #expect(AgentCLI.claude.classify(exitCode: 1, output: "{\"loggedIn\": true}") == .signedOut)
    }

    @Test func planFacadesDelegateToRegistry() {
        #expect(ChatGPTPlan.providerName == CodingHarness.codex.providerName)
        #expect(ChatGPTPlan.explainer == CodingHarness.codex.explainer)
        #expect(AntigravityPlan.providerName == CodingHarness.antigravity.providerName)
        #expect(AntigravityPlan.explainer == CodingHarness.antigravity.explainer)
        #expect(AntigravityPlan.signInArguments == CodingHarness.antigravity.loginArguments)
    }
}
