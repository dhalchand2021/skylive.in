import Foundation
import Testing
@testable import FreefallCore

/// A provider the user names in `[providers.<name>]` in the brain's config
/// file must reach Settings > Models, produce a `name:model` spec, and be
/// named by its own address in the disclosure. The app never reads a key.
@Suite struct CustomProviderTests {
    static let config = """
        # a comment line
        [providers.BANSOS-GRATIS]
        adapter = "openai-compatible"   # also ollama | lmstudio | vllm
        base_url = "https://bansos.gratis/v1"
        key = "BANSOS_GRATIS_KEY"
        model = "claude-fable-5.2"

        [providers.localbox]
        adapter = "ollama"
        base_url = "http://127.0.0.1:11434/v1"

        [providers.openai]
        adapter = "openai-compatible"
        base_url = "https://shadowed.example.com/v1"

        [providers.pasted]
        adapter = "openai-compatible"
        base_url = "https://x.example.com/v1"
        key = "sk-live-secretvalue1234"

        [other]
        key = "NOT_A_PROVIDER"
        """

    @Test func aTableLastInTheFileIsStillAProvider() {
        let text = """
            [providers.BANSOS-GRATIS]
            adapter = "openai-compatible"
            base_url = "https://bansos.gratis/v1"
            key = "BANSOS_GRATIS_KEY"
            model = "claude-fable-5.2"

            [providers.localbox]
            adapter = "ollama"
            base_url = "http://127.0.0.1:11434/v1"
            """
        let rows = BrainLaunch.customTables(configText: text)
        #expect(rows.map(\.name) == ["BANSOS-GRATIS", "localbox"])
        #expect(rows.last?.baseURL == "http://127.0.0.1:11434/v1")
    }

    @Test func everyTableWithAURLIsAProvider() {
        let rows = BrainLaunch.customTables(configText: Self.config)
        #expect(rows.map(\.name) == ["BANSOS-GRATIS", "localbox", "openai", "pasted"])
        let gw = rows[0]
        #expect(gw.adapter == "openai-compatible")
        #expect(gw.baseURL == "https://bansos.gratis/v1")
        #expect(gw.key == "BANSOS_GRATIS_KEY")
        #expect(gw.model == "claude-fable-5.2")
    }

    @Test func aPastedKeyIsNeverAKeyAccount() {
        // The brain refuses a secret in `key`; the app must not offer it as an
        // env var name either, or the app would store a secret under it.
        let pasted = BrainLaunch.customTables(configText: Self.config).first { $0.name == "pasted" }
        #expect(pasted?.key == "")
        // And Settings is told why, so a task failing on a missing key is not
        // the first the user hears of it.
        #expect(pasted?.keyError?.contains("NAME of an environment variable") == true)
        #expect(pasted?.keyError?.contains("sk-live") == false)
    }

    @Test func settingsListHasTheCustomProvidersAndNotTheShadowedOne() {
        let rows = BrainLaunch.customProviders(configText: Self.config)
        #expect(rows.map(\.name) == ["BANSOS-GRATIS", "localbox", "pasted"])  // [providers.openai] shadows a built-in
        let gw = rows[0]
        #expect(gw.vendor == "bansos-gratis")
        #expect(gw.keyAccount == "BANSOS_GRATIS_KEY")
        #expect(gw.custom)
        #expect(gw.baseURL == "https://bansos.gratis/v1")
        #expect(!gw.scripted)
        #expect(BrainLaunch.spec(provider: gw, model: "m") == "bansos-gratis:m")
        #expect(BrainLaunch.spec(provider: gw, model: " ") == "bansos-gratis:claude-fable-5.2")
        // No `model` in the table: the user types one, and a blank stays blank
        // rather than inventing a model the server never heard of.
        let local = rows[1]
        #expect(BrainLaunch.spec(provider: local, model: " ") == "localbox:")
    }

