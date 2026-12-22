import Foundation
import Testing
@testable import FreefallCore

/// OpenCode support: one API key, three endpoints (OpenCode Models, Go and a
/// Console provider connection), the plan-aware spec and the key check.
@Suite struct OpenCodeTests {
    @Test func plansUseDifferentVendorsAndEndpoints() {
        #expect(OpenCodePlan.models.vendor == "opencode")
        #expect(OpenCodePlan.go.vendor == "opencode-go")
        #expect(OpenCodePlan.provider.vendor == "opencode-provider")
        #expect(OpenCodePlan.models.detail.contains("https://opencode.ai/inference/openai/v1"))
        #expect(OpenCodePlan.go.detail.contains("https://opencode.ai/inference/go/openai/v1"))
        #expect(OpenCodePlan.provider.detail.contains("https://opencode.ai/inference/custom/"))
        #expect(OpenCode.defaultModel == "claude-haiku-5-5" && OpenCode.keyAccount == "OPENCODE_API_KEY")
    }

    @Test func providerSpecFollowsTheSelectedOpenCodePlan() {
        let p = BrainLaunch.provider(named: "OpenCode")
        #expect(p.vendor == "opencode" && p.keyAccount == "OPENCODE_API_KEY" && p.defaultModel == OpenCode.defaultModel)
        #expect(BrainLaunch.spec(provider: "OpenCode", model: "", openCodePlan: .models) == "opencode:claude-haiku-5-5")
        #expect(BrainLaunch.spec(provider: "OpenCode", model: "kimi-k3", openCodePlan: .go) == "opencode-go:kimi-k3")
        #expect(BrainLaunch.spec(provider: "OpenCode", model: "m", openCodePlan: .provider) == "opencode-provider:m")
        // Other providers ignore the OpenCode plan.
        #expect(BrainLaunch.spec(provider: "OpenAI", model: "m", openCodePlan: .go) == "openai:m")
        #expect(BrainLaunch.brainKeyAccounts(provider: "OpenCode", liveProvider: "gemini-live:x")
            == ["OPENCODE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"])
        #expect(BrainLaunch.keyAccounts.contains(OpenCode.keyAccount))
        #expect(BrainLaunch.providers.map(\.name).contains("OpenCode"))
    }

    @Test func providerConnectionURLAcceptsAnIDOrTheConsoleURL() {
        let base = "https://opencode.ai/inference/custom/conn_abc123"
        #expect(OpenCode.connectionBaseURL("conn_abc123") == base)
        #expect(OpenCode.connectionBaseURL("  \(base)/  ") == base)
        #expect(OpenCode.connectionBaseURL("\(base)/chat/completions") == base)
        // Anything else is refused rather than sending the key to another host.
        for bad in ["", "  ", "http://opencode.ai/inference/custom/conn_x",
                    "https://user:pw@opencode.ai/inference/custom/conn_x",
                    "https://evil.example/inference/custom/conn_x",
                    "https://opencode.ai/inference/openai/v1",
                    "https://opencode.ai/inference/custom/conn_x?x=1",
                    "https://opencode.ai/inference/custom/conn_x/extra",
                    "https://opencode.ai/inference/custom/", "bad id!"] {
            #expect(OpenCode.connectionBaseURL(bad) == nil, "\(bad)")
        }
    }

    @Test func theBrainGetsTheConnectionURLAndOnlyTheOpenCodeKey() {
        let base = ["PATH": "/usr/bin", "OPENCODE_API_KEY": "inherited", "FREEFALL_OPENCODE_PROVIDER_BASE_URL": "https://shell.example"]
        let env = BrainLaunch.childEnvironment(
            base: base, keys: [OpenCode.keyAccount: "oc_sk_fixture"],
            extra: [OpenCode.providerBaseURLEnvVar: "https://opencode.ai/inference/custom/conn_abc"])
        #expect(env[OpenCode.keyAccount] == "oc_sk_fixture")
        #expect(env[OpenCode.providerBaseURLEnvVar] == "https://opencode.ai/inference/custom/conn_abc")
        #expect(env["FREEFALL_APP_KEYS"] == OpenCode.keyAccount)
        // The app's connection URL never gets paired with a stale shell key.
        #expect(BrainLaunch.isInheritedAPIKeyEnv(OpenCode.keyAccount))
        #expect(BrainLaunch.everyKeyAccount(stored: []).contains(OpenCode.keyAccount))
    }

    @Test func disclosureNamesOpenCodeForEveryPlanVendor() {
        for vendor in ["opencode", "opencode-go", "opencode-provider"] {
            #expect(Disclosure.company(vendor: vendor) == "OpenCode", "\(vendor)")
        }
        #expect(Disclosure.recipients(provider: "OpenCode", model: "claude-haiku-5-5", liveProvider: nil,
                                      openAIKey: false) == ["OpenCode"])
        // A hand-started brain reporting any OpenCode plan vendor is still named OpenCode once.
        let specs = ["opencode:claude-haiku-5-5", "opencode-go:kimi-k3", "opencode-provider:deepseek-v4.1-flash"]
        #expect(Disclosure.recipients(provider: "OpenCode", model: "claude-haiku-5-5", liveProvider: nil,
                                      openAIKey: false, brainSpecs: specs) == ["OpenCode"])
        for spec in specs {
            #expect(Disclosure.recipient(spec: spec) == "OpenCode", "\(spec)")
        }
    }

    @Test func keyCheckUsesTheConsoleModelListForAnyPlan() throws {
        for base in [nil, "https://opencode.ai/inference/go/openai/v1", "https://opencode.ai/inference/custom/conn_x"] as [String?] {
            let req = try #require(KeyCheck.request(provider: "OpenCode", key: " oc_sk_test "))
            #expect(req.url?.absoluteString == "https://opencode.ai/console/api/v1/models")
            #expect(req.value(forHTTPHeaderField: "Authorization") == "Bearer oc_sk_test")
            // The base URL override never redirects OpenCode's check to another path.
            guard case .send(let r, false) = KeyCheck.plan(provider: "OpenCode", key: "k", baseURL: base) else {
                Issue.record("unexpected plan for base \(base ?? "nil")"); continue
            }
            #expect(r.url?.absoluteString == "https://opencode.ai/console/api/v1/models")
        }
        #expect(KeyCheck.vendor(provider: "OpenCode") == "opencode")
        #expect(KeyCheck.request(provider: "OpenCode", key: "   ") == nil)
    }

    @Test func modelScanRequestsEachPlansListEndpointWithTheKey() throws {
        let models = try #require(OpenCode.modelsRequest(plan: .models, connectionBaseURL: nil, key: " oc_sk_test "))
        #expect(models.url?.absoluteString == "https://opencode.ai/inference/v1/models")
        #expect(models.value(forHTTPHeaderField: "Authorization") == "Bearer oc_sk_test")
        #expect(models.httpMethod == "GET")
        let go = try #require(OpenCode.modelsRequest(plan: .go, connectionBaseURL: nil, key: "k"))
        #expect(go.url?.absoluteString == "https://opencode.ai/inference/go/v1/models")
        let base = "https://opencode.ai/inference/custom/conn_abc"
        let provider = try #require(OpenCode.modelsRequest(plan: .provider, connectionBaseURL: base, key: "k"))
        #expect(provider.url?.absoluteString == "https://opencode.ai/console/api/v1/models")
        #expect(OpenCode.modelsRequest(plan: .provider, connectionBaseURL: nil, key: "k") == nil)
        #expect(OpenCode.modelsRequest(plan: .models, connectionBaseURL: nil, key: "  ") == nil)
    }

    @Test func parseInferenceModelsKeepsChatModelsAndCapabilities() throws {
        let json = """
        {"object":"list","data":[
          {"id":"zeta","name":"Zeta","type":"chat","modalities":{"input":["text","image/jpeg"]},
           "capabilities":{"tools":{"supported":true}}},
          {"id":"alpha","name":"Alpha","type":"chat","modalities":{"input":["text"]},
           "capabilities":{"tools":{"supported":false}}},
          {"id":"embed","name":"Embed","type":"embedding","modalities":{"input":["text"]}},
          {"id":"novision","type":"chat"}
        ]}
        """
        let models = try OpenCode.parseModels(plan: .models, data: Data(json.utf8))
        #expect(models.map(\.id) == ["alpha", "novision", "zeta"])
        let zeta = try #require(models.first { $0.id == "zeta" })
        #expect(zeta.name == "Zeta" && zeta.vision && zeta.tools && zeta.tags == ["images", "tools"])
        let novision = try #require(models.first { $0.id == "novision" })
        #expect(novision.name == "novision" && !novision.vision && !novision.tools)
    }

    @Test func parseConsoleModelsFiltersAProviderConnection() throws {
        let connection = "https://opencode.ai/inference/custom/conn_abc"
        let json = """
        {
          "opencode": {"id":"opencode","name":"Acme / OpenCode","models":{
            "claude-haiku-5-5":{"id":"claude-haiku-5-5","name":"Claude Haiku 5.5","type":"chat",
              "modalities":{"input":["text","image/png"]},"capabilities":{"tools":{"supported":true}},
              "api":{"chat-completions":{"base_url":"https://opencode.ai/inference/openai/v1"}}}
          }},
          "console-mine": {"id":"console-mine","name":"Acme / Mine","models":{
            "deepseek-v4.1-flash":{"id":"deepseek-v4.1-flash","name":"DeepSeek","type":"chat",
              "modalities":{"input":["text","image/jpeg"]},"capabilities":{"tools":{"supported":true}},
              "api":{"chat-completions":{"base_url":"https://opencode.ai/inference/custom/conn_abc"}}}
          }}
        }
        """
        let all = try OpenCode.parseModels(plan: .provider, data: Data(json.utf8))
        #expect(all.map(\.id) == ["claude-haiku-5-5", "deepseek-v4.1-flash"])
        let filtered = try OpenCode.parseModels(plan: .provider, data: Data(json.utf8), connectionBaseURL: connection)
        #expect(filtered.map(\.id) == ["deepseek-v4.1-flash"])
        let other = try OpenCode.parseModels(plan: .provider, data: Data(json.utf8),
                                             connectionBaseURL: "https://opencode.ai/inference/custom/conn_other")
        #expect(other.isEmpty)
    }

    @Test func parseRejectsNonModelAnswers() {
        #expect(throws: OpenCodeModelsError.noModelList) {
            try OpenCode.parseModels(plan: .models, data: Data("{\"error\":\"nope\"}".utf8))
        }
        #expect(throws: OpenCodeModelsError.notJSON) {
            try OpenCode.parseModels(plan: .models, data: Data("not json".utf8))
        }
    }

    @Test func openCodeKeyShapeIsRedacted() {
        let t = BrainLaunch.redact("bad key oc_sk_AbCdEf0123456789xyz here", secrets: [])
        #expect(!t.contains("oc_sk_") && t == "bad key [redacted] here")
    }

    @Test func openCodeNeedsItsKeyLikeOtherRemoteProviders() {
        #expect(ModelChoice.needsRealModel(provider: "OpenCode", keySaved: { _ in false }))
        #expect(!ModelChoice.needsRealModel(provider: "OpenCode", keySaved: { $0 == OpenCode.keyAccount }))
        #expect(ModelChoice.preselectedModel(provider: "OpenCode", picks: .empty) == OpenCode.defaultModel)
        #expect(BrainLaunch.provider(named: "OpenCode").scripted == false)
    }
}
