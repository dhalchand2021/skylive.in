import AppKit
import Foundation
import FreefallClient
import Testing

/// A fake pasteboard: the tests never touch the real system pasteboard.
private final class FakeTextPasteboard: FailablePasteboardAccess {
    enum FakeError: Error { case restoreFailed }

    /// The current plain-text contents, `nil` for an empty clipboard.
    var contents: String?
    /// Makes the restore fail, so the guard has to report a changed clipboard.
    var failRestore = false
    private(set) var saveCount = 0
    private(set) var setCount = 0
    private(set) var restoreCount = 0

    init(contents: String? = nil) {
        self.contents = contents
    }

    var string: String? { contents }

    func save() -> [Data] {
        saveCount += 1
        guard let contents else { return [] }
        return [Data(contents.utf8)]
    }

    func set(_ text: String) {
        setCount += 1
        contents = text
    }

    func restore(_ items: [Data]) {
        // The non-throwing path of the protocol: a failure keeps the new content.
        do { try restoreItems(items) } catch { }
    }

    func restoreItems(_ items: [Data]) throws {
        restoreCount += 1
        if failRestore { throw FakeError.restoreFailed }
        guard let first = items.first else {
            contents = nil  // nothing was saved, so the clipboard is cleared
            return
        }
        contents = String(data: first, encoding: .utf8)
    }
}

@Suite struct TextInjectionTests {
    // MARK: - plan

    @Test func shortASCIITextUsesUnicodeEvents() {
        #expect(TextInjection.plan(text: "hello") == .unicodeChunks(["hello"]))
        #expect(TextInjection.plan(text: "") == .unicodeChunks([]))
    }

