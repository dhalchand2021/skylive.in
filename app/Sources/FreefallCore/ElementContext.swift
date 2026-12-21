import Foundation

/// What the brain's safety gate reads around an element besides its own
/// name: the dialog it sits in and, for an element with no name, its nearest
/// named ancestor. Pure rules, so they are testable without the
/// Accessibility API.
public enum ElementContext {
    public static let dialogLimit = 200
    public static let nameLimit = 120

    /// A container whose title and text make the context of the buttons in
    /// it: a sheet, a dialog or alert window, or a web page's dialog (a group
    /// with subrole AXApplicationDialog or AXApplicationAlertDialog, from
    /// role="dialog" and role="alertdialog"). An OK button under "Delete
    /// “Report 12”? This cannot be undone." is a delete. Titled groups are
    /// not: a settings pane titled "Notifications for sent mail" would make
    /// every switch in it ask.
    public static func isDialog(role: String, subrole: String, title _: String = "") -> Bool {
        role == "AXSheet" || role == "AXDialog" || subrole == "AXDialog" || subrole == "AXSystemDialog"
            || subrole == "AXApplicationDialog" || subrole == "AXApplicationAlertDialog"
    }

    /// Containers that open on top of an app for a moment: an open menu, a
    /// popover, a sheet, a dialog or alert window. What sits in one is what
    /// the user is looking at, and controls behind it are often covered, so
    /// the element table lists it first (`layer`).
    public static func layer(role: String, subrole: String) -> String? {
        switch role {
        case "AXMenu": return "menu"
        case "AXPopover": return "popover"
        case "AXSheet": return "sheet"
        case "AXDialog": return "dialog"
        default:
            return subrole == "AXDialog" || subrole == "AXSystemDialog" || subrole == "AXApplicationDialog"
                || subrole == "AXApplicationAlertDialog" ? "dialog" : nil
        }
    }

