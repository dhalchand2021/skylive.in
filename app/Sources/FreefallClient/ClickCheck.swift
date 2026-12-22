// Ported from PauliBot (https://github.com/cybopal/PauliBot), Copyright 2026 CyboPal,
// licensed under the Apache License 2.0. Adapted for Freefall: English messages,
// no AppKit dependency, the hit chain is supplied by the caller.

import Foundation

/// Pre-click occlusion check: is the element we are about to press really the
/// thing under the pointer?
///
/// Freefall used to press whatever the AX hit test returned for the click
/// point. The window-level check only answers "is another app's window in the
/// way"; it says nothing about the app's own layers. A modal sheet, a
/// popover, a menu, a drawer or a second window of the *same* app covers the
/// target just as well, and the click then goes to the cover while the brain
/// sees the UI "not change".
///
/// The check is modelled after the actionability checks of browser
/// automation (hit-testable, visible, stable), done at the Accessibility
/// layer. This file is the pure part: the caller walks the AX tree and hands
/// over the hit chain it found. The other half of PauliBot's click check
/// (activation point, scroll area frame, display bounds) depends on
/// PauliBot's `Rect` type and its window semantics and is not ported here;
/// Freefall keeps that geometry in its own code.
public enum ClickCheck {
    /// What the hit test found at the click point.
    public enum Hit: Equatable {
        case onTarget
        /// Another control or a dialog covers the target: do not click.
        case blocked(String)
        /// The click lands on something else (text, custom-drawn area): click anyway, but report it.
        case elsewhere(String)
        case unknown
    }

    /// One element along the hit chain.
    public struct HitNode: Equatable {
        public var role: String
        public var subrole: String?
        public var name: String?
        public var identifier: String?
        /// The element can be pressed (a control): such a hit blocks the click.
        /// Only real controls count: a scroll area or a group is a container,
        /// and a click that lands in a container's empty space is not a
        /// control that would eat the click.
        public var isActionable: Bool
        /// Accessibility returned another handle for the same element as the target.
        /// The caller decides this with an AX handle comparison (CFEqual):
        /// the target itself, one of its ancestors or one of its descendants
        /// all mean "the click reaches the target".
        public var sameAsTarget: Bool
        public init(role: String, subrole: String? = nil, name: String? = nil,
                    identifier: String? = nil, isActionable: Bool = false, sameAsTarget: Bool = false)
        {
            self.role = role
            self.subrole = subrole
            self.name = name
            self.identifier = identifier
            self.isActionable = isActionable
            self.sameAsTarget = sameAsTarget
        }

        /// Same element as `other`, judged by what the AX tree can carry in
        /// plain values. Used to prune the part of the hit chain the target
        /// shares; where the caller can compare AX handles, it should say so
        /// with `sameAsTarget` instead.
        public func sameIdentity(as other: HitNode) -> Bool {
            role == other.role && subrole == other.subrole
                && name == other.name && identifier == other.identifier
        }
    }

    /// Roles that are an overlay layer covering the target.
    public static let coverRoles: Set<String> = ["AXSheet", "AXPopover", "AXMenu", "AXDrawer", "AXWindow"]
    /// Subroles that are a dialog covering the target.
    public static let dialogSubroles: Set<String> = ["AXDialog", "AXSystemDialog", "AXFloatingWindow", "AXApplicationDialog"]

    /// True when the node is an overlay covering the target.
    ///
    /// The target's own window is a shared ancestor and never reaches the
    /// own segment (see `ownChain`), so an `AXWindow` here is another
    /// window of the same app that lies on top of the target.
    public static func isCover(_ node: HitNode) -> Bool {
        coverRoles.contains(node.role) || (node.subrole.map { dialogSubroles.contains($0) } ?? false)
    }

