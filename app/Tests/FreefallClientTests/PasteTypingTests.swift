import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A fake pasteboard for the Executor-level paste tests: the real clipboard
/// is never touched.
private final class PasteboardForExecutor: FailablePasteboardAccess {
    var contents: String?
    private(set) var setTexts: [String] = []
    private(set) var restored = 0

    init(_ contents: String?) { self.contents = contents }

    var string: String? { contents }

    func save() -> [Data] { contents.map { [Data($0.utf8)] } ?? [] }

    func set(_ text: String) {
        setTexts.append(text)
        contents = text
    }

    func restore(_ items: [Data]) {
        restored += 1
        contents = items.first.map { String(decoding: $0, as: UTF8.self) }
    }

    func restoreItems(_ items: [Data]) throws { restore(items) }
}

/// Drive-mode text that is pasted through the pasteboard instead of Unicode
/// events, and the Unicode path it leaves alone.
@Suite struct PasteTypingTests {
    /// A drive-mode executor with the process 42 bound and in front, so a
    /// typed line passes the private-drive checks.
    private func executor(pasteboard: PasteboardForExecutor? = nil, poster: RecordingPoster = RecordingPoster(),
                  front: @escaping () -> pid_t = { 42 }) -> (Executor, RecordingPoster, PasteboardForExecutor) {
        let board = pasteboard ?? PasteboardForExecutor("the user's own clipboard")
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.frontmostPID = front
        e.frontmostWait = 0
        e.boundTarget = { ProcessIdentity(pid: 42, startSec: 1, startUsec: 0) }
        e.targetAlive = { _ in true }
        e.makeClipboardGuard = { ClipboardGuard(pasteboard: board, restoreDelayMs: 0) }
        return (e, poster, board)
    }

    @Test func drivePastesLongAsciiTextAsOneChordAndRestoresTheClipboard() {
        let (e, poster, board) = executor()
        let text = String(repeating: "a", count: 80)
        let out = e.execute(.type(text: text), mapping: nil)
        #expect(out.ok && out.via == "hid-events")
        #expect(board.setTexts == [text])
        #expect(board.contents == "the user's own clipboard")
        #expect(board.restored == 1)
        #expect(out.observed["clipboard"] == "restored")
        let events = poster.log.map(\.0)
        #expect(!events.contains { $0.kind == .unicode })
        let chord = events.filter { $0.kind == .keyDown || $0.kind == .keyUp }.compactMap(\.key)
        #expect(chord == ["cmd", "v", "v", "cmd"])
    }

    @Test func shortAsciiTextStaysOnTheUnicodePathAndNeverTouchesTheClipboard() {
        let (e, poster, board) = executor()
        let out = e.execute(.type(text: "Jev"), mapping: nil)
        #expect(out.ok)
        #expect(poster.log.contains { $0.0.kind == .unicode && $0.0.text == "Jev" })
        #expect(board.setTexts.isEmpty && board.restored == 0)
    }

    @Test func shortChineseTextGoesThroughThePasteboard() {
        let (e, poster, board) = executor()
        let out = e.execute(.type(text: "你好"), mapping: nil)
        #expect(out.ok)
        #expect(board.setTexts == ["你好"])
        #expect(board.contents == "the user's own clipboard")
        #expect(!poster.log.contains { $0.0.kind == .unicode })
    }

    @Test func aPolicyCanKeepNonASCIITextOnUnicodeEvents() {
        let (e, poster, board) = executor()
        e.textInjectionPolicy.nonASCIIUsesPaste = false
        let out = e.execute(.type(text: "你好"), mapping: nil)
        #expect(out.ok)
        #expect(poster.log.contains { $0.0.kind == .unicode && $0.0.text == "你好" })
        #expect(board.setTexts.isEmpty)
    }

    @Test func pastingIsOnlyForDriveAndDryRun() {
        let text = String(repeating: "x", count: 100)
        for mode in [InputMode.background, InputMode.guide] {
            let e = Executor(mode: mode)
            #expect(e.pasteText(for: .type(text: text)) == nil)
        }
        let dry = Executor(mode: .dryRun)
        #expect(dry.pasteText(for: .type(text: text)) == text)
        let drive = Executor(mode: .drive)
        #expect(drive.pasteText(for: .type(text: text)) == text)
    }

    @Test func dryRunPlansTheChordAndNeverTouchesTheClipboard() {
        let poster = RecordingPoster()
        let e = Executor(mode: .dryRun, poster: poster)
        var asked = 0
        e.makeClipboardGuard = { asked += 1; return ClipboardGuard(pasteboard: PasteboardForExecutor(nil), restoreDelayMs: 0) }
        let text = String(repeating: "b", count: 80)
        let out = e.execute(.type(text: text), mapping: nil)
        #expect(out.ok && out.via == "dry-run")
        #expect(asked == 0)
        #expect(poster.log.contains { $0.0.kind == .keyDown && $0.0.key == "v" })
        #expect(!poster.log.contains { $0.0.kind == .unicode })
        #expect(e.pasteText(for: .type(text: text)) == text)
    }

    @Test func aDisabledPolicyKeepsEveryTypeOnUnicodeEvents() {
        let (e, poster, board) = executor()
        e.textInjectionPolicy.enabled = false
        let long = String(repeating: "c", count: 80)
        let out = e.execute(.type(text: long), mapping: nil)
        #expect(out.ok)
        #expect(poster.log.contains { $0.0.kind == .unicode })
        #expect(board.setTexts.isEmpty)
        #expect(e.pasteText(for: .type(text: long)) == nil)
    }

    @Test func thePasteIsNotAttemptedWhenTheSharedAppIsNotInFront() {
        let (e, poster, board) = executor(front: { 999 })
        let out = e.execute(.type(text: String(repeating: "d", count: 80)), mapping: nil)
        #expect(!out.ok && out.error == Executor.keysOffTarget && out.via == "none")
        #expect(poster.log.isEmpty && board.setTexts.isEmpty && board.restored == 0)
    }

    @Test func aPasteGuardThatCouldNotRestoreSaysSo() {
        let failing = FailingRestorePasteboard("keep me")
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.frontmostPID = { 42 }
        e.frontmostWait = 0
        e.boundTarget = { ProcessIdentity(pid: 42, startSec: 1, startUsec: 0) }
        e.targetAlive = { _ in true }
        e.makeClipboardGuard = { ClipboardGuard(pasteboard: failing, restoreDelayMs: 0) }
        let out = e.execute(.type(text: String(repeating: "e", count: 80)), mapping: nil)
        #expect(out.ok)
        #expect(out.observed["clipboard"] == "replaced")
    }
}

/// A pasteboard whose restore is refused: the guard must report it, not crash.
private final class FailingRestorePasteboard: FailablePasteboardAccess {
    var contents: String?
    init(_ contents: String) { self.contents = contents }
    var string: String? { contents }
    func save() -> [Data] { [Data((contents ?? "").utf8)] }
    func set(_ text: String) { contents = text }
    func restore(_ items: [Data]) {}
    func restoreItems(_ items: [Data]) throws { throw CocoaError(.fileWriteUnknown) }
}
