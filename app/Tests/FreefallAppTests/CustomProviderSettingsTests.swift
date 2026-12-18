import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

/// Settings > Models must list the `[providers.<name>]` tables in the brain's
/// config file, and say what is wrong with one whose key cannot be used.
@MainActor
@Suite(.serialized) struct CustomProviderSettingsTests {
    let config = """
        [providers.BANSOS-GRATIS]
        adapter = "openai-compatible"
        base_url = "https://bansos.gratis/v1"
        key = "BANSOS_GRATIS_KEY"
        model = "claude-fable-5.2"

        [providers.localbox]
        adapter = "ollama"
        base_url = "http://127.0.0.1:11434/v1"
        """

    /// A state for a test that runs inside `withState`, which is what puts
    /// `text` in place of this machine's own config.
    func state(config text: String?) throws -> AppState {
        let suite = "ai.freefall.app.custom-provider-tests"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store)
        s.keyIsSaved = { _ in false }
        return s
    }

    /// Run `body` with `text` as the config, and reset the override after:
    /// it is process-wide, and other suites read BrainLaunch.providers too.
    func withState<T>(config text: String, _ body: (AppState) throws -> T) throws -> T {
        try BrainLaunch.withConfig(text) { try body(try state(config: text)) }
    }

    @Test func theProviderPickerListsTheConfigTables() throws {
        try withState(config: config) { s in
        let names = s.providerChoices.map(\.name)
        #expect(names.contains("BANSOS-GRATIS"))
        #expect(names.contains("localbox"))
        #expect(names.contains("OpenRouter"))  // the built-ins are still there
        #expect(names.first == "OpenRouter")
        #expect(names.last == "localbox")  // custom ones after the built-ins
        }
    }

    @Test func aCustomChoiceSendsItsLowercaseNameAndItsOwnModel() throws {
        try withState(config: config) { s in
            s.chooseModel("BANSOS-GRATIS")
            #expect(s.provider == "BANSOS-GRATIS")
            #expect(s.providerSpec == "bansos-gratis:claude-fable-5.2")
        }
    }

    @Test func aChoiceTheConfigNoLongerDefinesStaysVisible() throws {
        try withState(config: config) { s in
            s.provider = "vanished"  // the saved choice, its table deleted since
            #expect(s.providerChoices.map(\.name).contains("vanished"))
            s.provider = "BANSOS-GRATIS"
            #expect(!s.providerChoices.map(\.name).contains("vanished"))
        }
    }

    @Test func theNoteNamesTheURLAndTheKeyToSave() throws {
        try withState(config: config) { s in
            s.chooseModel("BANSOS-GRATIS")
            let note = try #require(s.customProviderNote)
            #expect(note.contains("https://bansos.gratis/v1"))
            #expect(note.contains("BANSOS_GRATIS_KEY"))
            #expect(note.contains("not saved yet"))

            s.keyIsSaved = { $0 == "BANSOS_GRATIS_KEY" }
            #expect(s.customProviderNote?.contains("is saved in your login Keychain") == true)

            s.chooseModel("OpenRouter")
            #expect(s.customProviderNote == nil)  // a built-in provider has no such note
        }
    }

    @Test func aPastedKeyIsReportedAsTheProblemItIs() throws {
        try withState(config: """
            [providers.gw]
            adapter = "openai-compatible"
            base_url = "https://gw.example.com/v1"
            key = "sk-live-9f8e7d6c5b4a39281706f5e4d3c2b1a0"
            """) { s in
            s.chooseModel("gw")
            let note = try #require(s.customProviderNote)
            #expect(note.contains("cannot use its key"))
            #expect(!note.contains("9f8e7d6c"))  // never echo the value
            // The provider is still listed and still selectable: the user
            // needs to see which table is wrong.
            #expect(s.providerChoices.map(\.name).contains("gw"))
        }
    }

    @Test func theSelectedCustomKeyCanBeStoredFromSettings() throws {
        try withState(config: config) { s in
            s.chooseModel("BANSOS-GRATIS")
            #expect(s.selectedCustomKeyAccount == "BANSOS_GRATIS_KEY")
            s.chooseModel("OpenRouter")
            #expect(s.selectedCustomKeyAccount == nil)
        }
    }

    @Test func theCustomKeyReachesOnlyTheBrainTheAppStarts() throws {
        try BrainLaunch.withConfig("""
            [providers.BANSOS-GRATIS]
            adapter = "openai-compatible"
            base_url = "https://bansos.gratis/v1"
            key = "BANSOS_GRATIS_KEY"
            """) {
            let gw = try #require(BrainLaunch.providers.first { $0.name == "BANSOS-GRATIS" })
            // The brain gets this variable, so the table's key reaches it like any
            // built-in provider's does (BrainLaunch.brainKeyAccounts).
            #expect(BrainLaunch.brainKeyAccounts(provider: "BANSOS-GRATIS", liveProvider: "")
                == ["BANSOS_GRATIS_KEY", "OPENAI_API_KEY"])
            #expect(gw.keyAccount == "BANSOS_GRATIS_KEY")
            // And its spec is what the app passes as --app-provider.
            #expect(BrainLaunch.spec(provider: gw, model: "claude-fable-5.2") == "bansos-gratis:claude-fable-5.2")
        }
    }
}

