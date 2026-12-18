import Foundation
import Testing
@testable import FreefallCore

/// A custom OpenAI-compatible provider (`custom:<model>`): validation, the
/// brain launch environment, disclosure, key check and model choice.
@Suite struct CustomProviderTests {
    static let groq = CustomProvider(name: "Groq", baseURL: "https://api.groq.com/openai/v1",
                                     defaultModel: "llama-3.3-70b-versatile")
    static let local = CustomProvider(name: "Lab vLLM", baseURL: "http://127.0.0.1:8000/v1",
                                      defaultModel: "qwen3-vl")

    @Test func normalizesBaseURL() {
        #expect(CustomProvider.normalizeBaseURL(" https://api.example.com/v1/ ") == "https://api.example.com/v1")
        #expect(CustomProvider.normalizeBaseURL("https://api.example.com/v1/chat/completions")
            == "https://api.example.com/v1")
        #expect(CustomProvider.normalizeBaseURL("https://api.example.com/v1/chat/completions/")
            == "https://api.example.com/v1")
        #expect(CustomProvider.normalizeBaseURL("") == "")
    }

    @Test func validationKeepsTheBrainsRules() {
        #expect(CustomProvider.problem(name: "Groq", baseURL: "https://api.groq.com/openai/v1",
                                       model: "llama-3.3-70b-versatile") == nil)
        #expect(CustomProvider.problem(name: "", baseURL: "https://api.example.com/v1", model: "m") == nil)
        // http to another host is refused unless cleartext was allowed; loopback is fine.
        let cleartext = "http://gateway.example/v1"
        #expect(CustomProvider.problem(name: "GW", baseURL: cleartext, model: "m") != nil)
        #expect(CustomProvider.problem(name: "GW", baseURL: cleartext, model: "m", allowCleartext: true) == nil)
        #expect(CustomProvider.problem(name: "Local", baseURL: "http://localhost:11434/v1", model: "m") != nil)
        #expect(CustomProvider.problem(name: "Lab", baseURL: "http://localhost:11434/v1", model: "m") == nil)
        // Credentials, bad schemes, queries and missing fields are refused.
        #expect(CustomProvider.problem(name: "GW", baseURL: "https://user:pw@example.com/v1", model: "m") != nil)
        #expect(CustomProvider.problem(name: "GW", baseURL: "ftp://example.com/v1", model: "m") != nil)
        #expect(CustomProvider.problem(name: "GW", baseURL: "https://example.com/v1?x=1", model: "m") != nil)
        #expect(CustomProvider.problem(name: "GW", baseURL: "https://example.com/v1", model: "  ") != nil)
        // A built-in provider's name would shadow or confuse the pickers.
        #expect(CustomProvider.problem(name: "OpenAI", baseURL: "https://example.com/v1", model: "m") != nil)
        #expect(CustomProvider.problem(name: "Demo", baseURL: "https://example.com/v1", model: "m") != nil)
    }

    @Test func validatedReturnsNormalizedValues() throws {
        let cp = try #require(CustomProvider.validated(name: " Groq ", baseURL: "https://api.example.com/v1/",
                                                       model: " llama-3.3-70b-versatile "))
        #expect(cp.name == "Groq")
        #expect(cp.baseURL == "https://api.example.com/v1")
        #expect(cp.defaultModel == "llama-3.3-70b-versatile")
        #expect(cp.displayName == "Groq")
        #expect(cp.host == "api.example.com")
        #expect(!cp.isLoopback)
        #expect(Self.local.isLoopback && !Self.groq.isLoopback)
    }

    @Test func theProviderEntryAndSpecUseTheCustomVendor() {
        let cp = Self.groq
        let p = BrainLaunch.provider(named: "Groq", custom: cp)
        #expect(p.name == "Groq" && p.vendor == CustomProvider.vendor && p.custom)
        #expect(p.keyAccount == CustomProvider.keyAccount && p.keyRequired)
        #expect(BrainLaunch.spec(provider: "Groq", model: "", custom: cp) == "custom:llama-3.3-70b-versatile")
        #expect(BrainLaunch.spec(provider: "Groq", model: "other", custom: cp) == "custom:other")
        #expect(BrainLaunch.providers(custom: cp).contains { $0.name == "Groq" })
        #expect(BrainLaunch.providers(custom: nil).count == BrainLaunch.providers.count)
        // A loopback custom server needs no key; a hosted one does.
        #expect(!Self.local.provider.keyRequired && Self.local.provider.keyOptional)
        #expect(Self.groq.provider.keyRequired && !Self.groq.provider.keyOptional)
        // Without the custom slot configured, the lookup falls back as before.
        #expect(BrainLaunch.provider(named: "No Such Provider").name == "OpenRouter")
    }

    @Test func theBrainGetsTheCustomKeyAndBaseURL() {
        let cp = Self.groq
        #expect(BrainLaunch.brainKeyAccounts(provider: "Groq", liveProvider: "gemini-live:x", custom: cp)
            == [CustomProvider.keyAccount, "GEMINI_API_KEY", "OPENAI_API_KEY"])
        let base = ["PATH": "/usr/bin", "CUSTOM_API_KEY": "inherited", "CUSTOM_OTHER_API_KEY": "inherited-other",
                    "FREEFALL_CUSTOM_BASE_URL": "https://shell.example/v1", "FREEFALL_PROVIDER": "custom:m"]
        let env = BrainLaunch.childEnvironment(
            base: base, keys: [CustomProvider.keyAccount: "fixture-key"],
            extra: [CustomProvider.baseURLEnvVar: cp.baseURL])
        #expect(env[CustomProvider.keyAccount] == "fixture-key")
        #expect(env["CUSTOM_OTHER_API_KEY"] == nil)
        #expect(env[CustomProvider.baseURLEnvVar] == cp.baseURL)  // the app's slot wins over the shell
        #expect(env["FREEFALL_PROVIDER"] == "custom:m")
        #expect(env["FREEFALL_APP_KEYS"] == CustomProvider.keyAccount)
        #expect(BrainLaunch.everyKeyAccount(stored: [], custom: cp).contains(CustomProvider.keyAccount))
    }

    @Test func disclosureNamesTheCustomEndpoint() {
        let cp = Self.groq
        #expect(Disclosure.customRecipient(cp) == "Groq (api.groq.com)")
        #expect(Disclosure.customRecipient(Self.local) == nil)
        let unnamed = CustomProvider(baseURL: "https://api.example.com/v1", defaultModel: "m")
        #expect(Disclosure.customRecipient(unnamed) == "the server at api.example.com")
        #expect(Disclosure.recipients(provider: "Groq", model: "llama", liveProvider: nil, openAIKey: false,
                                      custom: cp) == ["Groq (api.groq.com)"])
        #expect(Disclosure.recipients(provider: "Lab vLLM", model: "qwen", liveProvider: nil, openAIKey: false,
                                      custom: Self.local).isEmpty)
        // A brain that reports its planner as custom:<model> is named the same way.
        #expect(Disclosure.recipient(spec: "custom:llama", custom: cp) == "Groq (api.groq.com)")
        #expect(Disclosure.recipient(spec: "custom:qwen", custom: Self.local) == nil)
        #expect(Disclosure.notesRecipient(provider: "Groq", model: "llama", localBaseURL: nil, custom: cp)
            == "Groq (api.groq.com)")
        #expect(Disclosure.firstRun(provider: "Groq", model: "llama", liveProvider: "gemini-live:x", liveOn: false,
                                    openAIKey: false, custom: cp).contains("to Groq (api.groq.com)"))
    }

    @Test func keyCheckUsesTheCustomBaseURL() async throws {
        let plan = KeyCheck.plan(provider: "Groq", key: " sk-test ", baseURL: Self.groq.baseURL + "/")
        guard case .send(let req, let custom) = plan else { Issue.record("no check request for a custom provider"); return }
        #expect(custom)
        #expect(req.httpMethod == "GET")
        #expect(req.url?.absoluteString == "https://api.groq.com/openai/v1/models")
        #expect(req.value(forHTTPHeaderField: "Authorization") == "Bearer sk-test")
        // The brain would refuse cleartext to a remote host: save unchecked, never send the key.
        guard case .saveUnchecked = KeyCheck.plan(provider: "Groq", key: "k", baseURL: "http://gateway.example/v1") else {
            Issue.record("cleartext remote URL should not be sent a key"); return
        }
        guard case .send(let localReq, let localCustom) = KeyCheck.plan(provider: "Lab vLLM", key: "k",
                                                                        baseURL: Self.local.baseURL) else {
            Issue.record("loopback custom provider should be checked"); return
        }
        #expect(localCustom && localReq.url?.absoluteString == "http://127.0.0.1:8000/v1/models")
        let verdict = await KeyCheck.check(provider: "Groq", key: "k", baseURL: Self.groq.baseURL) { _ in 200 }
        #expect(verdict == .valid)
        // The built-in providers keep their own routes.
        let openai = try #require(KeyCheck.request(provider: "OpenAI", key: "k"))
        #expect(openai.url?.absoluteString == "https://api.openai.com/v1/models")
    }

    @Test func modelChoiceKnowsWhenTheCustomProviderNeedsAKey() {
        let cp = Self.groq
        #expect(ModelChoice.needsRealModel(provider: "Groq", keySaved: { _ in false }, custom: cp))
        #expect(!ModelChoice.needsRealModel(provider: "Groq", keySaved: { $0 == CustomProvider.keyAccount },
                                            custom: cp))
        #expect(!ModelChoice.needsRealModel(provider: "Lab vLLM", keySaved: { _ in false }, custom: Self.local))
        #expect(ModelChoice.preselectedModel(provider: "Groq", picks: .empty, custom: cp) == cp.defaultModel)
        let pick = ModelChoice.firstWorking(keySaved: { $0 == CustomProvider.keyAccount }, chatgpt: .signedOut,
                                            ollamaModels: [], picks: .empty, custom: cp)
        #expect(pick.provider == "Groq" && pick.model == cp.defaultModel)
        #expect(ModelChoice.providerAfterSavingKey(current: "Demo", account: CustomProvider.keyAccount, custom: cp)
            == "Groq")
    }

    @Test func aSavedNameThatBecomesBuiltinDoesNotShadowIt() throws {
        // Upgrade scenario: an older release let the slot be saved as a label
        // a newer release now has as a built-in ("OpenAI" stands in for the
        // future built-in here). The built-in must win for the saved selection,
        // its key account and its disclosure; the custom slot is kept under a
        // distinct label and the repair is persisted.
        let name = "ai.freefall.tests.custom.upgrade.\(UUID().uuidString)"
        let d = try #require(UserDefaults(suiteName: name))
        defer { d.removePersistentDomain(forName: name) }
        let legacy = CustomProvider(name: "OpenAI", baseURL: "https://api.example.com/v1", defaultModel: "m")
        d.set(try JSONEncoder().encode(legacy), forKey: CustomProvider.defaultsKey)

        let loaded = try #require(CustomProvider.load(from: d))
        #expect(loaded.name == "OpenAI (custom)" && loaded.displayName == "OpenAI (custom)")
        #expect(CustomProvider.load(from: d)?.name == "OpenAI (custom)", "the migration is persisted")
        // The saved provider label "OpenAI" resolves to the built-in, not the slot.
        let selected = BrainLaunch.provider(named: "OpenAI", custom: loaded)
        #expect(!selected.custom && selected.vendor == "openai" && selected.keyAccount == "OPENAI_API_KEY")
        #expect(BrainLaunch.brainKeyAccounts(provider: "OpenAI", liveProvider: "", custom: loaded)
            == ["OPENAI_API_KEY"])
        #expect(Disclosure.recipients(provider: "OpenAI", model: "gpt-6-luna", liveProvider: nil, openAIKey: false,
                                      custom: loaded) == ["OpenAI"])
        // The renamed slot is still selectable, without duplicating the built-in name.
        let renamed = BrainLaunch.provider(named: "OpenAI (custom)", custom: loaded)
        #expect(renamed.custom && renamed.vendor == CustomProvider.vendor)
        #expect(renamed.keyAccount == CustomProvider.keyAccount)
        let names = BrainLaunch.providers(custom: loaded).map(\.name)
        #expect(names.filter { $0 == "OpenAI" }.count == 1 && names.contains("OpenAI (custom)"))
        #expect(Disclosure.recipients(provider: "OpenAI (custom)", model: "m", liveProvider: nil, openAIKey: false,
                                      custom: loaded) == ["OpenAI (custom) (api.example.com)"])
    }

    @Test func theSlotIsPersistedInUserDefaults() throws {
        let name = "ai.freefall.tests.custom.\(UUID().uuidString)"
        let d = try #require(UserDefaults(suiteName: name))
        defer { d.removePersistentDomain(forName: name) }
        #expect(CustomProvider.load(from: d) == nil)
        Self.groq.save(to: d)
        #expect(CustomProvider.load(from: d) == Self.groq)
        CustomProvider.clear(from: d)
        #expect(CustomProvider.load(from: d) == nil)
    }
}
