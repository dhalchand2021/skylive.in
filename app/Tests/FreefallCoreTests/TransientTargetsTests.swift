import Foundation
import Testing
@testable import FreefallCore

/// Open menus, popovers, sheets and dialogs are listed first in the element
/// table, so the cap never cuts them and their numbers come first.
@Suite struct TransientTargetsTests {
    func entry(_ role: String, _ title: String, y: Int, layer: String? = nil, enabled: Bool = true) -> ElementEntry<Int> {
        let info = AXElementInfo(role: role, title: title, x: 10, y: y, w: 60, h: 20, layer: layer)
        let snap = ElementSnapshot(role: role, name: title, frame: [10, Double(y), 60, 20], enabled: enabled, pid: 42)
        return ElementEntry(info: info, actionable: role != "AXStaticText", snapshot: snap, ref: y)
    }

    @Test func rowIdentityIsLocalAndFollowsTheNearestIdentifiedRow() throws {
        let outer = FakeNode("AXRow", title: "outer")
        let inner = outer.add(FakeNode("AXRow", title: "inner"))
        let button = inner.add(FakeNode("AXGroup")).add(FakeNode("AXButton", title: "Remove"))
        func row(_ innerID: String, maxDepth: Int = 32) -> String? {
            ElementContext.currentContext(from: button.parent, maxDepth: maxDepth, readDialog: false,
                                          rowIdentifier: { $0 === inner ? innerID : "fixture-outer" },
                                          mayRead: { _ in true }).rowID
        }
        #expect(row("fixture-inner") == "fixture-inner")
        #expect(row("") == "fixture-outer")
        #expect(row("", maxDepth: 2) == nil)
        let secure = FakeNode("AXTextField", subrole: "AXSecureTextField")
        outer.add(secure)
        for parent in [secure, inner] {
            let current = ElementContext.currentContext(from: parent, readDialog: false, rowIdentifier: { $0.title },
                                                        mayRead: { $0 !== inner })
            #expect(current.rowID == nil)
        }

        var old = entry("AXButton", "Remove", y: 20)
        old.snapshot.rowID = row("")
        var updated = old
        #expect(ElementOrdering.sameTable([old], [updated]))
        updated.snapshot.rowID = "fixture-inner"
        #expect(!ElementOrdering.sameTable([old], [updated]))
        updated.snapshot.rowID = nil
        #expect(!ElementOrdering.sameTable([old], [updated]))
        let wire = String(decoding: try JSONEncoder().encode(old.info), as: UTF8.self)
        #expect(!wire.contains("fixture-outer"))
    }

    @Test func theDialogIsReadAfterTheRowInEitherNestingOrder() {
        for rowOutside in [false, true] {
            let row = FakeNode("AXRow")
            let dialog = FakeNode("AXGroup", subrole: "AXApplicationDialog", title: "First question")
            let body = dialog.add(FakeNode("AXStaticText", value: "First item"))
            let parent = rowOutside ? row.add(dialog) : dialog.add(row)
            let button = parent.add(FakeNode("AXButton", title: "Remove"))
            let context = ElementContext.currentContext(from: button.parent, readDialog: true, rowIdentifier: { _ in
                dialog.title = "Next question"
                body.value = "Next item"
                return "row-id"
            }, mayRead: { _ in true })
            #expect(context.rowID == "row-id")
            #expect(context.dialog == "Next question Next item")
        }
    }

    @Test func changingTheRowDuringTheDialogReadInvalidatesTheContext() {
        let dialog = FakeNode("AXGroup", subrole: "AXApplicationDialog", title: "Remove?")
        let body = dialog.add(FakeNode("AXStaticText", value: "First item"))
        let row = dialog.add(FakeNode("AXRow", title: "row-a"))
        let button = row.add(FakeNode("AXButton", title: "Remove"))
        let context = ElementContext.currentContext(from: button.parent, readDialog: true, rowIdentifier: { $0.title }) {
            if $0 === body { row.title = "row-b" }
            return true
        }
        #expect(context.rowID == nil)
    }

