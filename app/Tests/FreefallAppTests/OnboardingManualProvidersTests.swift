import FreefallCore
import Testing
@testable import FreefallApp

/// Regression (#759): onboarding's Configure manually list was its own
/// hard-coded copy and left out DeepSeek, so a built-in key provider could not
/// be set up there and its key and model fields never showed.

@MainActor
@Test func everyKeyProviderCanBeConfiguredManuallyInOnboarding() {
    let offered = Set(OnboardingView.manualProviders.map(\.value))
    for provider in BrainLaunch.providers where provider.keyAccount != nil {
        #expect(offered.contains(provider.name), "\(provider.name) is missing from Configure manually")
    }
}

@MainActor
@Test func configureManuallyOffersDeepSeek() {
    #expect(OnboardingView.manualProviders.contains { $0.value == "DeepSeek" && $0.title == "DeepSeek" })
}

@MainActor
@Test func everyManualChoiceIsAKnownProvider() {
    let known = Set(BrainLaunch.providers.map(\.name))
    for choice in OnboardingView.manualProviders {
        #expect(known.contains(choice.value), "\(choice.value) is not in BrainLaunch.providers")
    }
}

@MainActor
@Test func manualOpenAIEndpointIsSavedAndUsedForKeyChecks() {
    let state = onboardingState()
    var changes = 0
    state.applyBrainSettings = { changes += 1 }
    let original = state.brainBaseURL(vendor: "openai")
    let base = "http://127.0.0.1:8080/v1/"
    state.setOpenAIBaseURL(base)
    let restored = AppState(store: state.defaults)
    let url = restored.brainBaseURL(vendor: "openai")
    #expect(url == base)
    guard case .send(let request, true) = KeyCheck.plan(provider: "OpenAI", key: "test", baseURL: url)
    else { Issue.record("Expected custom endpoint check"); return }
    #expect(request.url?.absoluteString == base + "models")
    for invalid in ["bad", "https://user:pass@example.org", "https://example.org/?key=secret", "https://example.org#fragment"] {
        state.setOpenAIBaseURL(invalid)
        #expect(state.openAIBaseURL == base)
    }
    state.setOpenAIBaseURL("")
    #expect(state.brainBaseURL(vendor: "openai") == original)
    #expect(changes == 2)
}

@Test func localPlannerDisclosesOnlyActiveOpenAIEndpointAndRequiresNewConsent() {
    func recipients(_ host: String, key: Bool) -> [String] {
        Disclosure.recipients(provider: "Local", liveProvider: nil, openAIKey: key,
                              baseURL: { $0 == "openai" ? "https://\(host)/v1" : nil })
    }
    let endpoint = "the OpenAI endpoint at first.example"
    #expect(!recipients("first.example", key: false).contains(endpoint))
    let active = recipients("first.example", key: true)
    #expect(active.filter { $0 == endpoint }.count == 1)
    #expect(active.filter { $0 == "OpenAI" }.count == 1)
    var consent = Disclosure.Consent()
    consent.accept(active)
    #expect(consent.covers(active))
    #expect(!consent.covers(recipients("second.example", key: true)))
}
