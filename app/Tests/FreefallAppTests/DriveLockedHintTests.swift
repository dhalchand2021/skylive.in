import FreefallCore
import SwiftUI
import Testing
@testable import FreefallApp

/// The mode selector dims Drive until "Allow Drive mode" is on. Choosing the
/// dimmed segment keeps the mode and asks for that setting instead of doing
/// nothing, and its tooltip and VoiceOver hint say where the setting is.
@MainActor
private func segments(mode: InputMode, driveAllowed: Bool) -> (ModeSegments, () -> InputMode, () -> Int) {
    final class Box { var mode: InputMode; var asked = 0; init(_ m: InputMode) { mode = m } }
    let box = Box(mode)
    let view = ModeSegments(mode: Binding(get: { box.mode }, set: { box.mode = $0 }), driveAllowed: driveAllowed) { box.asked += 1 }
    return (view, { box.mode }, { box.asked })
}

@MainActor
@Test func lockedDriveKeepsTheModeAndAsksForTheSetting() {
    let (view, mode, asked) = segments(mode: .background, driveAllowed: false)
    #expect(view.locked(.drive))
    view.choose(.drive)
    #expect(mode() == .background)
    #expect(asked() == 1)
    // Every other mode is chosen as before.
    for m in InputMode.allCases where m != .drive {
        #expect(!view.locked(m))
        view.choose(m)
        #expect(mode() == m)
    }
    #expect(asked() == 1)
}

@MainActor
@Test func allowedDriveIsChosenWithoutAsking() {
    let (view, mode, asked) = segments(mode: .background, driveAllowed: true)
    #expect(!view.locked(.drive))
    view.choose(.drive)
    #expect(mode() == .drive)
    #expect(asked() == 0)
}

@Test func lockedDriveTextNamesTheSettingAndItsPane() {
    for text in [ModeSegments.driveLockedHelp, ModeSegments.driveLockedHint] {
        #expect(text.contains("Allow Drive mode"))
        #expect(text.contains("real mouse and keyboard"))
    }
    // The tooltip names the pane the click opens.
    #expect(ModeSegments.driveLockedHelp.contains("Settings > \(SettingsView.Pane.safety.rawValue)"))
}

@MainActor
@Test func settingsOpenOnGeneralUntilAPaneIsAskedFor() throws {
    let suite = "ai.freefall.drive-locked-hint-tests"
    let store = try #require(UserDefaults(suiteName: suite))  // never the real settings
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    #expect(state.settingsPane == .general)
    #expect(!state.driveConsent)
}
