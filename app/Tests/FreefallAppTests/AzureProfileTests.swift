import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@MainActor
@Suite(.serialized) struct AzureProfileTests {
    @Test func pickerRestoresProviderModelsAndActiveAzureFields() {
        let suite = "ai.freefall.provider-picker-\(UUID())"
        let store = UserDefaults(suiteName: suite)!
        defer { store.removePersistentDomain(forName: suite) }
        store.set("OpenAI", forKey: "provider")
        store.set("saved-model", forKey: "model")
        store.set("https://openai.example/v1", forKey: "openAIBaseURL")
        let state = AppState(store: store)
        state.applyBrainSettings = {}
        #expect(state.saveAzureProfile(id: "default", name: "Work", endpoint: "https://work.example",
                                       deployment: "luna", key: "", transcription: "speech"))
        state.chooseModel("Gemini")
        state.model = "custom-gemini"
        state.chooseModel("Azure")
        let restored = AppState(store: store)
        restored.applyBrainSettings = {}
        restored.chooseModel("OpenAI")
        #expect(restored.model == "saved-model")
        #expect(restored.openAIBaseURL == "https://openai.example/v1")
        restored.chooseModel("Gemini")
        #expect(restored.model == "custom-gemini")
        restored.chooseModel("Azure")
        #expect(restored.model == "luna")
        #expect(restored.activeAzureProfile.transcription == "speech")
        #expect(restored.azureBaseURL == "https://work.example/openai/v1")
    }

    @Test func migratesOldConfigurationAndRetainsItsKeychainAccount() {
        let suite = "ai.freefall.azure-migration-\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set("Azure", forKey: "provider")
        defaults.set("legacy-deployment", forKey: "model")
        defaults.set("https://legacy.example/openai/v1", forKey: "azureBaseURL")
        let state = AppState(store: defaults)
        #expect(state.azureProfiles.count == 1)
        #expect(state.activeAzureProfile.keyAccount == "AZURE_OPENAI_API_KEY")
        #expect(state.azureBaseURL == "https://legacy.example/openai/v1")
        #expect(state.model == "legacy-deployment")
    }

    @Test func configurationsKeepSeparateKeysAndRestoreSelection() throws {
        let suite = "ai.freefall.azure-profiles-\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let state = AppState(store: defaults)
        var changes = 0
        state.applyBrainSettings = { changes += 1 }
        var stored: [String: String] = [:]
        func save(_ key: String, _ account: String) -> Bool { stored[account] = key; return true }
        state.keyIsSaved = { stored[$0] != nil }
        #expect(state.saveAzureProfile(id: "default", name: "Work", endpoint: "https://work.example",
                                       deployment: "work-model", key: "work-key", transcription: "speech", persistKey: save))
        let work = state.activeAzureProfile
        #expect(state.saveAzureProfile(id: nil, name: "Personal", endpoint: "https://personal.example/openai/v1",
                                       deployment: "personal-model", key: "personal-key", persistKey: save))
        let personal = state.activeAzureProfile
        #expect(work.keyAccount != personal.keyAccount)
        #expect(state.providerKeyIsSaved(AzureProfile.keyEnvironment))
        #expect(state.azureBaseURL == "https://personal.example/openai/v1")
        #expect(state.providerSpec == "azure:personal-model")
        #expect(state.brainArguments.isEmpty)
        func keys() -> [String: String] {
            AzureProfile.brainKeys(accounts: state.brainAccounts, keyAccount: state.activeAzureProfile.keyAccount) { accounts in
                stored.filter { accounts.contains($0.key) }
            }
        }
        #expect(keys() == [AzureProfile.keyEnvironment: "personal-key"])
        state.selectAzureProfile(work.id)
        #expect(state.providerSpec == "azure:work-model")
        #expect(state.azureBaseURL == "https://work.example/openai/v1")
        #expect(keys() == [AzureProfile.keyEnvironment: "work-key"])
        #expect(changes == 3)
        let restored = AppState(store: defaults)
        #expect(restored.activeAzureProfile == work)
        #expect(restored.azureProfiles.count == 2)
        #expect(restored.model == "work-model")
        #expect(restored.brainArguments.starts(with: ["--stt", "azure:speech"]))
        if restored.deciderSpec == nil {
            #expect(restored.brainArguments.suffix(2) == ["--decider", "structured:azure:work-model"])
        }
        restored.applyBrainSettings = {}
        restored.voiceLocal = true
        #expect(restored.brainArguments.starts(with: ["--stt", "whisper-local"]))
        let metadata = try #require(defaults.data(forKey: "azureProfiles"))
        let text = String(decoding: metadata, as: UTF8.self)
        #expect(!text.contains("work-key") && !text.contains("personal-key"))
        #expect(!state.saveAzureProfile(id: nil, name: "Personal", endpoint: "https://example.org", deployment: "model",
                                        key: "different-key", persistKey: save))
        #expect(!state.saveAzureProfile(id: nil, name: "Failed", endpoint: "https://example.org", deployment: "model",
                                        key: "failed-key", persistKey: { _, _ in false }))
        #expect(state.activeAzureProfile == work && state.azureProfiles.count == 2)
        #expect(state.removeAzureProfile(work.id, removeKey: { stored.removeValue(forKey: $0) != nil }))
        #expect(state.activeAzureProfile == personal)
        #expect(keys() == [AzureProfile.keyEnvironment: "personal-key"])
        #expect(stored[work.keyAccount] == nil && stored[personal.keyAccount] == "personal-key")
    }

    @Test func switchesRunningBrainToLatestConfiguration() {
        let suite = "ai.freefall.azure-running-\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let state = AppState(store: defaults)
        state.applyBrainSettings = {}
        #expect(state.saveAzureProfile(id: "default", name: "First", endpoint: "https://first.example",
                                       deployment: "first", key: "", persistKey: { _, _ in false }))
        let first = state.activeAzureProfile
        #expect(state.saveAzureProfile(id: nil, name: "Second", endpoint: "https://second.example",
                                       deployment: "second", key: "", persistKey: { _, _ in false }))
        let second = state.activeAzureProfile
        state.onboarded = true
        state.autoStartBrain = true
        state.brainURL = "ws://127.0.0.1:8765/v1/session"
        state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false) + ["the Azure endpoint at first.example"]))
        state.brainIsRunning = { true }
        var launches: [String] = []
        state.ensureBrain = { _, _ in
            launches.append(state.brainProviderSpec + " " + (state.azureBaseURL ?? ""))
        }
        state.applyBrainSettings = { state.brainSettingsChanged() }
        state.selectAzureProfile(first.id)
        state.selectAzureProfile(second.id)
        #expect(launches == ["azure:first https://first.example/openai/v1", "azure:second https://second.example/openai/v1"])
        #expect(state.activeAzureProfileID == second.id)
    }

}
