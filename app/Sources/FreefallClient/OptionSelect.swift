import ApplicationServices
import Darwin
import Foundation
import FreefallCore

// Choosing an option in a pop-up button, a menu button or a combo box.
//
// The grammar is `select #N "option"` (commands.py / Commands.swift). The
// brain gates it like any mutating element command; the client then matches
// the requested name against what the control really lists (OptionMatch) and
// presses or sets the matching entry, never guessing when two options could
// mean the same thing.
//
// A refusal before anything was pressed (`select_failed`) means the line did
// not run. Once a menu item was pressed or a value/row was set, a readback
// that still shows something else is `select_uncertain`: the action may have
// taken effect, so the brain must look before trying again, never assume the
// line did not run.

/// The part of an accessibility control `select` needs. The AX implementation
/// is `AXSelectionControl`; tests use an in-memory control.
protocol SelectionControl: AnyObject {
    var role: String { get }
    var title: String { get }
    var value: String? { get }
    var enabled: Bool { get }
    var actions: [String] { get }
    var children: [any SelectionControl] { get }
    var isValueSettable: Bool { get }
    var hasVisibleFrame: Bool { get }
    var summary: [String: String] { get }
    func setValue(_ value: String) -> Bool
    func perform(_ action: String) -> Bool
    func select(children: [any SelectionControl]) -> Bool
    func setExpanded(_ expanded: Bool) -> Bool
}

/// The real AX control, keeping the AXNode for actions and observed details.
final class AXSelectionControl: SelectionControl {
    let node: AXNode

    init(_ node: AXNode) { self.node = node }

    var role: String { node.role }
    var title: String { node.title }
    var value: String? { node.value }
    var enabled: Bool { node.enabled }
    var actions: [String] { node.actions }
    var children: [any SelectionControl] { node.children.map { AXSelectionControl($0) } }
    var isValueSettable: Bool { node.isSettable(kAXValueAttribute) }
    var hasVisibleFrame: Bool { !(node.frame?.isEmpty ?? true) }
    var summary: [String: String] { node.summary }

    func setValue(_ value: String) -> Bool { node.set(kAXValueAttribute, value as CFString) }
    func perform(_ action: String) -> Bool { node.perform(action) }

    func select(children: [any SelectionControl]) -> Bool {
        let elements = children.compactMap { ($0 as? AXSelectionControl)?.node.element }
        guard elements.count == children.count else { return false }
        return AXUIElementSetAttributeValue(node.element, "AXSelectedChildren" as CFString, elements as CFArray) == .success
    }

    func setExpanded(_ expanded: Bool) -> Bool {
        AXUIElementSetAttributeValue(node.element, "AXExpanded" as CFString,
                                     expanded ? kCFBooleanTrue : kCFBooleanFalse) == .success
    }
}

extension Executor {
    /// Runs `select #N "option"` on an element already re-read and checked
    /// (executeElement has called ElementCheck.changed). Returns the outcome.
    func selectOption(_ option: String, node: AXNode, center: CGPoint?) -> ExecOutcome {
        selectOption(option, control: AXSelectionControl(node), center: center)
    }

    /// Testable core: the control is an AX wrapper in the app and an in-memory
    /// control in OptionSelectTests.
    func selectOption(_ option: String, control: any SelectionControl, center: CGPoint?) -> ExecOutcome {
        let t = clock.now()
        func fail(_ error: String, _ detail: String? = nil) -> ExecOutcome {
            ExecOutcome(ok: false, error: error, via: "none", observed: detail.map { ["detail": $0] } ?? [:])
        }
        let wanted = option.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !wanted.isEmpty else { return fail("select_failed: select needs an option name", nil) }
        switch control.role {
        case "AXComboBox":
            return selectCombo(wanted, control: control, center: center, started: t, fail: fail)
        case "AXPopUpButton", "AXMenuButton":
            return selectFromMenu(wanted, control: control, center: center, started: t, fail: fail)
        default:
            return fail("select_failed: this element is not a pop-up button, menu button or combo box", nil)
        }
    }

