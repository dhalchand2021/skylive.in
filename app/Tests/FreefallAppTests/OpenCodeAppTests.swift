import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// The OpenCode plan picker in AppState: saved settings, the provider spec
/// passed to the brain and the connection URL in its environment.
@MainActor
@Suite struct OpenCodeAppTests {
    func state(_ suite: String = "ai.freefall.app.opencode-tests") -> (AppState, UserDefaults) {
        KeychainStore.service = "ai.freefall.opencode-tests"
        AppState.keyPresence.clear()
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store)
        s.keyIsSaved = { $0 == OpenCode.keyAccount }
        s.applyBrainSettings = {}
        return (s, store)
    }

    @Test func defaultPlanIsOpenCodeModels() {
        let (s, _) = state()
        s.chooseModel("OpenCode")
        #expect(s.provider == "OpenCode")
        #expect(s.openCodePlan == .models)
        #expect(s.providerSpec == "opencode:claude-haiku-5-5")
        #expect(s.brainExtraEnvironment.isEmpty)
        #expect(s.recipients(includeLive: false) == ["OpenCode"])
    }

    @Test func selectingGoAndAProviderConnectionChangesTheSpecAndEnvironment() {
        let (s, store) = state()
        s.chooseModel("OpenCode")
        s.model = "kimi-k3"
        s.openCodePlan = .go
        #expect(s.providerSpec == "opencode-go:kimi-k3")
        #expect(store.string(forKey: "opencodePlan") == "go")
        s.openCodePlan = .provider
        s.openCodeProviderURL = "https://opencode.ai/inference/custom/conn_abc123/"
        #expect(s.providerSpec == "opencode-provider:kimi-k3")
        #expect(s.brainExtraEnvironment == [OpenCode.providerBaseURLEnvVar: "https://opencode.ai/inference/custom/conn_abc123"])
        s.openCodeProviderURL = "conn_abc123"
        #expect(s.brainExtraEnvironment == [OpenCode.providerBaseURLEnvVar: "https://opencode.ai/inference/custom/conn_abc123"])
        s.openCodeProviderURL = "https://evil.example/custom/conn_abc123"
        #expect(s.brainExtraEnvironment.isEmpty)
        // Another provider never receives the OpenCode connection URL.
        s.chooseModel("OpenAI")
        #expect(s.brainExtraEnvironment.isEmpty)
        #expect(s.providerSpec == "openai:gpt-6-luna")
    }

    @Test func scanningRequiresAKeyAndListsAllChatModels() {
        let (s, _) = state()
        s.chooseModel("OpenCode")
        s.openCodeKey = { nil }
        s.scanOpenCodeModels()
        #expect(s.openCodeModelsState == .missingKey && s.openCodeModels.isEmpty)
        s.openCodeKey = { "oc_sk_fixture" }
        var requests: [URLRequest] = []
        s.openCodeSend = { request, done in
            requests.append(request)
            let body = """
            {"object":"list","data":[
              {"id":"claude-haiku-5-5","name":"Claude Haiku 5.5","type":"chat",
               "modalities":{"input":["text","image/png"]},"capabilities":{"tools":{"supported":true}}},
              {"id":"kimi-k3","name":"Kimi K3","type":"chat","modalities":{"input":["text"]}},
              {"id":"embed","type":"embedding"}
            ]}
            """
            done(Data(body.utf8), 200)
        }
        s.scanOpenCodeModels()
        #expect(requests.count == 1)
        #expect(requests[0].url?.absoluteString == "https://opencode.ai/inference/v1/models")
        #expect(requests[0].value(forHTTPHeaderField: "Authorization") == "Bearer oc_sk_fixture")
        // The completion is delivered on the main queue by the app.
        let deadline = Date().addingTimeInterval(2)
        while s.openCodeModelsState == .scanning, Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        #expect(s.openCodeModelsState == .loaded)
        #expect(s.openCodeModels.map(\.id) == ["claude-haiku-5-5", "kimi-k3"])
        s.selectOpenCodeModel("kimi-k3")
        #expect(s.model == "kimi-k3" && s.providerSpec == "opencode:kimi-k3")
    }

    @Test func scanReportsHttpErrorsAndTheProviderEndpoint() {
        let (s, _) = state()
        s.chooseModel("OpenCode")
        s.openCodeKey = { "oc_sk_fixture" }
        var requests: [URLRequest] = []
        s.openCodeSend = { request, done in
            requests.append(request)
            done(Data("{}".utf8), requests.count == 1 ? 401 : 200)
        }
        s.scanOpenCodeModels()
        let deadline = Date().addingTimeInterval(2)
        while s.openCodeModelsState == .scanning, Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        if case .failed(let why) = s.openCodeModelsState {
            #expect(why.contains("401"))
        } else {
            Issue.record("expected a 401 failure")
        }
        s.openCodePlan = .provider
        s.openCodeProviderURL = "bad url"
        s.scanOpenCodeModels()
        #expect(requests.count == 1)  // invalid connection URL: nothing is sent
        s.openCodeProviderURL = "conn_abc123"
        s.openCodeSend = { request, done in
            requests.append(request)
            let body = """
            {"console-mine":{"id":"console-mine","models":{
              "deepseek-v4.1-flash":{"id":"deepseek-v4.1-flash","name":"DeepSeek","type":"chat",
                "modalities":{"input":["text","image/jpeg"]},"capabilities":{"tools":{"supported":true}},
                "api":{"chat-completions":{"base_url":"https://opencode.ai/inference/custom/conn_abc123"}}}
            }}}
            """
            done(Data(body.utf8), 200)
        }
        s.scanOpenCodeModels()
        while s.openCodeModelsState == .scanning, Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        #expect(requests.last?.url?.absoluteString == "https://opencode.ai/console/api/v1/models")
        #expect(s.openCodeModelsState == .loaded)
        #expect(s.openCodeModels.map(\.id) == ["deepseek-v4.1-flash"])
        s.selectOpenCodeModel("deepseek-v4.1-flash")
        #expect(s.providerSpec == "opencode-provider:deepseek-v4.1-flash")
    }

    @Test func savedPlanAndConnectionURLLoadAtLaunch() {
        let suite = "ai.freefall.app.opencode-load"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        store.set("OpenCode", forKey: "provider")
        store.set("kimi-k3", forKey: "model")
        store.set("provider", forKey: "opencodePlan")
        store.set("conn_saved", forKey: "opencodeProviderURL")
        let s = AppState(store: store)
        s.applyBrainSettings = {}
        #expect(s.provider == "OpenCode")
        #expect(s.openCodePlan == .provider)
        #expect(s.providerSpec == "opencode-provider:kimi-k3")
        #expect(s.brainExtraEnvironment == [OpenCode.providerBaseURLEnvVar: "https://opencode.ai/inference/custom/conn_saved"])
    }
}
