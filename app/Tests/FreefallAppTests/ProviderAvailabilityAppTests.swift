import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// Settings > Models' availability list: every provider checked when the pane
/// opens, and a stub network so no test touches the real one.
@MainActor
@Suite(.serialized) struct ProviderAvailabilityAppTests {
    func state() -> AppState {
        let suite = "ai.freefall.app.availability-tests"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store)
        s.keyIsSaved = { $0 == "OPENAI_API_KEY" }
        s.brainKeys = { accounts in
            Dictionary(uniqueKeysWithValues: accounts.filter { $0 == "OPENAI_API_KEY" }.map { ($0, "sk-test") })
        }
        s.chatgptSignIn = .missing
        s.availabilitySend = { req in
            req.url?.host == "api.openai.com" ? 200 : nil
        }
        return s
    }

    func settled(_ s: AppState) async {
        let deadline = Date().addingTimeInterval(2)
        while Date() < deadline {
            let checking = s.providerAvailability.values.contains(.checking)
            if !checking, !s.providerAvailability.isEmpty { return }
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
    }

    @Test func everyProviderGetsAStatusAndTheKeyedOneIsAsked() async {
        let s = state()
        s.refreshProviderAvailability()
        await settled(s)
        #expect(s.providerAvailability["OpenAI"] == .ready)
        #expect(s.providerAvailability["Anthropic"]?.summary == "No ANTHROPIC_API_KEY key saved")
        #expect(s.providerAvailability["Demo"]?.summary == "Demo: scripted model, no network")
        #expect(s.providerAvailability[ChatGPTPlan.providerName] == .off(ChatGPTPlan.SignIn.missing.summary))
        #expect(s.providerAvailability["Local"] == .failed("No answer from the provider"))
        for p in s.providerChoices { #expect(s.providerAvailability[p.name] != nil, "\(p.name) has no status") }
    }

    @Test func aRefusedKeyIsAFailure() async {
        let s = state()
        s.availabilitySend = { _ in 401 }
        s.refreshProviderAvailability()
        await settled(s)
        #expect(s.providerAvailability["OpenAI"] == .failed("The provider refused the key"))
    }
}
