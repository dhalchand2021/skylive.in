import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// The custom provider slot in AppState: saved state, selecting it, the brain
/// launch environment and the disclosure.
@MainActor
@Suite struct CustomProviderAppTests {
    static let groq = CustomProvider(name: "Groq", baseURL: "https://api.groq.com/openai/v1",
                                     defaultModel: "llama-3.3-70b-versatile")

    func state(_ suite: String = "ai.freefall.app.custom-provider-tests") -> (AppState, UserDefaults) {
        KeychainStore.service = "ai.freefall.custom-provider-tests"
        AppState.keyPresence.clear()
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store)
        s.keyIsSaved = { _ in false }
        s.applyBrainSettings = {}
        return (s, store)
    }

    @Test func savingTheSlotPersistsItAndCanBeSelected() {
        let (s, store) = state()
        #expect(s.customProvider == nil)
        #expect(!s.availableProviders.contains { $0.name == "Groq" })
        s.saveCustomProvider(Self.groq)
        #expect(s.customProvider == Self.groq)
        #expect(CustomProvider.load(from: store) == Self.groq)
        #expect(s.availableProviders.contains { $0.name == "Groq" && $0.vendor == "custom" })
        s.keyIsSaved = { $0 == CustomProvider.keyAccount }
        s.chooseModel("Groq")
        #expect(s.provider == "Groq")
        #expect(s.model == Self.groq.defaultModel)
        #expect(s.providerSpec == "custom:llama-3.3-70b-versatile")
        #expect(s.customEnvironment == [CustomProvider.baseURLEnvVar: Self.groq.baseURL])
        #expect(s.keyAccountsForBrain.contains(CustomProvider.keyAccount))
        #expect(s.missingKey == nil)
    }

    @Test func theSlotLoadsFromSavedDefaultsBeforeTheProviderLookup() {
        let suite = "ai.freefall.app.custom-provider-load"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        Self.groq.save(to: store)
        store.set("Groq", forKey: "provider")
        store.set(nil as String?, forKey: "model")
        let s = AppState(store: store)
        s.applyBrainSettings = {}
        #expect(s.customProvider == Self.groq)
        #expect(s.model == Self.groq.defaultModel)
        #expect(s.providerSpec == "custom:llama-3.3-70b-versatile")
    }

    @Test func theDisclosureNamesTheCustomHostAndLoopbackStaysLocal() {
        let (s, _) = state()
        s.saveCustomProvider(Self.groq)
        s.chooseModel("Groq")
        #expect(s.recipients(includeLive: false) == ["Groq (api.groq.com)"])
        #expect(s.disclosureText.contains("to Groq (api.groq.com)"))
        // A brain that reports its own custom planner is named the same way.
        s.brainReportsSpecs = ["custom:llama-3.3-70b-versatile"]
        #expect(s.recipients(includeLive: false) == ["Groq (api.groq.com)"])
        // A loopback custom server adds no recipient.
        let local = CustomProvider(name: "Lab vLLM", baseURL: "http://127.0.0.1:8000/v1", defaultModel: "qwen3-vl")
        s.saveCustomProvider(local)
        s.provider = "Lab vLLM"
        s.model = "qwen3-vl"
        s.brainReportsSpecs = ["custom:qwen3-vl"]
        #expect(s.recipients(includeLive: false).isEmpty)
        #expect(s.disclosureText.contains("on this Mac only"))
    }

    @Test func restoreCanonicalizesTheSavedLabelAndDoesNotCarryTheOldModelToABuiltin() throws {
        let suite = "ai.freefall.app.custom-provider-upgrade-\(UUID().uuidString)"
        KeychainStore.service = "ai.freefall.custom-provider-upgrade-tests"
        AppState.keyPresence.clear()
        let store = try #require(UserDefaults(suiteName: suite))
        defer { store.removePersistentDomain(forName: suite) }
        // "OpenAI" stands in for a future built-in ("Doubao" in the report):
        // the old custom slot was saved with the same label in mixed case.
        let legacy = CustomProvider(name: "oPeNaI", baseURL: "https://api.example.com/v1", defaultModel: "gateway-id")
        store.set(try JSONEncoder().encode(legacy), forKey: CustomProvider.defaultsKey)
        store.set("oPeNaI", forKey: "provider")
        store.set("gateway-id", forKey: "model")

        let s = AppState(store: store)
        s.keyIsSaved = { _ in false }
        s.applyBrainSettings = {}
        #expect(s.provider == "OpenAI")  // canonical built-in label, not "oPeNaI"
        #expect(s.model == "gpt-6-luna")  // built-in default, not the old custom model
        #expect(s.providerSpec == "openai:gpt-6-luna")
        #expect(s.recipients(includeLive: false) == ["OpenAI"])
        #expect(store.string(forKey: "provider") == "OpenAI")
        #expect(store.string(forKey: "model") == "gpt-6-luna")
        #expect(s.customProvider?.name == "oPeNaI (custom)")
        let pickerNames = s.availableProviders.map(\.name)
        #expect(pickerNames.filter { $0.caseInsensitiveCompare("OpenAI") == .orderedSame }.count == 1)
        #expect(pickerNames.contains("oPeNaI (custom)"))
        // The renamed slot still works when explicitly selected, with its own model.
        #expect(BrainLaunch.spec(provider: "oPeNaI (custom)", model: "gateway-id", custom: s.customProvider)
            == "custom:gateway-id")
    }

    @Test func restoreCanonicalizesOnlyTheCaseOfAnOrdinarySavedProvider() throws {
        let suite = "ai.freefall.app.custom-provider-case-\(UUID().uuidString)"
        KeychainStore.service = "ai.freefall.custom-provider-case-tests"
        AppState.keyPresence.clear()
        let store = try #require(UserDefaults(suiteName: suite))
        defer { store.removePersistentDomain(forName: suite) }
        store.set("openai", forKey: "provider")
        store.set("gpt-6-luna", forKey: "model")

        let s = AppState(store: store)
        s.keyIsSaved = { _ in false }
        s.applyBrainSettings = {}
        #expect(s.provider == "OpenAI")
        #expect(s.model == "gpt-6-luna")
        #expect(store.string(forKey: "provider") == "OpenAI")
    }

    @Test func updatingAndRemovingTheSlotKeepsTheSelectionConsistent() {
        let (s, store) = state()
        s.keyIsSaved = { _ in true }
        s.saveCustomProvider(Self.groq)
        s.chooseModel("Groq")
        let renamed = CustomProvider(name: "Groq Cloud", baseURL: "https://api.groq.com/openai/v1",
                                     defaultModel: "qwen/qwen3-32b")
        s.saveCustomProvider(renamed)
        #expect(s.provider == "Groq Cloud")
        #expect(s.model == "qwen/qwen3-32b")  // followed the old default model
        #expect(CustomProvider.load(from: store) == renamed)
        s.removeCustomProvider()
        #expect(s.customProvider == nil && CustomProvider.load(from: store) == nil)
        #expect(s.provider == ModelChoice.defaultProvider)
        #expect(s.availableProviders.count == BrainLaunch.providers.count)
    }
}
