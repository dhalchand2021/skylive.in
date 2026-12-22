import Foundation
import Testing
@testable import FreefallCore

/// LiteLLM: the user's own proxy. Address, virtual key and model id all come
/// from the user, so none of it may be picked for them, and the disclosure
/// names the proxy (it passes the request on to whichever model it routes to).
@Suite struct LiteLLMProviderTests {
    @Test func theSpecIsTheUsersModelIdOnTheLiteLLMVendor() {
        let p = BrainLaunch.provider(named: "LiteLLM")
        #expect(p.vendor == "litellm" && p.keyAccount == "LITELLM_API_KEY" && p.needsAddress)
        #expect(BrainLaunch.spec(provider: "LiteLLM", model: " my-model ") == "litellm:my-model")
        #expect(BrainLaunch.keyAccounts.contains("LITELLM_API_KEY"))
        #expect(BrainLaunch.baseURLEnv(vendor: "litellm") == "FREEFALL_LITELLM_BASE_URL")
    }

    @Test func aClearedAddressLeavesNothingOfTheLastOneForTheNextLaunch() {
        let name = "FREEFALL_LITELLM_BASE_URL"
        for inherited in [nil, "https://inherited.example.com/v1"] {
            var env = inherited.map { [name: $0, "PATH": "/usr/bin"] } ?? ["PATH": "/usr/bin"]
            for typed in ["https://a.example.com/v1", "https://b.example.com/v1", nil] {
                env = BrainLaunch.environment(env, vendor: "litellm", address: typed, inherited: inherited)
                #expect(env[name] == (typed ?? inherited))  // set, changed, cleared: one instance throughout
                #expect(env["PATH"] == "/usr/bin")
            }
        }
    }

    @Test func theKeyIsCheckedAtTheAddressTheUserTypedAndNowhereElse() throws {
        // No address: nothing to check and the key goes nowhere.
        #expect(KeyCheck.plan(provider: "LiteLLM", key: "sk-virtual") == .none)
        #expect(KeyCheck.plan(provider: "LiteLLM", key: "sk-virtual", baseURL: " / ") == .none)
        guard case .send(let r, let custom) = KeyCheck.plan(provider: "LiteLLM", key: "sk-virtual",
                                                            baseURL: "https://llm.example.com/v1/") else {
            Issue.record("expected a request")
            return
        }
        #expect(custom)  // a proxy that gives no usable answer is saved as not verified, not blocked
        #expect(r.url?.absoluteString == "https://llm.example.com/v1/models")
        #expect(r.value(forHTTPHeaderField: "Authorization") == "Bearer sk-virtual")
        // An address the brain would refuse never receives the key.
        #expect(KeyCheck.plan(provider: "LiteLLM", key: "k", baseURL: "http://llm.example.com/v1") == .saveUnchecked)
        #expect(KeyCheck.plan(provider: "LiteLLM", key: "k", baseURL: "http://127.0.0.1:4000/v1") != .saveUnchecked)
    }

    @Test func theDisclosureNamesTheProxyEvenOnThisMac() {
        let remote = Disclosure.recipients(provider: "LiteLLM", model: "m", liveProvider: nil, openAIKey: false,
                                           baseURL: { $0 == "litellm" ? "https://llm.example.com/v1" : nil })
        #expect(remote == ["the LiteLLM server at llm.example.com"])
        let loopback = Disclosure.recipients(provider: "LiteLLM", model: "m", liveProvider: nil, openAIKey: false,
                                             baseURL: { $0 == "litellm" ? "http://127.0.0.1:4000/v1" : nil })
        #expect(loopback == ["the LiteLLM server at 127.0.0.1"])  // it may forward to a cloud model
        #expect(Disclosure.recipients(provider: "LiteLLM", model: "m", liveProvider: nil, openAIKey: false)
                == ["the LiteLLM server set in the brain's config"])
        #expect(Disclosure.recipient(spec: "litellm:m", baseURL: { _ in "https://llm.example.com/v1" })
                == "the LiteLLM server at llm.example.com")
        #expect(Disclosure.notesRecipient(provider: "LiteLLM", model: "m", localBaseURL: nil,
                                          liteLLMBaseURL: "https://llm.example.com/v1")
                == "the LiteLLM server at llm.example.com")
    }

    @Test func theKeyIsOptionalBecauseAProxyWithoutAMasterKeyNeedsNone() {
        #expect(!ModelChoice.needsRealModel(provider: "LiteLLM", keySaved: { _ in false }))
        #expect(ModelChoice.offer(provider: "LiteLLM", chatgpt: .unchecked, keySaved: { _ in false }) == nil)
        #expect(ModelChoice.needsRealModel(provider: "OpenAI", keySaved: { _ in false }))  // others unchanged
    }

    @Test func aSavedKeyNeverPicksLiteLLMForTheUser() {
        let onlyLiteLLM: (String) -> Bool = { $0 == "LITELLM_API_KEY" }
        let first = ModelChoice.firstWorking(keySaved: onlyLiteLLM, chatgpt: .unchecked, ollamaModels: [])
        #expect(first.provider == "Demo")  // no address or model yet: it needs the user's own choice
        #expect(ModelChoice.providerAfterSavingKey(current: "Demo", account: "LITELLM_API_KEY") == nil)
        let offer = ModelChoice.offer(provider: "Demo", chatgpt: .unchecked, keySaved: onlyLiteLLM)
        #expect(offer?.provider == nil)
    }
}
