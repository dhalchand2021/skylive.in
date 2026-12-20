import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

@Suite struct AppPreferencesTests {
    private func freshDefaults() -> (UserDefaults, String) {
        let suite = "freefall.test.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        return (d, suite)
    }

    @Test func hideFromDockDefaultsTrueAndPersistsWhenToggledFalse() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        let initial = AppState(defaults: d)
        #expect(initial.hideFromDock == true)

        initial.hideFromDock = false
        #expect(d.object(forKey: "hideFromDock") as? Bool == false)

        let reloaded = AppState(defaults: d)
        #expect(reloaded.hideFromDock == false)
    }

    @Test func microphoneUIDDefaultsEmptyPersistsAndFallsBackWhenUnplugged() {
        let (d, suite) = freshDefaults()
        defer { d.removePersistentDomain(forName: suite) }

        let state = AppState(defaults: d)
        #expect(state.microphoneUID == "")
        #expect(state.selectedMicrophoneName == "System default")

        let builtin = AudioInputDevice(id: 10, uid: "builtin-mic", name: "MacBook Pro Microphone", isDefault: true)
        let usb = AudioInputDevice(id: 20, uid: "usb-shure-mv7", name: "Shure MV7", isDefault: false)
        state.availableMicrophones = [builtin, usb]

        state.microphoneUID = usb.uid
        #expect(d.string(forKey: "microphoneUID") == usb.uid)
        #expect(state.selectedMicrophoneName == "Shure MV7")

        // Reloading preserves the saved UID.
        let reloaded = AppState(defaults: d)
        #expect(reloaded.microphoneUID == usb.uid)
        reloaded.availableMicrophones = [builtin]
        // Unplugged device falls back cleanly to "System default".
        #expect(reloaded.selectedMicrophoneName == "System default")
    }

    @Test func modeNotesClearlyDifferentiateGuideDryRunAndDrive() {
        #expect(InputMode.guide.note == "Points and explains only. Never moves your mouse or types.")
        #expect(InputMode.dryRun.note == "Previews the exact clicks and typing it would do, without acting.")
        #expect(InputMode.drive.note == "Moves your mouse and types for you. Press Esc twice to stop.")
        for mode in InputMode.allCases {
            #expect(!mode.note.isEmpty)
            #expect(!mode.note.lowercased().contains("brain"))
        }
    }

    @Test func desktopAppRouterDefaultsToOverviewAndSwitchesPanes() {
        let router = DesktopAppRouter()
        #expect(router.selectedPane == .overview)
        router.selectedPane = .safetyPrivacy
        #expect(router.selectedPane == .safetyPrivacy)
        #expect(SettingsView.Pane.allCases == [.overview, .activity, .models, .voiceMic, .safetyPrivacy, .general])
        for pane in SettingsView.Pane.allCases {
            #expect(!pane.rawValue.contains("&"))
            #expect(!pane.rawValue.contains(" "))
        }
    }
}
