import Foundation
import Testing
@testable import FreefallApp

@MainActor @Test func taskOnlyPointerIsOptInAndPersistsAcrossLaunches() throws {
    let suite = "ai.freefall.taskpointer.tests." + UUID().uuidString
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    store.set(false, forKey: "followCursor")
    let state = AppState(store: store)
    #expect(!state.buddyOnlyDuringTasks && !state.overlay.model.taskOnly)
    state.buddyOnlyDuringTasks = true
    #expect(state.overlay.model.taskOnly)

    let restored = AppState(store: store)
    #expect(restored.buddyOnlyDuringTasks && restored.overlay.model.taskOnly)
    restored.buddyOnlyDuringTasks = false
    #expect(!restored.overlay.model.taskOnly)
    #expect(!restored.followCursor && restored.showBuddy)
    #expect(!AppState(store: store).buddyOnlyDuringTasks)
}