    /// Judge the "own" segment of the hit chain (the part not shared with the target).
    ///
    /// `own` is the hit chain from the element under the pointer up to the
    /// first ancestor it shares with the target (see `ownChain`).
    ///
    /// With a target, the order of the verdicts matters:
    /// * the target itself wins (`onTarget`) - it may sit inside a sheet,
    ///   and a sheet that holds the target is not covering it;
    /// * an overlay layer wins over everything else: a sheet over the
    ///   target blocks the click even when the sheet holds nothing but
    ///   text, because the click would land in the sheet, not the target;
    /// * any other actionable control blocks as well, since the click would
    ///   press that control instead of the target.
    ///
    /// Without a target (a click by pixel or by OCR text) nothing is ever
    /// blocked: there is no target to cover. The hit is only reported, so
    /// the brain can see what the click actually landed on.
    public static func judgeHit(_ own: [HitNode], hasTarget: Bool) -> Hit {
        if hasTarget, own.contains(where: { $0.sameAsTarget }) { return .onTarget }
        if hasTarget, let cover = own.first(where: isCover) { return .blocked(describe(cover)) }
        if let control = own.first(where: { $0.isActionable }) {
            return hasTarget ? .blocked(describe(control)) : .elsewhere(describe(control))
        }
        // Text, an image or a custom-drawn area: the click may well be
        // right, but it did not land on a control, so say so.
        guard let first = own.first else { return .unknown }
        return .elsewhere(describe(first))
    }

    /// A short English description of a node, for the error message the brain sees.
    ///
    /// `a dialog "Delete Report 12?" (e15)`: the kind of element, then its
    /// name and its identifier, so the brain can name what stands in the way.
    public static func describe(_ node: HitNode) -> String {
        var s = word(for: node)
        if let name = node.name, !name.isEmpty { s += " \"\(name)\"" }
        if let id = node.identifier, !id.isEmpty { s += " (\(id))" }
        return s
    }

    /// Build the "own" segment: the hit node and its ancestors, minus the target's own chain.
    /// `hitAncestors` is the hit element's ancestor chain (nearest first), `targetChain` the target's chain.
    ///
    /// The first ancestor the target also has ends the own segment: from
    /// there on the chain belongs to the target's branch of the tree (the
    /// window, the application), not to a cover. What is left is the branch
    /// the click landed in, and that is where a covering sheet, popover or
    /// window shows up.
    ///
    /// The hit node itself always stays in the own segment, even when it
    /// looks like the target: the caller marks "this is the target" with
    /// `sameAsTarget` (an AX handle comparison), and a pruned hit node would
    /// throw that verdict away.
    public static func ownChain(hit: HitNode, hitAncestors: [HitNode], targetChain: [HitNode]) -> [HitNode] {
        var own = [hit]
        for node in hitAncestors {
            if targetChain.contains(where: { $0.sameIdentity(as: node) }) { break }
            own.append(node)
        }
        return own
    }

    /// The English word for a node, without name or identifier.
    private static func word(for node: HitNode) -> String {
        let subrole = node.subrole
        if node.role == "AXWindow" {
            if subrole == "AXFloatingWindow" { return "a floating window" }
            if let subrole, dialogSubroles.contains(subrole) { return "a dialog" }
            return "another window"
        }
        if node.role == "AXSheet" { return "a dialog" }
        if let subrole, dialogSubroles.contains(subrole) { return "a dialog" }
        switch node.role {
        case "AXPopover": return "a popover"
        case "AXMenu": return "a menu"
        case "AXDrawer": return "a drawer"
        case "AXButton": return "a button"
        case "AXLink": return "a link"
        case "AXTextField": return "a text field"
        case "AXTextArea": return "a text area"
        case "AXSearchField": return "a search field"
        case "AXCheckBox": return "a checkbox"
        case "AXRadioButton": return "a radio button"
        case "AXMenuItem": return "a menu item"
        case "AXMenuBarItem": return "a menu bar item"
        case "AXPopUpButton": return "a pop-up button"
        case "AXComboBox": return "a combo box"
        case "AXSlider": return "a slider"
        case "AXStepper": return "a stepper"
        case "AXTab": return "a tab"
        case "AXDisclosureTriangle": return "a disclosure button"
        case "AXGroup": return "a group"
        case "AXCell": return "a cell"
        case "AXRow": return "a row"
        case "AXColorWell": return "a color well"
        case "AXDateField": return "a date field"
        case "AXSegmentedControl": return "a segmented control"
        case "AXList": return "a list"
        case "AXTable": return "a table"
        case "AXToolbar": return "a toolbar"
        case "AXImage": return "an image"
        case "AXStaticText": return "text"
        case "AXWebArea": return "a web area"
        case "AXScrollArea": return "a scroll area"
        default:
            return node.isActionable ? "a control" : "an area"
        }
    }
}
