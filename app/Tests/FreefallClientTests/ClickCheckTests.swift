import Foundation
import Testing
@testable import FreefallClient

@Suite struct ClickCheckTests {
    func node(_ role: String, subrole: String? = nil, name: String? = nil, identifier: String? = nil,
              actionable: Bool = false, sameAsTarget: Bool = false) -> ClickCheck.HitNode
    {
        ClickCheck.HitNode(role: role, subrole: subrole, name: name, identifier: identifier,
                           isActionable: actionable, sameAsTarget: sameAsTarget)
    }

    /// The "what stands in the way" text of a blocked verdict, if the click was blocked.
    func blockedText(_ own: [ClickCheck.HitNode], hasTarget: Bool = true) -> String? {
        if case .blocked(let what) = ClickCheck.judgeHit(own, hasTarget: hasTarget) { return what }
        return nil
    }

    /// The "what was hit" text of an elsewhere verdict, if the click landed elsewhere.
    func elsewhereText(_ own: [ClickCheck.HitNode], hasTarget: Bool = true) -> String? {
        if case .elsewhere(let what) = ClickCheck.judgeHit(own, hasTarget: hasTarget) { return what }
        return nil
    }

    @Test func theTargetItselfIsOnTarget() {
        let own = [node("AXButton", name: "Save", actionable: true, sameAsTarget: true)]
        #expect(ClickCheck.judgeHit(own, hasTarget: true) == .onTarget)
    }

    @Test func theTargetWinsOverACoverInTheSameChain() {
        // A sheet that holds the target is not covering it.
        let own = [node("AXButton", name: "Save", actionable: true, sameAsTarget: true), node("AXSheet")]
        #expect(ClickCheck.judgeHit(own, hasTarget: true) == .onTarget)
    }

    @Test func aSheetOverTheTargetBlocks() {
        #expect(blockedText([node("AXSheet")])?.contains("dialog") == true)
        // The cover beats another control in the same chain: the sheet is what the click would land in.
        #expect(blockedText([node("AXButton", name: "Cancel", actionable: true), node("AXSheet")])?.contains("dialog") == true)
    }

    @Test func aPopoverAMenuAndADrawerBlock() {
        for (role, word) in [("AXPopover", "popover"), ("AXMenu", "menu"), ("AXDrawer", "drawer")] {
            #expect(blockedText([node(role)])?.contains(word) == true)
        }
    }

    @Test func anotherWindowOfTheSameAppBlocks() {
        // Window-level checks only look at other apps; this window belongs to
        // the target's own app and still covers the target.
        #expect(blockedText([node("AXWindow")]) == "another window")
    }

    @Test func aFloatingWindowBlocksAndIsNamedAsOne() {
        // A floating panel of the same app covers the target as well.
        #expect(blockedText([node("AXWindow", subrole: "AXFloatingWindow")]) == "a floating window")
    }

    @Test func dialogSubrolesBlock() {
        for subrole in ["AXDialog", "AXSystemDialog", "AXApplicationDialog"] {
            #expect(blockedText([node("AXGroup", subrole: subrole)])?.contains("dialog") == true)
        }
        #expect(blockedText([node("AXGroup", subrole: "AXFloatingWindow")])?.contains("dialog") == true)
    }

    @Test func anotherActionableControlBlocksOnlyWithATarget() {
        let own = [node("AXButton", name: "Cancel", actionable: true)]
        #expect(blockedText(own)?.contains("button") == true)
        #expect(blockedText(own, hasTarget: false) == nil)
        #expect(elsewhereText(own, hasTarget: false)?.contains("button") == true)
    }

    @Test func staticTextAndImagesAreElsewhere() {
        #expect(elsewhereText([node("AXStaticText")]) == "text")
        #expect(elsewhereText([node("AXImage")]) == "an image")
        #expect(elsewhereText([node("AXStaticText")], hasTarget: false) == "text")
        #expect(elsewhereText([node("AXImage")], hasTarget: false) == "an image")
    }

    @Test func anEmptyChainIsUnknown() {
        #expect(ClickCheck.judgeHit([], hasTarget: true) == .unknown)
        #expect(ClickCheck.judgeHit([], hasTarget: false) == .unknown)
    }

    @Test func withoutATargetNothingIsBlocked() {
        // No target means nothing can be covered: a cover is only reported.
        #expect(blockedText([node("AXSheet")], hasTarget: false) == nil)
        #expect(elsewhereText([node("AXSheet")], hasTarget: false)?.contains("dialog") == true)
    }

