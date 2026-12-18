import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// In-memory SelectionControl for offline receipt tests: records every
/// attempted action and can delay a value update across reads.
private final class MemoryControl: SelectionControl {
    var role: String
    var title: String
    private var storedValue: String?
    private var pendingValue: String?
    private var readsBeforePending = 0

    var value: String? {
        get {
            if let pending = pendingValue {
                if readsBeforePending <= 0 {
                    storedValue = pending
                    pendingValue = nil
                } else {
                    readsBeforePending -= 1
                }
            }
            return storedValue
        }
        set { storedValue = newValue }
    }

    var enabled = true
    var actions: [String] = []
    var children: [any SelectionControl] = []
    var isValueSettable = false
    var hasVisibleFrame = true
    var summary: [String: String] = [:]
    var onSet: ((String) -> Bool)?
    var onPerform: ((String) -> Bool)?
    var onSelect: (([any SelectionControl]) -> Bool)?
    private(set) var setCalls = 0
    private(set) var performCalls = 0
    private(set) var selectCalls = 0

    init(role: String, title: String = "", value: String? = nil) {
        self.role = role
        self.title = title
        self.storedValue = value
    }

    /// Updates the value only after `reads` more reads of `value`.
    func setDelayedValue(_ value: String, afterReads reads: Int) {
        pendingValue = value
        readsBeforePending = reads
    }

    func setValue(_ value: String) -> Bool {
        setCalls += 1
        return onSet?(value) ?? false
    }

    func perform(_ action: String) -> Bool {
        performCalls += 1
        return onPerform?(action) ?? false
    }

    func select(children: [any SelectionControl]) -> Bool {
        selectCalls += 1
        return onSelect?(children) ?? false
    }

    func setExpanded(_ expanded: Bool) -> Bool { true }
}

@Suite struct OptionSelectTests {
    func executor() -> Executor {
        Executor(mode: .background, targetApp: "FixtureApp", poster: RecordingPoster())
    }

    /// A popup with a closed menu; `onItem` runs when an option is pressed.
    private func popup(_ options: [String], value: String,
               onItem: @escaping (MemoryControl, MemoryControl, String) -> Void) -> (MemoryControl, [MemoryControl]) {
        let root = MemoryControl(role: "AXPopUpButton", value: value)
        root.actions = ["AXPress", "AXShowMenu"]
        let items = options.map { MemoryControl(role: "AXMenuItem", title: $0) }
        let menu = MemoryControl(role: "AXMenu")
        menu.children = items
        root.onPerform = { action in
            guard action == "AXPress" || action == "AXShowMenu" else { return false }
            root.children = [menu]
            return true
        }
        for item in items {
            item.onPerform = { action in
                guard action == "AXPress" else { return false }
                onItem(root, item, item.title)
                return true
            }
        }
        return (root, items)
    }

    @Test func aRefusalBeforeSelectionIsFailedAndMakesNoAttempt() {
        let root = MemoryControl(role: "AXPopUpButton", value: "15 分钟")
        root.actions = ["AXPress", "AXShowMenu"]
        root.onPerform = { _ in false }  // the menu never opens
        let out = executor().selectOption("5 分钟", control: root, center: nil)
        #expect(!out.ok)
        #expect(out.error?.hasPrefix("select_failed") == true)
        #expect(root.performCalls >= 1)
        #expect(root.selectCalls == 0)
    }

    @Test func aDelayedReadbackOfTheRequestedOptionIsSuccess() {
        var pressed = 0
        let (root, items) = popup(["5 分钟", "15 分钟", "30 分钟", "永远"], value: "5 分钟") { root, _, title in
            pressed += 1
            root.children = []  // the menu closes
            root.setDelayedValue(title, afterReads: 2)
        }
        let out = executor().selectOption("永远", control: root, center: nil)
        #expect(out.ok, "\(out.error ?? "")")
        #expect(out.via == "ax-press")
        #expect(out.observed["selected"] == "永远")
        #expect(pressed == 1)
        #expect(items.first { $0.title == "永远" }?.performCalls == 1)
        #expect(root.value == "永远")
    }

    @Test func aDifferentReadbackAfterAPressIsUncertainAndIsNotRetried() {
        var pressed = 0
        let (root, items) = popup(["5 分钟", "15 分钟", "30 分钟", "永远"], value: "5 分钟") { root, _, _ in
            pressed += 1
            root.children = []
            root.value = "15 分钟"  // a different option is what really shows now
        }
        let out = executor().selectOption("永远", control: root, center: nil)
        #expect(!out.ok)
        #expect(out.error?.hasPrefix("select_uncertain") == true, "\(out.error ?? "")")
        #expect(pressed == 1)
        #expect(items.first { $0.title == "永远" }?.performCalls == 1)
        #expect(root.value == "15 分钟")
        #expect(root.selectCalls == 0)  // no second attempt through a combo list
    }

    @Test func aComboValueThatDoesNotReadBackIsUncertainWithoutAFallbackAttempt() {
        let combo = MemoryControl(role: "AXComboBox", value: "Apple")
        combo.isValueSettable = true
        combo.onSet = { _ in
            combo.value = "Cherry"  // setValue succeeded but another value shows
            return true
        }
        combo.onPerform = { _ in true }  // AXConfirm
        let out = executor().selectOption("Banana", control: combo, center: nil)
        #expect(!out.ok)
        #expect(out.error?.hasPrefix("select_uncertain") == true, "\(out.error ?? "")")
        #expect(combo.setCalls == 1)
        #expect(combo.selectCalls == 0)
        #expect(combo.value == "Cherry")
    }

    @Test func anItemPressRefusalIsFailedBeforeAnyValueChanges() {
        let root = MemoryControl(role: "AXPopUpButton", value: "5 分钟")
        root.actions = ["AXPress", "AXShowMenu"]
        let item = MemoryControl(role: "AXMenuItem", title: "永远")
        let menu = MemoryControl(role: "AXMenu")
        menu.children = [item]
        root.onPerform = { action in
            guard action == "AXPress" else { return false }
            root.children = [menu]
            return true
        }
        item.onPerform = { _ in false }  // the press itself is refused
        let out = executor().selectOption("永远", control: root, center: nil)
        #expect(!out.ok)
        #expect(out.error?.hasPrefix("select_failed") == true, "\(out.error ?? "")")
        #expect(root.value == "5 分钟")
        #expect(root.selectCalls == 0)
    }
}
