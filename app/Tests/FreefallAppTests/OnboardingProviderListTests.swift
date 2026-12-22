import FreefallCore
import Testing
@testable import FreefallApp

/// Regression (#759): Configure manually lists its providers by hand, apart
/// from BrainLaunch.providers, and DeepSeek was left out. It could be picked
/// in Settings but not in onboarding, which showed no key field for it.

@MainActor
@Test func everyProviderThatTakesAKeyIsOfferedInOnboarding() {
    for p in BrainLaunch.providers where p.keyAccount != nil {
        #expect(OnboardingView.manualProviders.contains { $0.value == p.name },
                "\(p.name) cannot be picked under Configure manually")
    }
}

/// The page compares the stored name with the provider's name as written
/// (the key field and the data line look it up), so a chip has to carry it.
@MainActor
@Test func everyProviderOfferedInOnboardingIsOneTheAppKnows() {
    for chip in OnboardingView.manualProviders {
        #expect(BrainLaunch.provider(named: chip.value).name == chip.value, "\(chip.value) is not a provider")
    }
}