/// The in-app fix for a pasted key: one click stores the secret under the
/// suggested env name and names that variable in the table.
@MainActor
@Suite(.serialized) struct PastedKeyFixSettingsTests {
    func testStore() -> UserDefaults {
        let suite = "ai.freefall.app.pasted-key-tests"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        return store
    }

    let pasted = """
        [providers.BANSOS-GRATIS]
        adapter = "openai-compatible"
        base_url = "https://bansos.gratis/v1"
        key = "sk-live-secretvalue1234"
        model = "gpt-6.3-astra"
        """

    @Test func oneClickStoresTheKeyAndRenamesTheVariableInTheTable() throws {
        var text = pasted
        var saved: [(value: String, account: String)] = []
        try BrainLaunch.withConfig(pasted) {
            let s = AppState(store: testStore())
            s.chooseModel("BANSOS-GRATIS")
            s.keyIsSaved = { _ in false }
            s.saveKey = { value, account in saved.append((value, account)); return true }
            s.rewritePastedKey = { name, envName in
                guard let fixed = BrainLaunch.replacingPastedKey(in: text, provider: name, with: envName) else { return false }
                text = fixed
                return true
            }
            #expect(s.customProviderNote?.contains("Save pasted key as BANSOS_GRATIS_KEY") == true)
            #expect(s.fixPastedCustomProviderKey())
            #expect(saved.first?.account == "BANSOS_GRATIS_KEY")
            #expect(saved.first?.value == "sk-live-secretvalue1234")
            #expect(text.contains("key = \"BANSOS_GRATIS_KEY\""))
            #expect(!text.contains("sk-live-secretvalue1234"))
            // The fixed table: no error, the provider carries the new key name.
            let fixed = BrainLaunch.customProviders(configText: text)
            #expect(fixed.first(where: { $0.name == "BANSOS-GRATIS" })?.keyAccount == "BANSOS_GRATIS_KEY")
            #expect(fixed.first(where: { $0.name == "BANSOS-GRATIS" })?.keyError == nil)
        }
    }

    @Test func aFailedKeychainSaveLeavesTheTableAlone() throws {
        var wrote = false
        try BrainLaunch.withConfig(pasted) {
            let s = AppState(store: testStore())
            s.chooseModel("BANSOS-GRATIS")
            s.saveKey = { (_: String, _: String) in false }
            s.rewritePastedKey = { _, _ in wrote = true; return true }
            #expect(!s.fixPastedCustomProviderKey())
            #expect(!wrote)
        }
    }
}