    @Test func aCustomProviderIsNamedByItsOwnAddress() {
        let rows = BrainLaunch.customProviders(configText: Self.config)
        #expect(Disclosure.plannerName(provider: rows[0], model: nil) == "the BANSOS-GRATIS server at bansos.gratis")
        #expect(Disclosure.plannerName(provider: rows[1], model: nil) == nil)  // loopback: stays on this Mac
    }

    @Test func aDeletedTableIsNeverSilentlyAnotherCompany() {
        let gone = BrainLaunch.provider(named: "vanished", custom: [])
        #expect(gone.vendor == "vanished")
        #expect(BrainLaunch.provider(named: "Demo", custom: []).vendor == "fake")
        // The name is the spec prefix, so the brain refuses it instead of
        // another company getting the frames.
        #expect(BrainLaunch.spec(provider: gone, model: "m") == "vanished:m")
    }

    @Test func theListIsBuiltinsThenTheConfigTables() {
        let rows = BrainLaunch.customProviders(configText: Self.config)
        #expect(BrainLaunch.builtinProviders.count == 8)
        #expect(rows.count == 3)
    }
}

/// A pasted key in a custom provider's table: the app's fix names the env var
/// in the table and stores the secret in the Keychain instead.
@Suite struct PastedKeyFixTests {
    let pasted = """
        # my notes
        [providers.BANSOS-GRATIS]
        adapter = "openai-compatible"
        base_url = "https://bansos.gratis/v1"
        key = "sk-live-secretvalue1234"   # pasted
        model = "gpt-6.3-astra"

        [providers.other]
        key = "sk-keep-this"
        """

    @Test func suggestedNameIsTheTableInCaps() {
        #expect(BrainLaunch.suggestedKeyName(for: "BANSOS-GRATIS") == "BANSOS_GRATIS_KEY")
        #expect(BrainLaunch.suggestedKeyName(for: "my.gw 2") == "MY_GW_2_KEY")
        #expect(BrainLaunch.suggestedKeyName(for: "---") == "PROVIDER_KEY")
    }

    @Test func thePastedSecretIsFoundAndNeverEchoed() {
        #expect(BrainLaunch.pastedKey(in: pasted, provider: "bansos-gratis") == "sk-live-secretvalue1234")
        #expect(BrainLaunch.pastedKey(in: pasted, provider: "other") == "sk-keep-this")
        #expect(BrainLaunch.pastedKey(in: pasted, provider: "missing") == nil)
        let fine = "[providers.gw]\nkey = \"GW_KEY\"\n"
        #expect(BrainLaunch.pastedKey(in: fine, provider: "gw") == nil)
    }

    @Test func theFixRewritesOnlyThatKeyLine() throws {
        let fixed = try #require(BrainLaunch.replacingPastedKey(in: pasted, provider: "BANSOS-GRATIS",
                                                                   with: "BANSOS_GRATIS_KEY"))
        #expect(fixed.contains("key = \"BANSOS_GRATIS_KEY\""))
        #expect(!fixed.contains("sk-live-secretvalue1234"))
        #expect(fixed.contains("base_url = \"https://bansos.gratis/v1\""))
        #expect(fixed.contains("# my notes"))
        #expect(fixed.contains("model = \"gpt-6.3-astra\""))
        #expect(fixed.contains("[providers.other]"))
        #expect(fixed.contains("key = \"sk-keep-this\""))
        let rows = BrainLaunch.customTables(configText: fixed)
        #expect(rows.first(where: { $0.name == "BANSOS-GRATIS" })?.key == "BANSOS_GRATIS_KEY")
        #expect(rows.first(where: { $0.name == "BANSOS-GRATIS" })?.keyError == nil)
    }

    @Test func nothingToFixReturnsNil() {
        #expect(BrainLaunch.replacingPastedKey(in: pasted, provider: "missing", with: "X_KEY") == nil)
        let fine = "[providers.gw]\nkey = \"GW_KEY\"\n"
        #expect(BrainLaunch.replacingPastedKey(in: fine, provider: "gw", with: "X_KEY") == nil)
    }
}
