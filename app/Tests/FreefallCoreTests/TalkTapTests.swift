import Foundation
import Testing
@testable import FreefallCore

/// The talk shortcut on a fake clock: hold, one tap, two taps (lock), and stop.
@Suite struct TalkTapTests {
    @Test func holdListensUntilRelease() {
        var t = TalkTap()
        #expect(t.down(at: 0, listening: false) == .start)
        #expect(t.up(at: 1.2, listening: true) == .stop)
        #expect(!t.locked)
        #expect(!t.stopPending)
    }

    @Test func holdJustAtTheTapLimitIsAHold() {
        var t = TalkTap()
        _ = t.down(at: 10, listening: false)
        #expect(t.up(at: 10 + TalkTap.tapMax, listening: true) == .stop)
    }

    @Test func oneTapStopsAfterTheWindow() {
        var t = TalkTap()
        #expect(t.down(at: 0, listening: false) == .start)
        #expect(t.up(at: 0.1, listening: true) == .scheduleStop(after: TalkTap.doubleTapWindow))
        #expect(t.stopPending)
        #expect(t.pendingStopFired() == .stop)
        #expect(!t.locked)
        #expect(t.pendingStopFired() == .none)  // a late timer does nothing
    }

    @Test func twoTapsLockAndTheNextPressStops() {
        var t = TalkTap()
        _ = t.down(at: 0, listening: false)
        _ = t.up(at: 0.1, listening: true)
        #expect(t.down(at: 0.3, listening: true) == .lock)
        #expect(t.locked)
        #expect(t.up(at: 0.35, listening: true) == .none)  // the second tap's release
        #expect(t.pendingStopFired() == .none)  // the cancelled timer, if it still fires
        #expect(t.up(at: 5, listening: true) == .none)
        // Locked: the next press stops, and its release does nothing.
        #expect(t.down(at: 30, listening: true) == .stop)
        #expect(!t.locked)
        #expect(t.up(at: 30.1, listening: false) == .none)
    }

    @Test func secondTapAfterTheMicClosedDoesNotLock() {
        var t = TalkTap()
        _ = t.down(at: 0, listening: false)
        _ = t.up(at: 0.1, listening: true)
        #expect(t.down(at: 0.2, listening: false) == .none)
        #expect(!t.locked)
    }

    @Test func afterAStopANewHoldWorks() {
        var t = TalkTap()
        _ = t.down(at: 0, listening: false)
        _ = t.up(at: 0.1, listening: true)
        _ = t.down(at: 0.2, listening: true)
        _ = t.up(at: 0.25, listening: true)
        _ = t.down(at: 10, listening: true)  // stop the lock
        _ = t.up(at: 10.1, listening: false)
        #expect(t.down(at: 20, listening: false) == .start)
        #expect(t.up(at: 21, listening: true) == .stop)
    }

    @Test func releaseWithTheMicClosedDoesNothing() {
        var t = TalkTap()
        _ = t.down(at: 0, listening: false)  // e.g. a missing permission kept it closed
        #expect(t.up(at: 0.1, listening: false) == .none)
        #expect(!t.stopPending)
    }

    @Test func resetClearsTheLock() {
        var t = TalkTap()
        _ = t.down(at: 0, listening: false)
        _ = t.up(at: 0.1, listening: true)
        _ = t.down(at: 0.2, listening: true)
        t.reset()
        #expect(!t.locked)
        #expect(t.down(at: 1, listening: false) == .start)
    }
}
