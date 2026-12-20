import ApplicationServices
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// #1297: a Background left-click on a non-pressable row/cell selects it via
/// Accessibility before falling back to pid events.
@Suite struct BackgroundSidebarClickTests {
    func executor() -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: .background, poster: poster)
        e.resolveOpen = { _ in .app(path: "/tmp/FixtureApp.app") }
        e.performOpen = { _, _ in nil }
        e.runningPID = { _ in 42 }
        _ = e.execute(.open(target: "FixtureApp"), mapping: nil)  // route to stub pid 42
        return (e, poster)
    }

    @Test func backgroundClickSelectsARowByAXBeforePostingEvents() {
        let (e, poster) = executor()
        let node = AXNode.application(pid: 42)
        var hitPoint: CGPoint?
        e.backgroundHit = { _, p in hitPoint = p; return node }
        e.axSelect = { n in CFEqual(n.element, node.element) }
        let out = e.background(.click(x: 10, y: 20, button: .left, count: 1), planned: [],
                               planHeld: HeldState(), cursor: CGPoint(x: 10, y: 20), selection: nil)
        #expect(out.ok && out.via == "ax-select")
        #expect(hitPoint == CGPoint(x: 10, y: 20))
        #expect(poster.log.isEmpty && e.postedCount == 0)
    }

    @Test func refusedAXSelectionFallsBackToPidEvents() {
        let (e, poster) = executor()
        e.backgroundHit = { _, _ in AXNode.application(pid: 42) }
        e.axSelect = { _ in false }
        let out = e.background(.click(x: 10, y: 20, button: .left, count: 1), planned: [],
                               planHeld: HeldState(), cursor: CGPoint(x: 10, y: 20), selection: nil)
        #expect(out.via != "ax-select")
        #expect(poster.log.isEmpty)  // planned was empty: no event posted either
    }

    @Test func axSelectionIsTriedOnlyAfterTextAndPressPaths() {
        // The synthetic hit is an application element, so neither the text nor
        // the press path matches and selection is consulted once.
        let (e, _) = executor()
        var asked = 0
        e.backgroundHit = { _, _ in AXNode.application(pid: 42) }
        e.axSelect = { _ in asked += 1; return false }
        let out = e.background(.click(x: 10, y: 20, button: .left, count: 1), planned: [],
                               planHeld: HeldState(), cursor: CGPoint(x: 10, y: 20), selection: nil)
        #expect(!out.ok || out.via != "ax-select")
        #expect(asked == 1)
    }

    @Test func labelInsideButtonInSelectableRowPressesButtonNotRowSelection() {
        let (e, poster) = executor()
        let node = AXNode.application(pid: 42)
        var pressed = 0
        var selected = 0
        let row = Executor.AXClickTarget(role: "AXRow", node: node)
        let button = Executor.AXClickTarget(role: "AXButton", actions: [kAXPressAction],
                                            parent: { row }, press: { pressed += 1; return true })
        let label = Executor.AXClickTarget(role: "AXStaticText", parent: { button })
        let saved = e.axClickTarget
        e.axClickTarget = { _ in label }
        defer { e.axClickTarget = saved }
        e.backgroundHit = { _, _ in node }
        e.axSelect = { _ in selected += 1; return true }
        let out = e.background(.click(x: 10, y: 20, button: .left, count: 1), planned: [],
                               planHeld: HeldState(), cursor: CGPoint(x: 10, y: 20), selection: nil)
        #expect(out.ok && out.via == "ax-press")
        #expect(pressed == 1 && selected == 0)
        #expect(poster.log.isEmpty && e.postedCount == 0)
    }

    @Test func focusPathIsTriedBeforeSelectionAcrossAncestors() {
        let (e, _) = executor()
        let node = AXNode.application(pid: 42)
        var focused = 0
        var selected = 0
        let row = Executor.AXClickTarget(role: "AXRow", node: node)
        let field = Executor.AXClickTarget(role: "AXTextField", node: AXNode.application(pid: 43),
                                           parent: { row }, focus: { focused += 1; return true })
        let label = Executor.AXClickTarget(role: "AXStaticText", parent: { field })
        let saved = e.axClickTarget
        e.axClickTarget = { _ in label }
        defer { e.axClickTarget = saved }
        e.backgroundHit = { _, _ in node }
        e.axSelect = { _ in selected += 1; return true }
        let out = e.background(.click(x: 10, y: 20, button: .left, count: 1), planned: [],
                               planHeld: HeldState(), cursor: CGPoint(x: 10, y: 20), selection: nil)
        #expect(out.ok && out.via == "ax-focus")
        #expect(focused == 1 && selected == 0)
    }

    @Test func declinedSelectionFallsBackToPidEventsWithOneClickPlan() throws {
        let (e, poster) = executor()
        let node = AXNode.application(pid: 42)
        var selected = 0
        let row = Executor.AXClickTarget(role: "AXRow", node: node)
        let label = Executor.AXClickTarget(role: "AXStaticText", node: node, parent: { row })
        let saved = e.axClickTarget
        e.axClickTarget = { _ in label }
        defer { e.axClickTarget = saved }
        e.backgroundHit = { _, _ in node }
        e.axSelect = { _ in selected += 1; return false }
        let mapping = Mapping(shotW: 1000, shotH: 1000,
                              display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
        var held = HeldState()
        let planned = try EventPlanner.plan(.click(x: 10, y: 20, button: .left, count: 1), mapping: mapping, held: &held)
        let out = e.background(.click(x: 10, y: 20, button: .left, count: 1), planned: planned,
                               planHeld: held, cursor: CGPoint(x: 10, y: 20), selection: nil)
        #expect(out.ok && out.via == "pid-events")
        #expect(selected == 1)
        #expect(out.planned == planned)
        #expect(out.planned.filter { $0.kind == .mouseDown }.count == 1)
        #expect(out.planned.filter { $0.kind == .mouseUp }.count == 1)
        #expect(poster.log.count == planned.count)
        #expect(e.postedCount == planned.count)
        #expect(poster.log.allSatisfy { $0.1 == .process(42) })
    }

    @Test func onlyRowAndCellRolesAreSelectable() {
        #expect(AXNode.selectRoles.contains("AXRow") && AXNode.selectRoles.contains("AXCell"))
        #expect(!AXNode.selectRoles.contains("AXButton") && !AXNode.selectRoles.contains("AXApplication"))
    }
}