    /// The dialog's title, then its texts, on one line and capped.
    public static func dialogText(title: String, texts: [String], limit: Int = dialogLimit) -> String {
        let parts = ([title] + texts).map { $0.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
            .filter { !$0.isEmpty }
        var seen = Set<String>()
        let unique = parts.filter { seen.insert($0).inserted }
        return String(unique.joined(separator: " ").prefix(limit))
    }

    /// The name an element is reported by: title, description, placeholder,
    /// then help (tooltip). Empty when it has none of them.
    public static func name(title: String, label: String, placeholder: String, help: String) -> String {
        let n = [title, label, placeholder, help].first { !$0.trimmingCharacters(in: .whitespaces).isEmpty } ?? ""
        return String(n.prefix(nameLimit))
    }

    /// The name an unnamed element inherits for its children: its own title
    /// or description, else the one it inherited. Windows pass theirs on
    /// to nobody: a document title ("Blog post draft") says nothing about
    /// the buttons in it.
    public static func ancestor(role: String, ownName: String, inherited: String) -> String {
        if role == "AXWindow" { return "" }
        return ownName.isEmpty ? inherited : String(ownName.prefix(nameLimit))
    }

    /// An unnamed control is listed when it has a tooltip or a named
    /// ancestor, so a pixel click on it can still be named for the gate.
    public static func listsUnnamed(pressable: Bool, help: String, ancestor: String) -> Bool {
        pressable && !(help.isEmpty && ancestor.isEmpty)
    }

    /// A password field: never read, and nothing under it either.
    public static func isSecure(role: String, subrole: String) -> Bool {
        role == "AXSecureTextField" || subrole == "AXSecureTextField"
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    public static func dialogText<N: ContextNode>(of d: N, title: String, maxNodes: Int = 80) -> String {
        dialogText(of: d, title: title, maxNodes: maxNodes, mayRead: { _ in true }) ?? ""
    }

    private static func dialogText<N: ContextNode>(of d: N, title: String, maxNodes: Int = 80,
                                                   mayRead: (N) -> Bool) -> String? {
        var texts: [String] = []
        var stack = Array(d.children.reversed())
        var seen = 0
        while let n = stack.popLast(), seen < maxNodes {
            seen += 1
            guard mayRead(n) else { return nil }
            let role = n.role
            if isSecure(role: role, subrole: n.subrole) { continue }
            if role == "AXStaticText", let v = n.value, !v.isEmpty { texts.append(v) }
            stack.append(contentsOf: n.children.reversed())
        }
        return dialogText(title: title, texts: texts)
    }

    /// Recheck a listed dialog from the target's parent. nil means the
    /// dialog could not be verified. An empty dialog returns "".
    public static func currentDialogText<N: ContextNode>(from parent: N?, maxDepth: Int = 32, mayRead: (N) -> Bool) -> String? {
        currentContext(from: parent, maxDepth: maxDepth, readDialog: true, mayRead: mayRead).dialog
    }

    /// Find the nearest identified row and dialog in one parent walk.
    /// When both matter, the row must stay the same across the question read.
    public static func currentContext<N: ContextNode>(
        from parent: N?, maxDepth: Int = 32, readDialog: Bool, rowIdentifier: ((N) -> String)? = nil,
        mayRead: (N) -> Bool
    ) -> (rowID: String?, dialog: String?) {
        var p = parent
        var row: (node: N, id: String)?
        var dialog: N?
        for _ in 0..<max(0, maxDepth) {
            guard let node = p, mayRead(node) else { break }
            let role = node.role, subrole = node.subrole
            if isSecure(role: role, subrole: subrole) || (rowIdentifier != nil && role.isEmpty) { break }
            if role == "AXRow", row == nil, let id = rowIdentifier?(node), !id.isEmpty { row = (node, id) }
            if readDialog, dialog == nil, isDialog(role: role, subrole: subrole) { dialog = node }
            if (rowIdentifier == nil || row != nil) && (!readDialog || dialog != nil) { break }
            if role == "AXWindow" || role == "AXApplication" { break }
            p = node.parent
        }
        guard let dialog else { return (row?.id, nil) }
        if rowIdentifier != nil {
            guard row != nil, mayRead(dialog) else { return (nil, nil) }
            let role = dialog.role, subrole = dialog.subrole
            guard !isSecure(role: role, subrole: subrole), isDialog(role: role, subrole: subrole) else { return (row?.id, nil) }
        }
        let title = dialog.title
        let text = dialogText(of: dialog, title: title.isEmpty ? dialog.label : title, mayRead: mayRead)
        if let row {
            guard mayRead(row.node), row.node.role == "AXRow",
                  !isSecure(role: "AXRow", subrole: row.node.subrole), rowIdentifier?(row.node) == row.id
            else { return (nil, nil) }
        }
        return (row?.id, text)
    }

    /// The dialog text an open container inherits when the walk starts at
    /// the container itself rather than at its window: that of its nearest
    /// dialog ancestor, up to and including its window. A popover in a
    /// "Delete account? This cannot be undone." dialog keeps that text for
    /// the gate. "" when no ancestor up to the window is a dialog.
    public static func inheritedDialogText<N: ContextNode>(_ n: N, maxDepth: Int = 32, onRow: (N) -> Void = { _ in }) -> String {
        var p = n.parent
        var depth = 0
        while let a = p, depth < maxDepth {
            depth += 1
            let own = a.title.isEmpty ? a.label : a.title
            let role = a.role, subrole = a.subrole
            if role == "AXRow", !isSecure(role: role, subrole: subrole) { onRow(a) }
            if isDialog(role: role, subrole: subrole, title: own) { return dialogText(of: a, title: own) }
            if a.role == "AXWindow" || a.role == "AXApplication" { return "" }
            p = a.parent
        }
        return ""
    }
}

/// A node of the accessibility tree as the context rules read it: AXNode
/// in the client, a small fake tree in tests.
public protocol ContextNode {
    var role: String { get }
    var subrole: String { get }
    var title: String { get }
    var label: String { get }
    var value: String? { get }
    var children: [Self] { get }
    var parent: Self? { get }
}