    @Test func ownChainDropsTheAncestorsItSharesWithTheTarget() {
        // The click landed on a button inside a sheet; the target sits in the
        // same window. The window and the application are shared, the sheet
        // is not: it is the cover.
        let hit = node("AXButton", name: "Cancel", actionable: true)
        let ancestors = [node("AXSheet"), node("AXWindow"), node("AXApplication")]
        let targetChain = [node("AXStaticText", name: "Report"), node("AXWindow"), node("AXApplication")]
        let own = ClickCheck.ownChain(hit: hit, hitAncestors: ancestors, targetChain: targetChain)
        #expect(own.map(\.role) == ["AXButton", "AXSheet"])
        #expect(ClickCheck.judgeHit(own, hasTarget: true) == .blocked("a dialog"))
    }

    @Test func ownChainKeepsEverythingWithoutATargetChain() {
        let hit = node("AXButton", name: "Cancel", actionable: true)
        let ancestors = [node("AXGroup"), node("AXWindow"), node("AXApplication")]
        let own = ClickCheck.ownChain(hit: hit, hitAncestors: ancestors, targetChain: [])
        #expect(own.map(\.role) == ["AXButton", "AXGroup", "AXWindow", "AXApplication"])
    }

    @Test func ownChainKeepsTheHitNodeEvenWhenItLooksLikeTheTarget() {
        // Accessibility can hand back another handle for the target itself:
        // the caller says so with sameAsTarget, so the hit node must survive
        // the pruning or the onTarget verdict would be lost.
        let hit = node("AXButton", name: "Save", actionable: true, sameAsTarget: true)
        let targetChain = [node("AXButton", name: "Save"), node("AXWindow"), node("AXApplication")]
        let own = ClickCheck.ownChain(hit: hit, hitAncestors: [node("AXWindow"), node("AXApplication")], targetChain: targetChain)
        #expect(own.count == 1 && own[0].sameAsTarget)
        #expect(ClickCheck.judgeHit(own, hasTarget: true) == .onTarget)
    }

    @Test func describeUsesEnglishWords() {
        #expect(ClickCheck.describe(node("AXSheet")) == "a dialog")
        #expect(ClickCheck.describe(node("AXPopover")) == "a popover")
        #expect(ClickCheck.describe(node("AXMenu")) == "a menu")
        #expect(ClickCheck.describe(node("AXDrawer")) == "a drawer")
        #expect(ClickCheck.describe(node("AXWindow")) == "another window")
        #expect(ClickCheck.describe(node("AXButton")) == "a button")
        #expect(ClickCheck.describe(node("AXStaticText")) == "text")
        #expect(ClickCheck.describe(node("AXImage")) == "an image")
        #expect(ClickCheck.describe(node("AXWebArea")) == "a web area")
        #expect(ClickCheck.describe(node("AXScrollArea")) == "a scroll area")
    }

    @Test func describeCarriesTheNameAndTheIdentifier() {
        #expect(ClickCheck.describe(node("AXSheet", name: "Delete Report 12?", identifier: "e15"))
                == "a dialog \"Delete Report 12?\" (e15)")
        #expect(ClickCheck.describe(node("AXButton", name: "Save")) == "a button \"Save\"")
        #expect(ClickCheck.describe(node("AXButton", identifier: "e7")) == "a button (e7)")
    }

    @Test func isCoverKnowsOverlaysAndDialogs() {
        #expect(ClickCheck.isCover(node("AXSheet")))
        #expect(ClickCheck.isCover(node("AXPopover")))
        #expect(ClickCheck.isCover(node("AXMenu")))
        #expect(ClickCheck.isCover(node("AXDrawer")))
        #expect(ClickCheck.isCover(node("AXWindow")))
        #expect(ClickCheck.isCover(node("AXGroup", subrole: "AXDialog")))
        #expect(!ClickCheck.isCover(node("AXButton")))
        #expect(!ClickCheck.isCover(node("AXStaticText")))
        #expect(ClickCheck.coverRoles == ["AXSheet", "AXPopover", "AXMenu", "AXDrawer", "AXWindow"])
        #expect(ClickCheck.dialogSubroles == ["AXDialog", "AXSystemDialog", "AXFloatingWindow", "AXApplicationDialog"])
    }

    @Test func sameIdentityComparesRoleSubroleNameAndIdentifier() {
        let a = node("AXButton", subrole: "AXStandardButton", name: "Save", identifier: "e3")
        #expect(a.sameIdentity(as: node("AXButton", subrole: "AXStandardButton", name: "Save", identifier: "e3")))
        #expect(!a.sameIdentity(as: node("AXButton", subrole: "AXStandardButton", name: "Save", identifier: "e4")))
        #expect(!a.sameIdentity(as: node("AXButton", subrole: nil, name: "Save", identifier: "e3")))
        #expect(!a.sameIdentity(as: node("AXStaticText", subrole: "AXStandardButton", name: "Save", identifier: "e3")))
    }
}
