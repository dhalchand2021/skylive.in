import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Background mode presses a shortcut's menu item only for a plain
/// cmd chord; anything already held keeps the normal key path.
@Suite struct BackgroundMenuShortcutTests {
    @Test func aCmdChordNamesItsMenuItem() {
        let held = HeldState()
        #expect(Executor.menuShortcut(["cmd", "n"], held: held)! == ("N", 0))
        #expect(Executor.menuShortcut(["cmd", "shift", "n"], held: held)! == ("N", 1))
        #expect(Executor.menuShortcut(["rightcmd", "option", "control", "t"], held: held)! == ("T", 6))
    }

    @Test func otherKeysKeepTheNormalPath() {
        let held = HeldState()
        for keys in [["shift", "n"], ["cmd"], ["cmd", "return"], ["cmd", "n", "m"], ["fn", "cmd", "f"]] {
            #expect(Executor.menuShortcut(keys, held: held) == nil)
        }
    }

    @Test func aHeldShiftWithCmdNKeepsTheNormalPath() throws {
        // hold shift, then press cmd+n: the app sees cmd+shift+n, so
        // pressing File > New Window (cmd+n) would be the wrong item.
        var held = HeldState()
        _ = try EventPlanner.plan(.hold(key: "shift"), mapping: nil, held: &held)
        #expect(held.keys == ["shift"])
        #expect(Executor.menuShortcut(["cmd", "n"], held: held) == nil)
        let events = try EventPlanner.plan(.press(keys: ["cmd", "n"]), mapping: nil, held: &held)
        #expect(!events.isEmpty)
    }
}
