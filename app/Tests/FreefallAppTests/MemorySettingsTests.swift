import Combine
import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@MainActor
private func withMemorySettings(_ check: (AppState, SettingsView, URL) throws -> Void) throws {
    let suite = "ai.freefall.app.memory-settings.\(UUID().uuidString)"
    let defaults = try #require(UserDefaults(suiteName: suite))
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent(suite)
    defer {
        defaults.removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: dir)
    }
    let state = AppState(store: defaults, memory: MemoryStore(directory: dir))
    state.companion.memoryEnabled = true
    try check(state, SettingsView(state: state), dir)
}

@MainActor
@Test func openSettingsTracksWhatThePlannerRemembers() throws {
    try withMemorySettings { state, settings, dir in
        #expect(!settings.canClearMemory)
        var notified = false
        let subscription = state.objectWillChange.sink { notified = true }
        defer { subscription.cancel() }

        state.remember(task: "I prefer a weekly report")
        try #require(state.memoryContext.contains("weekly report"))
        #expect(notified && settings.canClearMemory)
        #expect(settings.memoryContents.preferences.map(\.text) == ["I prefer a weekly report"])
        #expect(settings.memoryContents.tasks.map(\.text) == ["I prefer a weekly report"])

        notified = false
        state.clearMemory()
        #expect(notified && !settings.canClearMemory)
        #expect(settings.memoryContents.isEmpty && state.memoryContext.isEmpty)
        #expect(MemoryStore(directory: dir).contents.isEmpty)
        state.remember(task: "Show my calendar")
        #expect(settings.memoryContents.tasks.map(\.text) == ["Show my calendar"])
        #expect(settings.memoryContents.preferences.isEmpty)
    }
}

@MainActor
@Test func failedMemoryRemovalAllowsARetry() throws {
    try withMemorySettings { state, settings, dir in
        state.remember(task: "Show my report")
        let fm = FileManager.default
        try #require(fm.fileExists(atPath: state.memory.url.path))
        // The file remains readable but its directory disallows deletion.
        try fm.setAttributes([.posixPermissions: 0o500], ofItemAtPath: dir.path)
        defer { try? fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path) }
        state.clearMemory()
        #expect(state.memoryClearFailed && settings.canClearMemory)
        #expect(state.memoryContext.isEmpty && settings.memoryContents.isEmpty)
        #expect(!MemoryStore(directory: dir).contents.isEmpty)

        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
        state.clearMemory()
        #expect(!state.memoryClearFailed && !settings.canClearMemory)
        #expect(!fm.fileExists(atPath: state.memory.url.path))
    }
}
