import Testing
@testable import FreefallCore

@Suite struct BrainLaunchTests {
    static let fake = "sk-or-v1-" + String(repeating: "x", count: 16)  // synthetic, built at runtime
    @Test func providerSpecUsesModelOrDefault() {
        #expect(BrainLaunch.spec(provider: "OpenRouter", model: "google/gemini-3.1-flash-lite") == "openrouter:google/gemini-3.1-flash-lite")
        #expect(BrainLaunch.spec(provider: "Anthropic", model: "  ") == "anthropic:claude-haiku-5-5")
        #expect(BrainLaunch.spec(provider: "Local", model: "llava") == "ollama:llava")
        #expect(BrainLaunch.spec(provider: "Gemini", model: "") == "gemini:gemini-helium")
        #expect(BrainLaunch.spec(provider: "Gemini Computer Use", model: "") == "gemini-computer-use:gemini-4-neon")
        #expect(BrainLaunch.spec(provider: AntigravityPlan.providerName, model: "") == "antigravity:gemini-helium-low")
        #expect(BrainLaunch.spec(provider: "openai", model: "gpt-6-luna") == "openai:gpt-6-luna")
        #expect(BrainLaunch.keyAccounts == ["OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"])
        #expect(BrainLaunch.provider(named: "Local").keyAccount == nil)
        #expect(BrainLaunch.provider(named: AntigravityPlan.providerName).keyAccount == nil)
    }