    @Test func containersThatOpenOnTopHaveALayer() {
        #expect(ElementContext.layer(role: "AXMenu", subrole: "") == "menu")
        #expect(ElementContext.layer(role: "AXPopover", subrole: "") == "popover")
        #expect(ElementContext.layer(role: "AXSheet", subrole: "") == "sheet")
        #expect(ElementContext.layer(role: "AXWindow", subrole: "AXDialog") == "dialog")
        #expect(ElementContext.layer(role: "AXWindow", subrole: "AXSystemDialog") == "dialog")
        #expect(ElementContext.layer(role: "AXGroup", subrole: "AXApplicationDialog") == "dialog")
        #expect(ElementContext.layer(role: "AXWindow", subrole: "AXStandardWindow") == nil)
        #expect(ElementContext.layer(role: "AXMenuBar", subrole: "") == nil)  // the menu bar is always there
        #expect(ElementContext.layer(role: "AXGroup", subrole: "") == nil)
    }

    @Test func anOpenPopoverIsListedBeforeTheWindowBehindIt() {
        // Duplicate labels: the window's Archive sits higher on screen, the popover's lower.
        let items = [
            entry("AXButton", "Archive", y: 100),
            entry("AXButton", "Send", y: 100),
            entry("AXButton", "Archive", y: 300, layer: "popover"),
            entry("AXButton", "Keep", y: 330, layer: "popover"),
            entry("AXStaticText", "More actions", y: 280, layer: "popover"),
        ]
        let (out, cut) = ElementOrdering.numbered(items)
        #expect(!cut)
        #expect(out.map(\.info.title) == ["Archive", "Keep", "More actions", "Archive", "Send"])
        #expect(out.map(\.info.layer) == ["popover", "popover", "popover", nil, nil])
        #expect(out.map(\.info.n) == [1, 2, 3, 4, 5])
    }

    @Test func theCapNeverCutsAnOpenMenuForControlsBehindIt() {
        var items = (0..<20).map { entry("AXButton", "Row \($0)", y: 40 + 20 * $0) }
        items.append(entry("AXMenuItem", "Rename", y: 900, layer: "menu"))
        items.append(entry("AXMenuItem", "Archive", y: 920, layer: "menu"))
        let (out, cut) = ElementOrdering.numbered(items, limit: 5)
        #expect(cut)
        #expect(out.prefix(2).map(\.info.title) == ["Rename", "Archive"])
    }

    @Test func disabledItemsInAMenuStillComeBeforeTheWindow() {
        let items = [entry("AXButton", "Send", y: 10), entry("AXMenuItem", "Paste", y: 50, layer: "menu", enabled: false)]
        #expect(ElementOrdering.numbered(items).0.map(\.info.title) == ["Paste", "Send"])
    }

    @Test func layerTravelsOnTheWireAndIsOmittedWhenNil() throws {
        let enc = JSONEncoder()
        let on = try JSONSerialization.jsonObject(with: enc.encode(AXElementInfo(role: "AXMenuItem", title: "Rename", x: 1, y: 2, w: 3, h: 4, layer: "menu"))) as? [String: Any]
        #expect(on?["layer"] as? String == "menu")
        let off = try JSONSerialization.jsonObject(with: enc.encode(AXElementInfo(role: "AXButton", x: 1, y: 2, w: 3, h: 4))) as? [String: Any]
        #expect(off?["layer"] == nil)
    }

    /// A popover, menu or sheet is walked from its own entry, not from its
    /// window. It still carries the text of the dialog it sits in, so the
    /// gate keeps asking before "OK" in "Delete account? This cannot be undone."
    @Test func aPopoverInADialogWindowKeepsTheDialogText() {
        let app = FakeNode("AXApplication")
        let dialog = app.add(FakeNode("AXWindow", subrole: "AXDialog", title: "Delete account?"))
        dialog.add(FakeNode("AXStaticText", value: "This cannot be undone."))
        dialog.add(FakeNode("AXSecureTextField", value: "hunter2"))
        let popover = dialog.add(FakeNode("AXGroup")).add(FakeNode("AXPopover"))
        popover.add(FakeNode("AXButton", title: "OK"))

        let text = ElementContext.inheritedDialogText(popover)
        #expect(text.contains("Delete account?"))
        #expect(text.contains("This cannot be undone."))
        #expect(!text.contains("hunter2"))
    }

