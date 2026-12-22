import Foundation
import FreefallClient
import Testing
@testable import FreefallApp

@Suite struct GazeSettingsTests {
    @MainActor @Test func choosingFoveaDoesNotStartSharing() throws {
        let suite = "ai.freefall.tests.gaze.\(UUID().uuidString)"
        let store = try #require(UserDefaults(suiteName: suite))
        defer { store.removePersistentDomain(forName: suite) }

        let state = AppState(store: store)
        #expect(!state.gazeEnabled)
        let fovea = try #require(GazeSource.allCases.first { $0.rawValue == "fovea" })
        #expect(fovea.title == "Fovea Gaze")
        #expect(fovea.setup.contains("Local Gaze Output (UDP)"))
        state.gazeSource = fovea
        #expect(!state.gazeEnabled && state.session == nil)
        let restored = AppState(store: store)
        #expect(restored.gazeSource == fovea)
        #expect(!restored.gazeEnabled && !restored.showGazeCircle)
        restored.gazeEnabled = true
        restored.gazeEnabled = false
        let off = AppState(store: store)
        #expect(!off.gazeEnabled && off.gazeSource == fovea)
    }
}
