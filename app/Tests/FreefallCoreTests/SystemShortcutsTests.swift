import Foundation
import Testing
@testable import FreefallCore

/// A UserDefaults that keeps everything in a dictionary. Every accessor the
/// code under test uses is overridden, so no preferences file is touched.
final class MemoryDefaults: UserDefaults {
    private var values: [String: Any] = [:]
    init() { super.init(suiteName: "freefall.tests.memory")! }
    override func object(forKey key: String) -> Any? { values[key] }
    override func set(_ value: Any?, forKey key: String) { values[key] = value }
    override func set(_ value: Bool, forKey key: String) { values[key] = value }
    override func removeObject(forKey key: String) { values[key] = nil }
    override func data(forKey key: String) -> Data? { values[key] as? Data }
    override func bool(forKey key: String) -> Bool { values[key] as? Bool ?? false }
    override func string(forKey key: String) -> String? { values[key] as? String }
}

/// Regression: on a Mac with several keyboard layouts, macOS switches the
/// input source on ⌃Space, so holding Freefall's default talk shortcut changed
/// the layout instead of talking.
@Suite struct SystemShortcutsTests {
    let controlSpace = Shortcut(keyCode: 49, modifiers: [.control])
    let layouts: [[String: Any]] = [
        ["InputSourceKind": "Keyboard Layout", "KeyboardLayout Name": "U.S."],
        ["InputSourceKind": "Keyboard Layout", "KeyboardLayout Name": "Arabic"],
        ["InputSourceKind": "Non Keyboard Input Method", "Bundle ID": "com.apple.CharacterPaletteIM"],
    ]

    func hotKey(enabled: Bool, key: Int, flags: Int) -> [String: Any] {
        ["enabled": enabled, "value": ["parameters": [32, key, flags], "type": "standard"]]
    }

