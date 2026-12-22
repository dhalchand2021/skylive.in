import Foundation
import Testing
@testable import FreefallApp

@MainActor @Test func pointerTextPreferenceSurvivesMinimalViewAndRelaunch() throws {
    let suite = "ai.freefall.pointer-text-tests"
    let store = try #require(UserDefaults(suiteName: suite))
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.minimalView = true
    #expect(state.overlay.model.pinTextToPointer)
    state.pinTextToPointer = false
    #expect(!state.overlay.model.pinTextToPointer)
    let restored = AppState(store: store)
    #expect(restored.minimalView)
    #expect(!restored.overlay.model.pinTextToPointer)
}