    /// A combo box whose value can be set: match a listed option (or write the
    /// literal text of an editable box) and read it back. A non-editable combo
    /// box (and one that refuses the write) opens its list and confirms a row
    /// instead. A successful write whose value does not read back is uncertain:
    /// it must not be retried through the list as if nothing happened.
    private func selectCombo(_ wanted: String, control: any SelectionControl, center: CGPoint?, started: Double,
                             fail: (String, String?) -> ExecOutcome) -> ExecOutcome {
        if control.isValueSettable {
            let listed = Self.comboItems(control)
            var value = wanted
            if !listed.isEmpty {
                guard let i = OptionMatch.best(wanted, listed) else {
                    return fail("select_ambiguous: no single option matches \(wanted.debugDescription)",
                                "options: " + listed.prefix(40).joined(separator: ", "))
                }
                value = listed[i]
            }
            if control.setValue(value) {
                _ = control.perform("AXConfirm")
                let now = Self.waitForValue(control, expected: value)
                if OptionMatch.norm(now) == OptionMatch.norm(value) {
                    return ExecOutcome(ok: true, via: "ax-value", postedAt: started, observed: control.summary, cursor: center)
                }
                return fail("select_uncertain: set \(value.debugDescription) but the value reads \(now.debugDescription)", nil)
            }
        }
        return selectComboFromList(wanted, control: control, center: center, started: started, fail: fail)
    }

    /// A non-editable NSComboBox lists its choices only after its arrow button
    /// is pressed: rows (AXGroup with a text field, or the text element
    /// itself) inside an AXList. Select the matching row through the list's
    /// AXSelectedChildren and confirm on the combo box.
    private func selectComboFromList(_ wanted: String, control: any SelectionControl, center: CGPoint?, started: Double,
                                     fail: (String, String?) -> ExecOutcome) -> ExecOutcome {
        var list = Self.comboList(of: control)
        if list == nil {
            guard let button = control.children.first(where: { $0.role == "AXButton" }),
                  button.actions.contains(kAXPressAction), button.perform(kAXPressAction) else {
                return fail("select_failed: this combo box has no option list", nil)
            }
            for _ in 0..<12 {
                usleep(80_000)
                if let opened = Self.comboList(of: control) { list = opened; break }
            }
        }
        guard let list else { return fail("select_failed: the combo box list did not open", nil) }
        var items: [(node: any SelectionControl, title: String)] = []
        for row in list.children {
            let title = (Self.firstLabel(in: row) ?? row.value ?? row.title)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !title.isEmpty { items.append((row, title)) }
            if items.count >= 200 { break }
        }
        guard let pick = OptionMatch.best(wanted, items.map(\.title)) else {
            Self.closeComboList(control)
            return fail("select_ambiguous: no single option matches \(wanted.debugDescription)",
                        "options: " + items.map(\.title).prefix(40).joined(separator: ", "))
        }
        let chosen = items[pick]
        guard list.select(children: [chosen.node]) else {
            Self.closeComboList(control)
            return fail("select_failed: could not select the option \(chosen.title.debugDescription)", nil)
        }
        _ = control.perform("AXConfirm")
        let now = Self.waitForValue(control, expected: chosen.title)
        if OptionMatch.norm(now) != OptionMatch.norm(chosen.title) {
            Self.closeComboList(control)
            return fail("select_uncertain: chose \(chosen.title.debugDescription) but the value reads \(now.debugDescription)", nil)
        }
        var observed = control.summary
        observed["selected"] = chosen.title
        return ExecOutcome(ok: true, via: "ax-confirm", postedAt: started, observed: observed, cursor: center)
    }

