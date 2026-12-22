import AppKit
import ApplicationServices
import Foundation
import FreefallCore

// MARK: - Drive mode: verify keyboard focus before 'type'
//
// In Drive mode typed text is posted as key events, so it lands in whatever
// has keyboard focus. Before this check a 'type' after a click that missed or
// was ignored (YouTube's search box while Brave's address bar still had
// focus) typed into the wrong field, and the line still reported success.
//
// Before a plain 'type', the executor now reads the focused element of the
// app that gets the keys and types only into an editable text input: the one
// under the point of the click just before, when there was one. When focus is
// not there yet it polls briefly, clicks that point once more (the same path
// and window checks as the first click) and polls again; otherwise nothing is
// typed and the line fails with 'input_not_focused'. After typing into a
// readable field it checks the text is in the field's value, else it reports
// 'typed_text_not_seen' instead of success. An app that does not answer
// Accessibility at all is typed into as before (the brain's safety gate then
// still treats its focus as unknown and asks).

/// The focused element as drive mode reads it. A testable seam over AXNode.
struct FocusedInput {
    var role: String
    var subrole: String
    /// A text input: text field, text area, search field or combo box, or
    /// editable web content (Chromium and WebKit report AXEditableAncestor).
    var editable: Bool
    var isSecure: Bool
    /// Quartz global points; nil when the app does not report one.
    var frame: CGRect?
    /// Title, label, placeholder or id (untrusted app text).
    var name: String
    var readValue: () -> String?

    init(role: String, subrole: String = "", editable: Bool, isSecure: Bool = false, frame: CGRect? = nil,
         name: String = "", readValue: @escaping () -> String? = { nil })
    {
        self.role = role
        self.subrole = subrole
        self.editable = editable
        self.isSecure = isSecure
        self.frame = frame
        self.name = name
        self.readValue = readValue
    }

    init(_ node: AXNode) {
        role = node.role
        subrole = node.subrole
        isSecure = node.isSecure
        editable = node.isText || node.attr("AXEditableAncestor") != nil
        frame = node.frame
        name = [node.title, node.label, node.string("AXPlaceholderValue") ?? "", node.identifier]
            .first(where: { !$0.isEmpty }) ?? ""
        readValue = { node.value }
    }

    /// The point is on the field, or within 'slack' points of it (a click on
    /// its padding or its search icon focuses it too).
    func holds(_ p: CGPoint, slack: CGFloat = Executor.focusPointSlack) -> Bool {
        guard let f = frame, f.width > 0, f.height > 0 else { return true }  // no frame: cannot tell, do not refuse
        return f.insetBy(dx: -slack, dy: -slack).contains(p)
    }

    /// textfield "Search", for errors; never the field's value.
    var describe: String {
        let r = (role.hasPrefix("AX") ? String(role.dropFirst(2)) : role).lowercased()
        let shown = String(name.prefix(60))
        if shown.isEmpty { return r.isEmpty ? "an unnamed element" : r }
        return "\(r.isEmpty ? "element" : r) \"\(shown)\""
    }

    /// For 'observed': role and name, never the value.
    var report: [String: String] {
        var d = ["focus_role": role, "focus_editable": editable && !isSecure ? "true" : "false"]
        if !subrole.isEmpty { d["focus_subrole"] = subrole }
        if !name.isEmpty { d["focus_name"] = String(name.prefix(80)) }
        if isSecure { d["focus_secure"] = "true" }
        return d
    }
}

/// What reading keyboard focus gave.
enum FocusRead {
    /// The app does not answer Accessibility (or Freefall is not trusted).
    case unreadable
    /// The app answered: nothing has keyboard focus.
    case nothing
    case element(FocusedInput)
}

/// The outcome of the check before typing.
enum FocusCheck {
    case verified(FocusedInput)
    /// Accessibility cannot say: typed as before.
    case unverifiable
    /// Nothing is typed; the reason, for the brain.
    case failed(String)
}

/// The left click just before, whose point typed text should land under.
struct PendingClick {
    let command: Command
    let mapping: Mapping
    let at: CGPoint
    let time: Double
}

extension Executor {
    /// Nothing was typed: no text input had keyboard focus.
    static let inputNotFocused = "input_not_focused"
    /// Keys went out, but the field does not show the text.
    static let typedTextNotSeen = "typed_text_not_seen"
    /// A click this close to a text field's frame still counts as on it.
    static let focusPointSlack: CGFloat = 24
    /// A click older than this (seconds) does not say where text should go.
    static let pendingClickTTL: Double = 15

