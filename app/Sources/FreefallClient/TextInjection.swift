// Text injection policy and pasteboard guard.
//
// The paste-then-restore strategy follows PauliBot
// (https://github.com/cybopal/PauliBot), Copyright 2026 CyboPal, Apache License 2.0:
// pasting through the system pasteboard with ⌘V bypasses IMEs and handles long and
// non-ASCII text reliably. This is an independent implementation with an injectable
// pasteboard so the policy can be tested without touching the user's clipboard.

import AppKit
import Foundation

/// Decides how a `type` command reaches the target application.
///
/// Freefall types with `.unicode` CGEvents (see `EventPlan`, `case .type`). Unicode
/// events bypass the input method, so Chinese and emoji arrive even while a Pinyin
/// IME is active, but the path has two weaknesses:
///
/// 1. Every 20 UTF-16 units need their own event, so long text becomes a long stream
///    of events that some applications start to drop.
/// 2. Some applications ignore synthetic Unicode events altogether (self-drawn input
///    fields, Electron `contenteditable`, ...): the text is "typed" but never shows up.
///
/// Pasting through the system pasteboard with ⌘V has neither problem, but it touches
/// the user's clipboard, so it is only used when it is likely to be needed and the
/// clipboard is always restored afterwards (see `ClipboardGuard`).
///
/// This layer is pure policy plus an injectable system boundary, so the decisions can
/// be unit tested without typing into anything or reading the user's clipboard.
public enum TextInjection {
    /// How the text is delivered.
    public enum Method: Equatable {
        /// Unicode key events, chunked (bypasses IMEs, works for most apps).
        case unicodeChunks([String])
        /// Through the pasteboard with ⌘V (bypasses IMEs, reliable for long and non-ASCII text).
        case paste(String)
    }

    /// When to prefer the pasteboard.
    public struct Policy: Equatable, Sendable {
        /// Text longer than this goes through the pasteboard (0 disables).
        ///
        /// The length is counted in UTF-16 code units, the same unit `chunks` and
        /// `EventPlan.typeChunk` use, because that is what decides how many Unicode
        /// events the text would need.
        public var pasteLengthThreshold: Int
        /// Text with any non-ASCII character goes through the pasteboard.
        public var nonASCIIUsesPaste: Bool
        /// Master switch.
        public var enabled: Bool
        public init(pasteLengthThreshold: Int = 40, nonASCIIUsesPaste: Bool = true, enabled: Bool = true) {
            self.pasteLengthThreshold = pasteLengthThreshold
            self.nonASCIIUsesPaste = nonASCIIUsesPaste
            self.enabled = enabled
        }
        public static let `default` = Policy()
    }

    /// The delivery method for `text`.
    public static func plan(text: String, policy: Policy = .default) -> Method {
        // The master switch keeps the old behaviour: every `type` becomes Unicode
        // events and the clipboard is never touched.
        guard policy.enabled else { return .unicodeChunks(chunks(text)) }
        // Non-ASCII text goes through the pasteboard. Unicode events are the part
        // IMEs and self-drawn fields handle worst, while pasting Chinese or emoji is
        // reliable everywhere.
        if policy.nonASCIIUsesPaste, !isASCII(text) { return .paste(text) }
        // Long text also prefers the pasteboard: the Unicode path needs one event per
        // 20 UTF-16 units, and long input is exactly where applications drop events.
        if policy.pasteLengthThreshold > 0, text.utf16.count > policy.pasteLengthThreshold {
            return .paste(text)
        }
        return .unicodeChunks(chunks(text))
    }

    /// Split text into unicode chunks of at most `limit` UTF-16 units (Freefall's EventPlan uses 20).
    ///
    /// Chunk boundaries always fall on `Character` boundaries: a surrogate pair (an
    /// emoji) or a combining sequence (an accented letter) must never be split across
    /// two events, or the app receives mojibake instead of the character. A single
    /// character that is longer than `limit` on its own (an emoji with `limit` 1) is
    /// therefore emitted whole: breaking it would corrupt the character.
    public static func chunks(_ text: String, limit: Int = 20) -> [String] {
        let maxUnits = max(1, limit)  // a limit below one would never make progress
        var result: [String] = []
        var current = ""
        var units = 0
        for character in text {
            let characterUnits = character.utf16.count
            if !current.isEmpty, units + characterUnits > maxUnits {
                result.append(current)
                current = ""
                units = 0
            }
            current.append(character)
            units += characterUnits
        }
        if !current.isEmpty { result.append(current) }
        return result
    }