    @Test func readsTheInputSourceShortcutsMacOSHolds() {
        let table: [String: Any] = ["60": hotKey(enabled: true, key: 49, flags: 262_144),
                                    "61": hotKey(enabled: true, key: 49, flags: 786_432)]
        #expect(SystemShortcuts.inputSourceShortcuts(symbolicHotKeys: table)
            == [controlSpace, Shortcut(keyCode: 49, modifiers: [.control, .option])])
    }

    @Test func aMacThatNeverChangedThemHasTheMacOSDefaults() {
        #expect(SystemShortcuts.inputSourceShortcuts(symbolicHotKeys: nil).contains(controlSpace))
        #expect(SystemShortcuts.inputSourceShortcuts(symbolicHotKeys: [:]).contains(controlSpace))
    }

    @Test func aDisabledOrMovedShortcutIsNotHeld() {
        let off: [String: Any] = ["60": hotKey(enabled: false, key: 49, flags: 262_144)]
        #expect(!SystemShortcuts.holds(controlSpace, symbolicHotKeys: off, keyboardSources: 3))
        let moved: [String: Any] = ["60": hotKey(enabled: true, key: 49, flags: 1_048_576)]
        #expect(!SystemShortcuts.holds(controlSpace, symbolicHotKeys: moved, keyboardSources: 3))
    }

    @Test func onlyKeyboardsCountAsInputSources() {
        #expect(SystemShortcuts.keyboardSources(layouts) == 2)
        #expect(SystemShortcuts.keyboardSources(nil) == 0)
    }

    @Test func oneKeyboardKeepsControlSpace() {
        #expect(SystemShortcuts.defaultTalk(symbolicHotKeys: nil, keyboardSources: 1) == Shortcut.defaultTalk)
        #expect(!SystemShortcuts.holds(controlSpace, symbolicHotKeys: nil, keyboardSources: 1))
    }

    /// Settings kept in memory: nothing is read from or written to ~/Library/Preferences.
    func withSuite(_ body: (UserDefaults) -> Void) {
        body(MemoryDefaults())
    }

    @Test func aSavedControlSpaceMovesOnceAndSaysSo() {
        withSuite { d in
            var old = CompanionSettings()
            old.talk = controlSpace
            old.memoryEnabled = false
            old.save(to: d)

            let first = CompanionSettings.load(from: d, symbolicHotKeys: nil, keyboardSources: 5)
            #expect(first.moved)
            #expect(first.settings.talk == SystemShortcuts.fallbackTalk)
            #expect(first.settings.memoryEnabled == false)  // the rest of the settings are kept
            #expect(CompanionSettings.load(from: d).talk == SystemShortcuts.fallbackTalk)  // saved
            #expect(SystemShortcuts.movedNote().contains("⌃⇧Space"))

            // The next launch says nothing, and choosing ⌃Space on purpose is kept.
            #expect(!CompanionSettings.load(from: d, symbolicHotKeys: nil, keyboardSources: 5).moved)
            old.save(to: d)
            let again = CompanionSettings.load(from: d, symbolicHotKeys: nil, keyboardSources: 5)
            #expect(again.settings.talk == controlSpace)
            #expect(!again.moved)
        }
    }

    @Test func aSavedControlSpaceStaysWhereMacOSDoesNotHoldIt() {
        withSuite { d in
            var old = CompanionSettings()
            old.talk = controlSpace
            old.save(to: d)
            let one = CompanionSettings.load(from: d, symbolicHotKeys: nil, keyboardSources: 1)
            #expect(one.settings.talk == controlSpace)
            #expect(!one.moved)
            #expect(!d.bool(forKey: CompanionSettings.talkMovedKey))
        }
    }

    @Test func neverSavedGetsTheNewDefaultWithoutANotice() {
        withSuite { d in
            let fresh = CompanionSettings.load(from: d, symbolicHotKeys: nil, keyboardSources: 2)
            #expect(fresh.settings.talk == SystemShortcuts.fallbackTalk)
            #expect(!fresh.moved)
            #expect(d.data(forKey: CompanionSettings.defaultsKey) == nil)  // still the default, not a saved choice
        }
    }

    @Test func aSavedOtherShortcutIsLeftAlone() {
        withSuite { d in
            var mine = CompanionSettings()
            mine.talk = Shortcut(keyCode: 40, modifiers: [.option, .cmd])
            mine.save(to: d)
            let got = CompanionSettings.load(from: d, symbolicHotKeys: nil, keyboardSources: 5)
            #expect(got.settings.talk == mine.talk)
            #expect(!got.moved)
        }
    }

    @Test func keyAnswersAreRememberedBrieflyAndClearedOnSave() {
        var calls = 0
        var clock = Date(timeIntervalSince1970: 1000)
        var saved = false
        let cache = KeyPresence(ttl: 5, now: { clock }, lookup: { _ in calls += 1; return saved })
        #expect(!cache.has("OPENAI_API_KEY"))
        #expect(!cache.has("OPENAI_API_KEY"))
        #expect(calls == 1)
        saved = true
        #expect(!cache.has("OPENAI_API_KEY"))  // still the remembered answer
        cache.clear()
        #expect(cache.has("OPENAI_API_KEY"))
        #expect(calls == 2)
        clock = clock.addingTimeInterval(6)
        #expect(cache.has("OPENAI_API_KEY"))
        #expect(calls == 3)
    }

    @Test func severalKeyboardsMoveTheDefaultTalkShortcut() {
        let talk = SystemShortcuts.defaultTalk(symbolicHotKeys: nil, keyboardSources: 2)
        #expect(talk == SystemShortcuts.fallbackTalk)
        #expect(talk.display == "⌃⇧Space")
        #expect(ShortcutRules.allowed(talk))
        #expect(ShortcutRules.conflict(talk) == nil)
        #expect(!SystemShortcuts.holds(talk, symbolicHotKeys: nil, keyboardSources: 2))
        #expect(SystemShortcuts.note(controlSpace).contains("switches the keyboard input source"))
    }

    // MARK: A system shortcut the user turned off or moved is free

    /// Spotlight on ⌘Space is `AppleSymbolicHotKeys` 64. A user who turned it
    /// off in System Settings has no Spotlight on ⌘Space, so Freefall can use it.
    @Test func spotlightTurnedOffFreesCommandSpace() {
        let cmdSpace = Shortcut("cmd+space")!
        let off: [String: Any] = ["64": hotKey(enabled: false, key: 49, flags: 1_048_576)]
        #expect(ShortcutRules.conflict(cmdSpace, symbolicHotKeys: off) == nil)
        #expect(ShortcutRules.allowed(cmdSpace, symbolicHotKeys: off))
        #expect(ShortcutRules.allowed(cmdSpace, others: [Shortcut.defaultOpen], symbolicHotKeys: off))

        let on: [String: Any] = ["64": hotKey(enabled: true, key: 49, flags: 1_048_576)]
        #expect(ShortcutRules.conflict(cmdSpace, symbolicHotKeys: on)?.blocking == true)
        #expect(ShortcutRules.conflict(cmdSpace, symbolicHotKeys: on)?.message == "⌘Space is used by macOS for Spotlight.")
        #expect(!ShortcutRules.allowed(cmdSpace, symbolicHotKeys: on))
        #expect(!ShortcutRules.allowed(cmdSpace))  // table unreadable: the macOS default (on) applies
        #expect(!ShortcutRules.allowed(cmdSpace, symbolicHotKeys: [:]))  // entry never changed: default on
    }

    @Test func movedSpotlightFreesCommandSpaceButHardcodedShortcutsStay() {
        let moved: [String: Any] = ["64": hotKey(enabled: true, key: 49, flags: 524_288)]  // Spotlight now on ⌥Space
        #expect(ShortcutRules.allowed(Shortcut("cmd+space")!, symbolicHotKeys: moved))
        #expect(!ShortcutRules.allowed(Shortcut("cmd+tab")!, symbolicHotKeys: moved))  // not an AppleSymbolicHotKeys entry
        let finderOff: [String: Any] = ["65": hotKey(enabled: false, key: 49, flags: 1_572_864)]
        #expect(ShortcutRules.allowed(Shortcut("option+cmd+space")!, symbolicHotKeys: finderOff))
    }

    /// Spotlight off is not enough: another switched-on entry may have taken
    /// ⌘Space (Finder search moved there, or the input source), and an entry
    /// Freefall cannot read is not proof that macOS let the keys go.
    @Test func commandSpaceStaysRefusedWhenAnotherEntryOrDamageHoldsIt() {
        let cmdSpace = Shortcut("cmd+space")!
        let takenByAnother: [String: Any] = [
            "64": hotKey(enabled: false, key: 49, flags: 1_048_576),
            "61": hotKey(enabled: true, key: 49, flags: 1_048_576),
        ]
        #expect(!ShortcutRules.allowed(cmdSpace, symbolicHotKeys: takenByAnother))
        let noEnabledKey: [String: Any] = ["64": ["value": ["parameters": [32, 49, 1_048_576], "type": "standard"]]]
        #expect(!ShortcutRules.allowed(cmdSpace, symbolicHotKeys: noEnabledKey))
        let noParameters: [String: Any] = ["64": ["enabled": true]]
        #expect(!ShortcutRules.allowed(cmdSpace, symbolicHotKeys: noParameters))
    }

    @Test func aSavedCommandSpaceIsKeptOnlyWhileSpotlightIsOff() {
        withSuite { d in
            var mine = CompanionSettings()
            mine.talk = Shortcut("cmd+space")!
            mine.save(to: d)
            let off: [String: Any] = ["64": hotKey(enabled: false, key: 49, flags: 1_048_576)]
            let kept = CompanionSettings.load(from: d, symbolicHotKeys: off, keyboardSources: 1)
            #expect(kept.settings.talk == mine.talk)
            #expect(!kept.moved)

            // Spotlight back on (or the table unreadable): the refused shortcut falls back.
            let on: [String: Any] = ["64": hotKey(enabled: true, key: 49, flags: 1_048_576)]
            #expect(CompanionSettings.load(from: d, symbolicHotKeys: on, keyboardSources: 1).settings.talk == Shortcut.defaultTalk)
            #expect(CompanionSettings.load(from: d).talk == Shortcut.defaultTalk)
        }
    }
}
