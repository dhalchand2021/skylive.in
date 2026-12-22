import Testing
@testable import FreefallApp

@MainActor
struct PlannerSwitchTests {
    @Test func switchingBackToChatGPTRestoresTheChosenModelAfterRelaunch() {
        let state = onboardingState()
        state.provider = "Local"
        state.model = "my-local-model"
        state.setUseChatGPTPlan(true)
        state.model = "my-cloud-model"
        state.live = true
        state.setUseChatGPTPlan(false)
        #expect(!state.live)
        #expect(state.providerSpec == "ollama:my-local-model")
        let reopened = AppState(store: state.defaults)
        reopened.setUseChatGPTPlan(true)
        #expect(reopened.providerSpec == "chatgpt:my-cloud-model")
    }
}