    /// True when every scalar is ASCII.
    public static func isASCII(_ text: String) -> Bool {
        text.unicodeScalars.allSatisfy { $0.isASCII }
    }
}

/// The system pasteboard, behind a protocol so tests can fake it.
public protocol PasteboardAccess: AnyObject {
    /// The plain-text contents, if any.
    var string: String? { get }
    /// Save the current contents for a later restore.
    ///
    /// The returned blobs are an opaque snapshot of the pasteboard items, private to
    /// the implementation that produced them: `restore` gets them back unchanged.
    func save() -> [Data]
    /// Replace the contents with `text`.
    func set(_ text: String)
    /// Restore previously saved contents.
    func restore(_ items: [Data])
}

/// Optional refinement of `PasteboardAccess` for pasteboards that can fail.
///
/// `ClipboardGuard` prefers this when the pasteboard implements it, so a refused
/// restore is reported (the injected text stays on the clipboard and the caller is
/// told the clipboard changed) instead of being silently ignored. `PasteboardAccess`
/// itself stays non-throwing, so simple pasteboards and test fakes stay trivial.
public protocol FailablePasteboardAccess: PasteboardAccess {
    /// Restore previously saved contents, throwing when the pasteboard refuses the write.
    func restoreItems(_ items: [Data]) throws
}

/// Save the pasteboard, put the text in, let the caller paste, then restore.
///
/// The guard exists so the user's clipboard is not left holding the text that was
/// typed for them: the contents are saved before the paste and restored afterwards.
/// The restore is deliberately conservative - the target application needs a moment to
/// read the pasteboard, and when the restore fails the new content is kept and the
/// caller is told the clipboard changed, because a silent failure would leave the
/// typed text on the user's clipboard.
public final class ClipboardGuard {
    /// How long to wait before restoring, so the target app can read the pasteboard (ms).
    public static let restoreDelayMs: Int = 400

    private let pasteboard: PasteboardAccess
    private let restoreDelayMs: Int

    public init(_ pasteboard: PasteboardAccess) {
        self.pasteboard = pasteboard
        self.restoreDelayMs = Self.restoreDelayMs
    }

    /// A guard with its own restore delay; the short delay is a test seam, the
    /// production guard uses `restoreDelayMs`.
    public init(pasteboard: PasteboardAccess, restoreDelayMs: Int) {
        self.pasteboard = pasteboard
        self.restoreDelayMs = restoreDelayMs
    }

    /// Save, set the text, run `body` (the caller posts ⌘V and waits), then restore.
    /// Returns whether the original contents were restored.
    @discardableResult
    public func withText(_ text: String, body: () -> Void) -> Bool {
        // Read the plain-text contents before saving them: they are what a restore
        // has to bring back, and comparing them afterwards tells us whether the
        // restore really happened.
        let original = pasteboard.string
        let saved = pasteboard.save()
        pasteboard.set(text)
        body()
        // The target app reads the pasteboard on its own schedule; restoring right
        // away would swap the content back before the paste happened.
        if restoreDelayMs > 0 {
            Thread.sleep(forTimeInterval: Double(restoreDelayMs) / 1000)
        }
        do {
            try restore(saved)
        } catch {
            // The restore failed: the new content stays on the clipboard (so the
            // paste still works) and the caller reports "clipboard changed".
            return false
        }
        // A restore that silently did nothing would leave the typed text on the
        // user's clipboard, so the result is checked instead of assumed.
        return pasteboard.string == original
    }

    /// Restore through a throwing path, so a pasteboard that reports a failure
    /// cannot take the whole command down.
    private func restore(_ items: [Data]) throws {
        if let failable = pasteboard as? FailablePasteboardAccess {
            try failable.restoreItems(items)
            return
        }
        // `PasteboardAccess.restore` is non-throwing, but the call still goes
        // through a throwing shim: an implementation that surfaces an error has to
        // end up in the catch above, not in the caller.
        let operation: () throws -> Void = { [pasteboard] in pasteboard.restore(items) }
        try operation()
    }
}
