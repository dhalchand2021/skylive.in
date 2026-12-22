import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// #371: the Mac app can turn off input takeover for Drive and Dry-run while
/// Esc twice stays always on.
@MainActor
@Test func inputInterruptSettingDefaultsOnAndPersistsOff() {
    let suite = "ai.freefall.app.input-interrupt-tests"
    guard let store = UserDefaults(suiteName: suite) else { return }
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }

    let state = AppState(store: store)
    #expect(state.stopOnUserInput)
    #expect(state.sessionInterruptOnUserInput == nil)  // mode default: Drive/Dry-run on, Background off

    state.stopOnUserInput = false
    #expect(store.object(forKey: "stopOnUserInput") as? Bool == false)
    #expect(state.sessionInterruptOnUserInput == false)

    let again = AppState(store: store)
    #expect(!again.stopOnUserInput)
    #expect(again.sessionInterruptOnUserInput == false)

    var cfg = SessionConfig()
    cfg.mode = .drive
    cfg.interruptOnUserInput = again.sessionInterruptOnUserInput
    #expect(!cfg.interruptsOnInput)  // only Esc twice stops now
    cfg.interruptOnUserInput = nil
    #expect(cfg.interruptsOnInput)  // default keeps Drive stopping on user input
    cfg.mode = .background
    #expect(!cfg.interruptsOnInput)  // Background never stops on input by default

    again.stopOnUserInput = true
    #expect(again.sessionInterruptOnUserInput == nil)
}