    @Test func textLongerThanTheThresholdUsesThePasteboard() {
        let policy = TextInjection.Policy(pasteLengthThreshold: 10)
        // Exactly at the threshold stays on Unicode events, one unit past it pastes.
        #expect(TextInjection.plan(text: "0123456789", policy: policy) == .unicodeChunks(["0123456789"]))
        #expect(TextInjection.plan(text: "0123456789A", policy: policy) == .paste("0123456789A"))
        // A threshold of 0 disables the length rule.
        let noThreshold = TextInjection.Policy(pasteLengthThreshold: 0)
        #expect(TextInjection.plan(text: String(repeating: "x", count: 500), policy: noThreshold)
            == .unicodeChunks(TextInjection.chunks(String(repeating: "x", count: 500))))
    }

    @Test func nonASCIITextUsesThePasteboard() {
        #expect(TextInjection.plan(text: "你好") == .paste("你好"))
        #expect(TextInjection.plan(text: "😀") == .paste("😀"))
        // The policy can turn that off again.
        let asciiOnly = TextInjection.Policy(nonASCIIUsesPaste: false)
        #expect(TextInjection.plan(text: "你好", policy: asciiOnly) == .unicodeChunks(["你好"]))
    }

    @Test func disabledPolicyAlwaysUsesUnicodeEvents() {
        let policy = TextInjection.Policy(enabled: false)
        #expect(TextInjection.plan(text: "你好", policy: policy) == .unicodeChunks(["你好"]))
        let long = String(repeating: "x", count: 200)
        #expect(TextInjection.plan(text: long, policy: policy) == .unicodeChunks(TextInjection.chunks(long)))
    }

    @Test func defaultPolicyUsesTheFortyUnitThreshold() {
        #expect(TextInjection.Policy.default.pasteLengthThreshold == 40)
        #expect(TextInjection.Policy.default.nonASCIIUsesPaste)
        #expect(TextInjection.Policy.default.enabled)
        // 40 units stay on Unicode events, 41 units go through the pasteboard.
        let exact = String(repeating: "x", count: 40)
        #expect(TextInjection.plan(text: exact) == .unicodeChunks(TextInjection.chunks(exact)))
        let over = String(repeating: "x", count: 41)
        #expect(TextInjection.plan(text: over) == .paste(over))
    }

    // MARK: - chunks

    @Test func chunksRespectTheUTF16Limit() {
        let text = String(repeating: "a", count: 45)
        let chunks = TextInjection.chunks(text, limit: 20)
        #expect(chunks.count == 3)
        #expect(chunks[0].utf16.count == 20)
        #expect(chunks[1].utf16.count == 20)
        #expect(chunks[2].utf16.count == 5)
        #expect(chunks.allSatisfy { $0.utf16.count <= 20 })
        #expect(chunks.joined() == text)
    }

    @Test func chunksNeverSplitASurrogatePairOrACombiningMark() {
        let emoji = "😀"  // one Character, two UTF-16 units
        #expect(TextInjection.chunks("a\(emoji)b", limit: 2) == ["a", emoji, "b"])
        #expect(TextInjection.chunks("你好", limit: 1) == ["你", "好"])
        let combined = "e\u{0301}"  // e + combining acute accent
        #expect(TextInjection.chunks(combined, limit: 2) == [combined])
        // A character that cannot fit into the limit is still kept whole: splitting it
        // would break the surrogate pair.
        #expect(TextInjection.chunks(emoji, limit: 1) == [emoji])
    }

    @Test func emptyTextHasNoChunksAndTheLimitIsClampedToOne() {
        #expect(TextInjection.chunks("").isEmpty)
        #expect(TextInjection.chunks("abc", limit: 0) == ["a", "b", "c"])
        #expect(TextInjection.chunks("abc", limit: -5) == ["a", "b", "c"])
    }

    @Test func theDefaultChunkLimitMatchesTheEventPlan() {
        #expect(TextInjection.chunks(String(repeating: "a", count: 21)).count == 2)
        #expect(TextInjection.chunks(String(repeating: "a", count: 21)).allSatisfy { $0.utf16.count <= 20 })
    }

    // MARK: - isASCII

    @Test func isASCIIDetectsNonASCIIText() {
        #expect(TextInjection.isASCII("hello world"))
        #expect(TextInjection.isASCII(""))
        #expect(TextInjection.isASCII("!@#$%^&*() 123"))
        #expect(!TextInjection.isASCII("你好"))
        #expect(!TextInjection.isASCII("😀"))
        #expect(!TextInjection.isASCII("café"))
    }

    // MARK: - ClipboardGuard

    @Test func theGuardHoldsTheTextDuringThePasteAndRestoresAfterwards() {
        let pasteboard = FakeTextPasteboard(contents: "original")
        let clipboardGuard = ClipboardGuard(pasteboard: pasteboard, restoreDelayMs: 1)
        var seenDuringPaste: String?
        let restored = clipboardGuard.withText("injected") { seenDuringPaste = pasteboard.string }
        #expect(seenDuringPaste == "injected")
        #expect(restored)
        #expect(pasteboard.string == "original")
        #expect(pasteboard.saveCount == 1)
        #expect(pasteboard.setCount == 1)
        #expect(pasteboard.restoreCount == 1)
    }

    @Test func theGuardClearsAnEmptyClipboardAgain() {
        let pasteboard = FakeTextPasteboard(contents: nil)
        let clipboardGuard = ClipboardGuard(pasteboard: pasteboard, restoreDelayMs: 1)
        let restored = clipboardGuard.withText("injected") { #expect(pasteboard.string == "injected") }
        #expect(restored)
        #expect(pasteboard.string == nil)
    }

    @Test func aFailedRestoreIsReportedAndKeepsTheNewContent() {
        let pasteboard = FakeTextPasteboard(contents: "original")
        pasteboard.failRestore = true
        let clipboardGuard = ClipboardGuard(pasteboard: pasteboard, restoreDelayMs: 1)
        // The error is caught inside the guard, so nothing is thrown at the caller.
        let restored = clipboardGuard.withText("injected") { }
        #expect(!restored)
        #expect(pasteboard.string == "injected")
    }

    @Test func theDefaultRestoreDelayIsFourHundredMilliseconds() {
        #expect(ClipboardGuard.restoreDelayMs == 400)
        // The default initializer uses that delay.
        let pasteboard = FakeTextPasteboard(contents: "original")
        let clipboardGuard = ClipboardGuard(pasteboard)
        #expect(clipboardGuard.withText("injected") { })
        #expect(pasteboard.string == "original")
    }

    // MARK: - SystemPasteboard

    @Test func aSavedPasteboardComesBackWithEveryType() {
        // A pasteboard of its own, so the test never touches the user's clipboard.
        let board = NSPasteboard(name: NSPasteboard.Name("com.freefall.textinjection.tests.\(UUID().uuidString)"))
        let pasteboard = SystemPasteboard(board)
        board.clearContents()
        let item = NSPasteboardItem()
        item.setString("hello probe", forType: .string)
        item.setData(Data([0x89, 0x50, 0x4e, 0x47]), forType: .png)
        board.writeObjects([item])

        let snapshot = pasteboard.save()
        #expect(!snapshot.isEmpty)
        pasteboard.set("injected")
        #expect(pasteboard.string == "injected")

        pasteboard.restore(snapshot)
        #expect(pasteboard.string == "hello probe")
        #expect(board.data(forType: .png) == Data([0x89, 0x50, 0x4e, 0x47]))
        #expect(board.pasteboardItems?.count == 1)
        #expect(board.pasteboardItems?.first?.types.count == 2)
    }

    @Test func anEmptyPasteboardIsRestoredEmpty() {
        let board = NSPasteboard(name: NSPasteboard.Name("com.freefall.textinjection.tests.\(UUID().uuidString)"))
        let pasteboard = SystemPasteboard(board)
        board.clearContents()
        let snapshot = pasteboard.save()
        #expect(snapshot.isEmpty)
        pasteboard.set("injected")
        pasteboard.restore(snapshot)
        #expect(pasteboard.string == nil)
    }
}
