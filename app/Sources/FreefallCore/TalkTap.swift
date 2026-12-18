import Foundation

/// The talk shortcut: hold to talk, or tap it twice to lock the microphone open.
///
/// - Hold (a press of `tapMax` or longer): listen until release, as before.
/// - One short tap: listen, then stop `doubleTapWindow` after release, which
///   leaves time for a second tap.
/// - Two short taps inside the window: the microphone stays open (it never
///   closed after the first tap, so nothing said is cut) until the next press.
/// - Press while locked: stop and send.
///
/// Pure state with the time passed in, so tests run on a fake clock. The app
/// carries out the returned action and calls `pendingStopFired` when a
/// scheduled stop is due.
public struct TalkTap: Sendable, Equatable {
    public enum Action: Equatable, Sendable {
        case none
        case start
        case stop
        /// Stop after this many seconds unless a second tap cancels it.
        case scheduleStop(after: TimeInterval)
        /// Cancel the scheduled stop; the microphone stays open.
        case lock
    }

    /// A press shorter than this is a tap, not a hold.
    public static let tapMax: TimeInterval = 0.3
    /// After a tap, how long a second press has to come to lock.
    public static let doubleTapWindow: TimeInterval = 0.35

    public private(set) var locked = false
    public private(set) var stopPending = false
    private var pressedAt: TimeInterval?
    private var ignoreUp = false

    public init() {}

    /// The shortcut went down. `listening` is whether the microphone is open now.
    public mutating func down(at now: TimeInterval, listening: Bool) -> Action {
        if locked {
            reset()
            ignoreUp = true
            return .stop
        }
        if stopPending {
            stopPending = false
            ignoreUp = true
            guard listening else { return .none }
            locked = true
            return .lock
        }
        ignoreUp = false
        pressedAt = now
        return .start
    }

    /// The shortcut came up.
    public mutating func up(at now: TimeInterval, listening: Bool) -> Action {
        if ignoreUp { ignoreUp = false; return .none }
        if locked { return .none }
        let held = pressedAt.map { now - $0 } ?? .infinity
        pressedAt = nil
        guard listening else { return .none }
        if held >= Self.tapMax { return .stop }
        stopPending = true
        return .scheduleStop(after: Self.doubleTapWindow)
    }

    /// The scheduled stop is due (no second tap came).
    public mutating func pendingStopFired() -> Action {
        guard stopPending else { return .none }
        stopPending = false
        return .stop
    }

    /// Listening ended some other way (Live, the popover button, an error).
    public mutating func reset() {
        locked = false
        stopPending = false
        pressedAt = nil
        ignoreUp = false
    }
}
