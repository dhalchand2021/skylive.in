import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@MainActor
@Test func talkShortcutChangesRegisterImmediatelyAndPersist() throws {
    let suite = "ai.freefall.test.talk.\(UUID().uuidString)"
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    var registrations = [Shortcut]()
    state.shortcutsChanged = { [unowned state] in registrations.append(state.companion.talk) }
    let custom = try #require(Shortcut("control+option+k"))
    state.companion.talk = custom
    #expect(CompanionSettings.load(from: store).talk == custom)
    state.companion.restoreTalk()
    #expect(CompanionSettings.load(from: store).talk == .defaultTalk)
    #expect(registrations == [custom, .defaultTalk])
}

@Test func restoringTalkPreservesOpenAndStopBindings() throws {
    for conflict in [\CompanionSettings.open, \CompanionSettings.stop] {
        var settings = CompanionSettings()
        settings.talk = try #require(Shortcut("control+option+k"))
        settings[keyPath: conflict] = .defaultTalk
        let before = settings
        #expect(!settings.canRestoreTalk)
        settings.restoreTalk()
        #expect(settings == before)
        let data = try JSONEncoder().encode(settings)
        #expect(try JSONDecoder().decode(CompanionSettings.self, from: data) == before)
    }
}