    /// Opens the control's menu, finds the single matching enabled item and
    /// presses it; then reads the value back and closes a menu that is still
    /// open. A press whose readback is not the chosen option is uncertain.
    private func selectFromMenu(_ wanted: String, control: any SelectionControl, center: CGPoint?, started: Double,
                                fail: (String, String?) -> ExecOutcome) -> ExecOutcome {
        let before = control.value ?? ""
        var menu = Self.openMenu(of: control)
        if menu == nil {
            let preferred = control.role != "AXPopUpButton" && control.actions.contains("AXShowMenu")
                ? "AXShowMenu" : kAXPressAction
            // Some controls need the app active before the first press opens
            // their menu; try the other action once when the first does not.
            var actions: [String] = [preferred]
            for a in [kAXPressAction, "AXShowMenu"] where a != preferred && control.actions.contains(a) {
                actions.append(a)
            }
            for action in actions where control.actions.contains(action) {
                guard control.perform(action) else { continue }
                for _ in 0..<10 {
                    usleep(60_000)
                    if let opened = Self.openMenu(of: control) { menu = opened; break }
                }
                if menu != nil { break }
            }
        }
        guard let menu else { return fail("select_failed: the menu did not open", nil) }
        var items: [(node: any SelectionControl, title: String)] = []
        for child in menu.children {
            guard child.role == "AXMenuItem", child.enabled else { continue }
            let title = (child.title.isEmpty ? (child.value ?? "") : child.title)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !title.isEmpty { items.append((child, title)) }
            if items.count >= 200 { break }
        }
        guard let pick = OptionMatch.best(wanted, items.map(\.title)) else {
            _ = menu.perform("AXCancel")
            return fail("select_ambiguous: no single option matches \(wanted.debugDescription)",
                        "options: " + items.map(\.title).prefix(40).joined(separator: ", "))
        }
        let chosen = items[pick]
        guard chosen.node.perform(kAXPressAction) else {
            _ = menu.perform("AXCancel")
            return fail("select_failed: could not press the option \(chosen.title.debugDescription)", nil)
        }
        // A pressed item keeps the menu on screen for a few frames while the
        // selection applies. Wait for it to close on its own: cancelling it
        // during that time would throw the choice away.
        var waited = 0
        while waited < 700, Self.openMenu(of: control) != nil {
            usleep(50_000)
            waited += 50
        }
        if let still = Self.openMenu(of: control) { _ = still.perform("AXCancel") }
        // The value may update a little after the menu closes. A control that
        // exposes none (a menu button) is judged only by its successful press.
        let after = Self.waitForValue(control, expected: chosen.title)
        if !after.isEmpty, OptionMatch.norm(after) != OptionMatch.norm(chosen.title) {
            return fail("select_uncertain: chose \(chosen.title.debugDescription) but the value reads \(after.debugDescription)", nil)
        }
        var observed = control.summary
        observed["selected"] = chosen.title
        return ExecOutcome(ok: true, via: "ax-press", postedAt: started, observed: observed, cursor: center)
    }

    /// Reads the value until it shows `expected`, or gives up after a short
    /// poll (delayed AX updates are common). Empty stays empty for value-less
    /// controls.
    static func waitForValue(_ control: any SelectionControl, expected: String, tries: Int = 12,
                             interval: useconds_t = 50_000) -> String {
        var now = ""
        for i in 0..<max(1, tries) {
            now = (control.value ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if OptionMatch.norm(now) == OptionMatch.norm(expected) { return now }
            if i + 1 < tries { usleep(interval) }
        }
        return now
    }

    /// The labels a combo box lists under its list, table or scroll area.
    static func comboItems(_ control: any SelectionControl) -> [String] {
        var out: [String] = []
        var seen = 0
        for child in control.children where ["AXList", "AXTable", "AXScrollArea"].contains(child.role) {
            var stack = child.children
            while let cur = stack.popLast(), out.count < 200, seen < 2_000 {
                seen += 1
                if ["AXStaticText", "AXTextField", "AXCell"].contains(cur.role) {
                    let label = (cur.value ?? cur.title).trimmingCharacters(in: .whitespacesAndNewlines)
                    if !label.isEmpty { out.append(label) }
                }
                stack.append(contentsOf: cur.children)
            }
        }
        return out
    }

    /// The element's currently open AXMenu child, if any.
    static func openMenu(of control: any SelectionControl) -> (any SelectionControl)? {
        control.children.first { child in
            child.role == "AXMenu" && child.hasVisibleFrame
        }
    }

    /// The open option list of a combo box, wherever it sits under the control.
    static func comboList(of control: any SelectionControl) -> (any SelectionControl)? {
        var stack = control.children
        while let cur = stack.popLast() {
            if cur.role == "AXList" { return cur }
            stack.append(contentsOf: cur.children)
        }
        return nil
    }

    /// The first non-empty text in a combo list row (a row is an AXGroup with
    /// an AXTextField on AppKit; other apps may put the text directly).
    static func firstLabel(in control: any SelectionControl) -> String? {
        var stack = [control]
        var seen = 0
        while let cur = stack.popLast(), seen < 200 {
            seen += 1
            if ["AXStaticText", "AXTextField", "AXCell"].contains(cur.role) {
                let label = (cur.value ?? cur.title).trimmingCharacters(in: .whitespacesAndNewlines)
                if !label.isEmpty { return label }
            }
            stack.append(contentsOf: cur.children)
        }
        return nil
    }

    /// Closes an open combo list without choosing (cancel, else collapse).
    static func closeComboList(_ control: any SelectionControl) {
        _ = control.perform("AXCancel")
        if comboList(of: control) != nil { _ = control.setExpanded(false) }
    }
}