    @Test func brainGetsTheSelectedProvidersKeyNotEveryKey() {
        #expect(BrainLaunch.brainKeyAccounts(provider: "OpenRouter", liveProvider: "gemini-live:gemini-4-live")
            == ["OPENROUTER_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"])
        #expect(BrainLaunch.brainKeyAccounts(provider: "Anthropic", liveProvider: "openai-realtime:gpt-realtime")
            == ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"])
        #expect(BrainLaunch.brainKeyAccounts(provider: "Local", liveProvider: "gemini-duplex:gemini-4") == ["OPENAI_API_KEY"])
        #expect(BrainLaunch.brainKeyAccounts(provider: AntigravityPlan.providerName, liveProvider: "gemini-live:x") == ["GEMINI_API_KEY", "OPENAI_API_KEY"])
        #expect(!BrainLaunch.brainKeyAccounts(provider: "OpenAI", liveProvider: "openai:x").contains("OPENROUTER_API_KEY"))
    }

    @Test func childEnvironmentCarriesKeysAndOnlyTheirNames() {
        let env = BrainLaunch.childEnvironment(base: ["PATH": "/usr/bin", "OPENAI_API_KEY": "inherited"],
                                               keys: ["OPENROUTER_API_KEY": Self.fake, "OPENAI_API_KEY": ""])
        #expect(env["OPENROUTER_API_KEY"] == Self.fake)
        #expect(env["OPENAI_API_KEY"] == "inherited")  // an empty Keychain value never blanks the environment
        #expect(env["FREEFALL_APP_KEYS"] == "OPENROUTER_API_KEY")
        #expect(env["FREEFALL_EXIT_WITH_APP"] == "1" && env["PYTHONUNBUFFERED"] == "1" && env["PATH"] == "/usr/bin")
        #expect(BrainLaunch.childEnvironment(base: [:], keys: [:])["FREEFALL_APP_KEYS"] == "")
    }

    @Test func keyFingerprintChangesWithTheKey() {
        let a = BrainLaunch.fingerprint(["OPENROUTER_API_KEY": "one"])
        #expect(a == BrainLaunch.fingerprint(["OPENROUTER_API_KEY": "one", "OPENAI_API_KEY": ""]))
        #expect(a != BrainLaunch.fingerprint(["OPENROUTER_API_KEY": "two"]))
        #expect(a != BrainLaunch.fingerprint([:]))
    }

    @Test func externalBrainNoteSaysKeysStayInTheApp() {
        let n = BrainLaunch.externalBrainNote(brainURL: "ws://127.0.0.1:8765/v1/session", provider: "OpenRouter", keySaved: true)
        #expect(n.contains("already running") && n.contains("started outside the app") && n.contains("OpenRouter"))
        #expect(!n.contains("ws://") && !n.contains("OPENROUTER_API_KEY"))
        #expect(!BrainLaunch.externalBrainNote(brainURL: "u", provider: "OpenRouter", keySaved: false).contains("outside the app"))
        #expect(!BrainLaunch.externalBrainNote(brainURL: "u", provider: "Local", keySaved: true).contains("key"))
    }

    @Test func redactScrubsKeysAndTokenShapes() {
        let key = "plain-synthetic-value-42"
        let t = BrainLaunch.redact("bad \(key) Bearer abcdef123456 sk-or-v1-abcdef123 ?key=AIzaXYZ&alt=sse", secrets: [key, "short"])
        #expect(!t.contains(key) && !t.contains("abcdef123456") && !t.contains("sk-or") && !t.contains("AIzaXYZ"))
        #expect(t.contains("Bearer [redacted]") && t.contains("alt=sse") && t.hasPrefix("bad "))
    }

    @Test func driveModeNeedsConsent() {
        #expect(BrainLaunch.effectiveMode(requested: .drive, provider: "OpenAI", driveConsent: true) == .drive)
        #expect(BrainLaunch.effectiveMode(requested: .drive, provider: "OpenAI", driveConsent: false) == .background)
        #expect(BrainLaunch.effectiveMode(requested: .background, provider: "Local", driveConsent: false) == .background)
        #expect(BrainLaunch.effectiveMode(requested: .dryRun, provider: "Gemini", driveConsent: true) == .dryRun)
        #expect(BrainLaunch.effectiveMode(requested: .guide, provider: AntigravityPlan.providerName, driveConsent: false) == .guide)
    }

    @Test func antigravityPlanAndAgentAccountsRouteCorrectly() {
        #expect(AntigravityPlan.providerName == "Antigravity")
        #expect(AntigravityPlan.signInArguments == ["login"])
        #expect(!AntigravityPlan.explainer.isEmpty)
        #expect(AntigravityPlan.classify(exitCode: 0, output: "Signed in") == .signedIn)
        #expect(AntigravityPlan.classify(exitCode: 1, output: "") == .signedOut)
        #expect(AntigravityPlan.classify(exitCode: 0, output: "Not logged in") == .signedOut)

        #expect(AgentCLI.antigravity.binary == "agy")
        #expect(AgentCLI.antigravity.explicitVariable == "FREEFALL_AGY_BIN")
        #expect(AgentCLI.antigravity.route == .provider("Antigravity"))
        #expect(AgentCLI.antigravity.buttonTitle == "Use Antigravity")
        #expect(AgentCLI.antigravity.cardLine.contains("agy CLI"))
        #expect(AgentCLI.antigravity.classify(exitCode: 0, output: "ok") == .signedIn)
        #expect(AgentCLI.claude.route == .manual("Anthropic"))
    }

    @Test func onlyLocalURLsAreStarted() {
        let a = BrainLaunch.localEndpoint("ws://127.0.0.1:8765/v1/session")
        #expect(a?.host == "127.0.0.1" && a?.port == 8765)
        let b = BrainLaunch.localEndpoint("ws://localhost:9000/v1/session")
        #expect(b?.host == "127.0.0.1" && b?.port == 9000)
        #expect(BrainLaunch.localEndpoint("ws://localhost/v1/session")!.port == 8765)
        #expect(BrainLaunch.localEndpoint("wss://brain.example.com/v1/session") == nil)
        #expect(BrainLaunch.localEndpoint("not a url") == nil)
    }

    let app = "/src/freefall/app/build/Freefall.app"

    func command(_ install: BrainLaunch.Install?, files: Set<String>) throws -> BrainLaunch.Command {
        try BrainLaunch.command(install: install, bundlePath: app, uvCandidates: ["/u/.local/bin/uv", "/opt/homebrew/bin/uv"],
                                host: "127.0.0.1", port: 8765, providerSpec: "fake:demo", exists: { files.contains($0) })
    }

    @Test func prefersRecordedVenvThenVenvNextToTheApp() throws {
        #expect(BrainLaunch.rootNextTo(bundlePath: app) == "/src/freefall")
        let recorded = try command(.init(python: "/x/.venv/bin/python", root: "/x"), files: ["/x/.venv/bin/python", "/x/pyproject.toml"])
        #expect(recorded.executable == "/x/.venv/bin/python")
        #expect(recorded.arguments == ["-m", "freefall.cli", "serve", "--host", "127.0.0.1", "--port", "8765", "--provider", "fake:demo"])
        let near = try command(nil, files: ["/src/freefall/pyproject.toml", "/src/freefall/.venv/bin/python"])
        #expect(near.executable == "/src/freefall/.venv/bin/python")
    }

    @Test func fallsBackToUvThenExplains() throws {
        let uv = try command(nil, files: ["/src/freefall/pyproject.toml", "/opt/homebrew/bin/uv"])
        #expect(uv.executable == "/opt/homebrew/bin/uv")
        #expect(Array(uv.arguments.prefix(5)) == ["run", "--quiet", "--project", "/src/freefall", "python"])
        #expect(throws: BrainLaunch.LaunchError.notInstalled) { try command(nil, files: ["/opt/homebrew/bin/uv"]) }
        #expect(throws: BrainLaunch.LaunchError.notInstalled) { try command(.init(python: "/gone/python"), files: []) }
    }

    @Test func explainsCommonFailuresInPlainWords() {
        #expect(BrainLaunch.explain(logTail: "ModuleNotFoundError: No module named 'websockets'", port: 8765).contains("make app"))
        #expect(BrainLaunch.explain(logTail: "error: port 8765 is already in use.", port: 8765).hasPrefix("Port 8765 is taken"))
        #expect(BrainLaunch.explain(logTail: "PermissionError: ~/.freefall must be private (0700)", port: 1).contains("chmod 700"))
        #expect(BrainLaunch.explain(logTail: "boom\nValueError: bad provider\n\n", port: 1) == "The local service stopped: ValueError: bad provider")
        #expect(BrainLaunch.explain(logTail: "", port: 1).contains("brain.log"))
        #expect(!BrainLaunch.notInstalledMessage.lowercased().contains("brain"))
        #expect(!BrainLaunch.explain(logTail: "ModuleNotFoundError: No module named 'websockets'", port: 8765).lowercased().contains("brain"))
        #expect(!BrainLaunch.explain(logTail: "error: port 8765 is already in use.", port: 8765).lowercased().contains("brain"))
        #expect(!BrainLaunch.explain(logTail: "SyntaxError", port: 1).lowercased().contains("brain"))
    }
}