    @Test func aPopoverInAPlainWindowOrAMenuOfTheAppHasNoDialogText() {
        let app = FakeNode("AXApplication")
        let window = app.add(FakeNode("AXWindow", subrole: "AXStandardWindow", title: "Inbox"))
        window.add(FakeNode("AXStaticText", value: "Delete account? This cannot be undone."))
        let popover = window.add(FakeNode("AXPopover"))
        #expect(ElementContext.inheritedDialogText(popover) == "")
        let menu = app.add(FakeNode("AXMenuBar")).add(FakeNode("AXMenu"))
        #expect(ElementContext.inheritedDialogText(menu) == "")
    }

    @Test func aListedButtonRemembersWhichQuestionItAnswers() {
        let sheet = FakeNode("AXSheet")
        let button = sheet.add(FakeNode("AXButton", title: "OK"))
        func listed(_ message: String?) -> ElementSnapshot {
            sheet.children = [button]
            if let message { sheet.add(FakeNode("AXStaticText", value: message)) }
            let text = ElementContext.inheritedDialogText(button)
            let info = AXElementInfo(role: "AXButton", title: "OK", x: 10, y: 20, w: 60, h: 20,
                                     dialog: text.isEmpty ? nil : text, layer: "sheet")
            let snapshot = ElementSnapshot(role: "AXButton", name: "OK", frame: [10, 20, 60, 20], enabled: true, pid: 42)
            return ElementEntry(info: info, actionable: true, snapshot: snapshot, ref: button).snapshot
        }
        let then = listed("Open item A?")
        #expect(then == listed("Open   item A?"))
        #expect(then != listed("Open item B?"))
        #expect(then != listed(nil))
        #expect(listed(nil) != listed("Open item B?"))
    }

    @Test func recheckingADialogRequiresTheWholeReadableContext() {
        let dialog = FakeNode("AXWindow", subrole: "AXDialog", label: "Review")
        let button = dialog.add(FakeNode("AXGroup")).add(FakeNode("AXButton", title: "OK"))
        let question = dialog.add(FakeNode("AXStaticText", value: "Open   file A?"))
        let hidden = dialog.add(FakeNode("AXSecureTextField")).add(FakeNode("AXStaticText", value: "Private"))

        // Never descend into a secure field. Losing access to an ordinary node
        // must stop the check even if the text collected so far looks right.
        let text = ElementContext.currentDialogText(from: button.parent) { $0 !== hidden }
        #expect(text == "Review Open file A?")
        #expect(ElementContext.currentDialogText(from: button.parent, mayRead: { $0 !== question }) == nil)
        #expect(ElementContext.currentDialogText(from: button.parent, maxDepth: 1, mayRead: { _ in true }) == nil)
        dialog.children.removeLast(2)
        dialog.add(FakeNode("AXStaticText", value: "Open file B?"))
        #expect(ElementContext.currentDialogText(from: button.parent, mayRead: { _ in true }) == "Review Open file B?")
    }

    @Test func aMenuInASheetTakesTheNearestDialog() {
        let app = FakeNode("AXApplication")
        let window = app.add(FakeNode("AXWindow", subrole: "AXDialog", title: "Preferences"))
        let sheet = window.add(FakeNode("AXSheet", title: "Erase disk?"))
        sheet.add(FakeNode("AXStaticText", value: "All data will be lost."))
        let menu = sheet.add(FakeNode("AXMenu"))
        let text = ElementContext.inheritedDialogText(menu)
        #expect(text.contains("Erase disk?"))
        #expect(!text.contains("Preferences"))
    }
}

/// A small accessibility tree for the context rules.
final class FakeNode: ContextNode {
    let role: String, subrole: String, label: String
    var title: String, value: String?
    var children: [FakeNode] = []
    weak var parent: FakeNode?

    init(_ role: String, subrole: String = "", title: String = "", label: String = "", value: String? = nil) {
        (self.role, self.subrole, self.title, self.label, self.value) = (role, subrole, title, label, value)
    }

    @discardableResult func add(_ child: FakeNode) -> FakeNode {
        child.parent = self
        children.append(child)
        return child
    }
}