    /// The focused element of an app, through Accessibility.
    static func readAXFocus(_ pid: pid_t) -> FocusRead {
        guard AXIsProcessTrusted() else { return .unreadable }
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.5)
        var v: CFTypeRef?
        switch AXUIElementCopyAttributeValue(app, kAXFocusedUIElementAttribute as CFString, &v) {
        case .success:
            guard let v, CFGetTypeID(v) == AXUIElementGetTypeID() else { return .nothing }
            return .element(FocusedInput(AXNode(v as! AXUIElement)))
        case .noValue, .attributeUnsupported:
            return .nothing
        default:
            return .unreadable
        }
    }

    /// Text worth checking focus for: something printable, not only Return or Tab.
    static func typesText(_ text: String) -> Bool {
        text.unicodeScalars.contains { !CharacterSet.controlCharacters.contains($0) }
    }

    /// Text whose arrival the field's value can show: no line break or other
    /// control character (Return may submit and clear the field, Tab moves
    /// focus), and short enough to read back.
    static func checksLanding(_ text: String) -> Bool {
        text.count <= 500 && typesText(text) && !text.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
    }

    /// Poll the focus of the app that gets the keys until it is an editable
    /// input (under 'point' when given), for at most 'focusSettle' seconds.
    func waitForInputFocus(pid: () -> pid_t?, near point: CGPoint?) -> FocusCheck {
        let polls = max(1, Int((focusSettle * 1000 / 30).rounded()))
        var last: FocusRead = .nothing
        for i in 0..<polls {
            if let p = pid() {
                last = readFocus(p)
                switch last {
                case .unreadable:
                    return .unverifiable
                case .element(let f) where f.editable && (point.map { f.holds($0) } ?? true):
                    return .verified(f)
                default:
                    break
                }
            }
            if i < polls - 1 { focusSleep(30_000) }
        }
        switch last {
        case .element(let f) where f.editable:
            return .failed("keyboard focus is in \(f.describe), not the text field at the point clicked")
        case .element(let f):
            return .failed("keyboard focus is on \(f.describe), which is not a text field")
        default:
            return .failed("nothing has keyboard focus")
        }
    }

    /// The check before a drive-mode 'type': verify; else click the field
    /// again once (the same command, so the same window checks) and verify again.
    func verifyInputFocus(pid: () -> pid_t?, click: PendingClick?) -> FocusCheck {
        let first = waitForInputFocus(pid: pid, near: click?.at)
        guard case .failed(let why) = first, let click else { return first }
        let again = execute(click.command, mapping: click.mapping)
        lastClickForFocus = nil
        guard again.ok else {
            return .failed("\(why); clicking the field again failed (\(again.error ?? "unknown error"))")
        }
        let second = waitForInputFocus(pid: pid, near: click.at)
        if case .failed(let still) = second { return .failed("\(still), even after clicking it again") }
        return second
    }

    /// After typing: poll the field's value until it shows the text. nil
    /// when the value cannot be read (nothing to check).
    func textLanded(_ text: String, before: String?, in field: FocusedInput) -> Bool? {
        guard let before, !field.isSecure, typeLandWait > 0 else { return nil }  // 0 turns the check off
        let polls = max(1, Int((typeLandWait * 1000 / 30).rounded()))
        var readable = false
        for i in 0..<polls {
            if let after = field.readValue() {
                readable = true
                // No count check: typing often replaces a selection (Cmd+L selects
                // the whole address), so "youtube.com" over "https://www.youtube.com/"
                // holds the text once, as before. A changed value that shows it counts.
                if Self.didAXInsert(text, before: before, after: after, requireCountIncrease: false) { return true }
            }
            if i < polls - 1 { focusSleep(30_000) }
        }
        return readable ? false : nil
    }

    /// After a drive-mode click: the editable input it focused, when one
    /// shows up within 'clickFocusWait' seconds. Goes to the brain's safety
    /// gate, which otherwise cannot tell a search field from a Send button.
    /// 'at': the click's point; nil after a key press (Cmd+L, Tab), where
    /// the focused input is reported wherever it is.
    func focusAfterClick(at p: CGPoint?) -> [String: String] {
        let polls = max(1, Int((clickFocusWait * 1000 / 30).rounded()))
        for i in 0..<polls {
            guard let pid = frontmostPID() else { return [:] }
            switch readFocus(pid) {
            case .unreadable:
                return [:]
            case .element(let f) where f.editable && !f.isSecure && (p.map { f.holds($0) } ?? true):
                return f.report
            default:
                break
            }
            if i < polls - 1 { focusSleep(30_000) }
        }
        return [:]
    }
}
