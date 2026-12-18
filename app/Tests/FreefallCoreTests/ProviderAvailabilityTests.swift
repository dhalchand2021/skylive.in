import Foundation
import Testing
@testable import FreefallCore

/// What Settings > Models shows for each provider: one free models-list
/// request when a key is saved, the plain reason otherwise.
@Suite struct ProviderAvailabilityTests {
    let openAI = BrainLaunch.provider(named: "OpenAI")
    let local = BrainLaunch.provider(named: "Local")

    @Test func aSavedKeyProviderIsAskedWithItsKeyInAHeader() throws {
        let c = try #require(ProviderAvailability.check(for: openAI, key: " sk-test ", keySaved: true))
        #expect(c.request.httpMethod == "GET")
        #expect(c.request.url?.absoluteString == "https://api.openai.com/v1/models")
        #expect(c.request.value(forHTTPHeaderField: "Authorization") == "Bearer sk-test")
        #expect(!(c.request.url?.absoluteString.contains("sk-test") ?? true))
    }

    @Test func noKeyNoRequestAndThePlainReason() {
        #expect(ProviderAvailability.check(for: openAI, key: nil, keySaved: false) == nil)
        #expect(ProviderAvailability.statusWithoutRequest(for: openAI, keySaved: false, chatgpt: .unchecked)
                == .off("No OPENAI_API_KEY key saved"))
        #expect(ProviderAvailability.statusWithoutRequest(for: openAI, keySaved: true, chatgpt: .unchecked) == nil)
    }

    @Test func demoAndChatGPTNeedNoRequest() {
        let demo = BrainLaunch.provider(named: "Demo")
        #expect(ProviderAvailability.check(for: demo, key: nil, keySaved: true) == nil)
        #expect(ProviderAvailability.statusWithoutRequest(for: demo, keySaved: true, chatgpt: .unchecked)?.summary
                == "Demo: scripted model, no network")
        let plan = BrainLaunch.provider(named: ChatGPTPlan.providerName)
        #expect(ProviderAvailability.check(for: plan, key: nil, keySaved: true) == nil)
        #expect(ProviderAvailability.statusWithoutRequest(for: plan, keySaved: true, chatgpt: .chatgpt) == .ready)
        #expect(ProviderAvailability.statusWithoutRequest(for: plan, keySaved: true, chatgpt: .missing) != .ready)
    }

    @Test func localAsksItsLoopbackModelsList() throws {
        let c = try #require(ProviderAvailability.check(for: local, key: nil, keySaved: true, baseURL: nil))
        #expect(c.request.url?.absoluteString == "http://127.0.0.1:11434/v1/models")
        #expect(c.request.value(forHTTPHeaderField: "Authorization") == nil)
    }

    @Test func verdictsBecomeStatuses() {
        #expect(ProviderAvailability.status(http: 200) == .ready)
        #expect(ProviderAvailability.status(http: 429) == .limited)
        #expect(ProviderAvailability.status(http: 401) == .failed("The provider refused the key"))
        #expect(ProviderAvailability.status(http: nil) == .failed("No answer from the provider"))
        #expect(ProviderAvailability.status(http: 500, custom: true).summary.contains("not verified"))
    }

    @Test func aCustomProviderIsAskedAtItsOwnURLWithItsBearerKey() throws {
        let p = BrainLaunch.Provider(name: "BANSOS", vendor: "bansos", keyAccount: "BANSOS_KEY", defaultModel: "m",
                                     keyHint: "", custom: true, baseURL: "https://bansos.gratis/v1")
        let c = try #require(ProviderAvailability.check(for: p, key: "k", keySaved: true))
        #expect(c.request.url?.absoluteString == "https://bansos.gratis/v1/models")
        #expect(c.request.value(forHTTPHeaderField: "Authorization") == "Bearer k")
        // No saved key: not asked.
        #expect(ProviderAvailability.check(for: p, key: nil, keySaved: false) == nil)
        // A cleartext URL off this Mac the brain refuses never gets the key.
        let bad = BrainLaunch.Provider(name: "bad", vendor: "bad", keyAccount: nil, defaultModel: "", keyHint: "",
                                       custom: true, baseURL: "http://10.0.0.5:8000/v1")
        #expect(ProviderAvailability.check(for: bad, key: "k", keySaved: true) == nil)
    }
}
