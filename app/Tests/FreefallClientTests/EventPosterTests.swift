import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Offline tests for CGEventPoster: every event is captured via `deliverEvent`
/// so nothing is ever posted to the OS.
@Suite struct EventPosterTests {
    private func makePoster(visible: Bool, lockedAt: CGPoint = CGPoint(x: 640, y: 400))
        -> (CGEventPoster, () -> [(CGEvent, PostTarget)], () -> [useconds_t])
    {
        let poster = CGEventPoster()
        var delivered: [(CGEvent, PostTarget)] = []
        var sleeps: [useconds_t] = []
        poster.cursorVisible = { visible }
        poster.systemCursorLocation = { lockedAt }
        poster.sleepMicros = { sleeps.append($0) }
        poster.deliverEvent = { ev, target in delivered.append((ev, target)) }
        return (poster, { delivered }, { sleeps })
    }

    @Test func hiddenCursorMoveSetsAnchorThenPostsChunkedRelativeDeltasAtLockedLocation() throws {
        let locked = CGPoint(x: 640, y: 400)
        let (poster, delivered, sleeps) = makePoster(visible: false, lockedAt: locked)

        // First move under Pointer Lock establishes the anchor without warping or jumping.
        try poster.post(OSEvent(.mouseMove, x: 900, y: 420), to: .system)
        #expect(delivered().isEmpty)
        #expect(poster.lockedAnchor == CGPoint(x: 900, y: 420))

        // Second move (-110, +25) splits into 3 steps (<= 40 pt each), all at the locked location.
        try poster.post(OSEvent(.mouseMove, x: 790, y: 445), to: .system)
        let evs = delivered()
        #expect(evs.count == 3)
        #expect(sleeps() == [12_000, 12_000])

        var sumDX: Int64 = 0
        var sumDY: Int64 = 0
        for (ev, target) in evs {
            #expect(target == .system)
            #expect(ev.type == .mouseMoved)
            #expect(ev.location == locked)
            #expect(ev.getIntegerValueField(.eventSourceUserData) == Freefall.eventTag)
            let dx = ev.getIntegerValueField(.mouseEventDeltaX)
            let dy = ev.getIntegerValueField(.mouseEventDeltaY)
            let rawDX = ev.getIntegerValueField(CGEventPoster.unacceleratedDeltaX)
            let rawDY = ev.getIntegerValueField(CGEventPoster.unacceleratedDeltaY)
            #expect(dx == rawDX && dy == rawDY)
            #expect(abs(dx) <= CGEventPoster.maxRelativeStep && abs(dy) <= CGEventPoster.maxRelativeStep)
            sumDX += dx
            sumDY += dy
        }
        #expect(sumDX == -110 && sumDY == 25)
    }

    @Test func nonMoveEventResetsLockedAnchor() throws {
        let (poster, delivered, _) = makePoster(visible: false)
        try poster.post(OSEvent(.mouseMove, x: 900, y: 420), to: .system)
        #expect(poster.lockedAnchor != nil)

        // Sleep keeps the anchor intact.
        try poster.post(OSEvent(.sleep, ms: 20), to: .system)
        #expect(poster.lockedAnchor == CGPoint(x: 900, y: 420))

        // Non-move input clears the anchor so the next move re-anchors cleanly.
        try poster.post(OSEvent(.mouseDown, x: 500, y: 300), to: .system)
        #expect(poster.lockedAnchor == nil)
        let countAfterDown = delivered().count
        try poster.post(OSEvent(.mouseMove, x: 800, y: 400), to: .system)
        #expect(delivered().count == countAfterDown)
        #expect(poster.lockedAnchor == CGPoint(x: 800, y: 400))
    }

    @Test func visibleDragMovesCursorAndPopulatesBothDeltaFieldPairs() throws {
        let (poster, delivered, sleeps) = makePoster(visible: true)
        try poster.post(OSEvent(.mouseDown, x: 800, y: 420, button: .left), to: .system)
        try poster.post(OSEvent(.mouseDrag, x: 700, y: 450, button: .left), to: .system)

        let drags = delivered().map(\.0).filter { $0.type == .leftMouseDragged }
        #expect(drags.count == 3)
        #expect(sleeps() == [12_000, 12_000])
        #expect(drags.last?.location == CGPoint(x: 700, y: 450))

        var sumDX: Int64 = 0
        var sumDY: Int64 = 0
        for ev in drags {
            let dx = ev.getIntegerValueField(.mouseEventDeltaX)
            let dy = ev.getIntegerValueField(.mouseEventDeltaY)
            #expect(ev.getIntegerValueField(CGEventPoster.unacceleratedDeltaX) == dx)
            #expect(ev.getIntegerValueField(CGEventPoster.unacceleratedDeltaY) == dy)
            sumDX += dx
            sumDY += dy
        }
        #expect(sumDX == -100 && sumDY == 30)
    }

    @Test func hiddenDragStaysAtLockedLocationWithDeltas() throws {
        let locked = CGPoint(x: 500, y: 350)
        let (poster, delivered, _) = makePoster(visible: false, lockedAt: locked)
        try poster.post(OSEvent(.mouseDown, x: 800, y: 420, button: .left), to: .system)
        try poster.post(OSEvent(.mouseDrag, x: 740, y: 430, button: .left), to: .system)

        let drags = delivered().map(\.0).filter { $0.type == .leftMouseDragged }
        #expect(drags.count == 2)
        for ev in drags {
            #expect(ev.location == locked)
        }
        let sumDX = drags.reduce(Int64(0)) { $0 + $1.getIntegerValueField(.mouseEventDeltaX) }
        let sumDY = drags.reduce(Int64(0)) { $0 + $1.getIntegerValueField(.mouseEventDeltaY) }
        #expect(sumDX == -60 && sumDY == 10)
    }

    @Test func backgroundTargetMoveUsesDirectCoordinatesEvenWhenCursorHidden() throws {
        let (poster, delivered, _) = makePoster(visible: false)
        try poster.post(OSEvent(.mouseMove, x: 320, y: 240), to: .process(12345))
        let evs = delivered()
        #expect(evs.count == 1)
        #expect(evs[0].1 == .process(12345))
        #expect(evs[0].0.location == CGPoint(x: 320, y: 240))
    }
}
