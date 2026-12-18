import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import Testing

@testable import FreefallClient
import FreefallCore

/// The confirmation pill never says yes on its own: Now has no Return shortcut,
/// ignores the first 0.5 s, ignores input Freefall posted (tagged, or while
/// the executor acts), and every approval is logged with its source. No
/// event is posted: CGEvents are built only to read their fields.
@Suite struct ConfirmPillTests {
    final class Box: @unchecked Sendable {
        var t = 100.0
        var injected: String?
        var answers: [(String, Bool)] = []
        var log: [String] = []
    }

    func model() -> (BuddyModel, Box) {
        let m = BuddyModel()
        let b = Box()
        m.clock = { b.t }
        m.injectedReason = { b.injected }
        m.onConfirm = { id, ok in b.answers.append((id, ok)) }
        m.onLog = { b.log.append($0) }
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 10)
        return (m, b)
    }

    @Test func nowIgnoresTheFirstHalfSecond() {
        let (m, b) = model()
        b.t = 100.4
        m.answerConfirm(true, source: .click)
        #expect(m.confirm != nil && b.answers.isEmpty)  // still waiting for the user
        #expect(b.log == ["confirmation c1: approval by click ignored: it came less than 0.5 s after the pill appeared"])
        b.t = 100.6
        m.answerConfirm(true, source: .click)
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", true))
    }

    @Test func inputFreefallPostedNeverApproves() {
        for reason in ["the event was posted by Freefall", "Freefall was posting input"] {
            let (m, b) = model()
            b.t = 105
            b.injected = reason
            for source in [BuddyModel.ConfirmSource.click, .key, .accessibility, .program] {
                m.answerConfirm(true, source: source)
            }
            #expect(m.confirm != nil && b.answers.isEmpty)
            #expect(b.log.count == 4 && b.log.allSatisfy { $0.hasSuffix("ignored: \(reason)") })
            // A "no" always counts, whatever sent it.
            m.answerConfirm(false, source: .key)
            #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", false))
        }
    }

    @Test func everyApprovalIsLoggedWithItsSource() {
        for (source, words) in [(BuddyModel.ConfirmSource.click, "click"), (.key, "key"),
                                (.accessibility, "accessibility action")] {
            let (m, b) = model()
            b.t = 101
            m.answerConfirm(true, source: source)
            #expect(b.log == ["confirmation c1 approved (\(words))"])
            #expect(b.answers.count == 1 && b.answers[0].1)
        }
        // A cancel is not an approval: nothing to log.
        let (m, b) = model()
        m.answerConfirm(false)
        #expect(b.log.isEmpty)
    }

    /// Return still on its way from the agent's typed line must not press Now:
    /// the pill has Esc for Cancel and no default action. (Read from the
    /// source: SwiftUI does not expose a view's shortcuts.)
    @Test func nowHasNoReturnShortcut() throws {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("Sources/FreefallClient/UI/BuddyViews.swift")
        let source = try String(contentsOf: file, encoding: .utf8)
        let start = try #require(source.range(of: "public struct ConfirmPill: View {"))
        let end = try #require(source.range(of: "struct PillTextButton", range: start.upperBound..<source.endIndex))
        let pill = String(source[start.lowerBound..<end.lowerBound])
        #expect(!pill.contains(".defaultAction"))
        #expect(pill.contains(".keyboardShortcut(.cancelAction)"))
    }

    // MARK: Freefall's own input

    @Test func theExecutorMarksTheTimeItActs() {
        let tracker = InjectedInput()
        var t = 50.0
        tracker.clock = { t }
        #expect(!tracker.posting)
        tracker.begin()
        #expect(tracker.posting)
        tracker.begin()
        tracker.end()
        #expect(tracker.posting)  // the outer one still runs
        tracker.end()
        t += InjectedInput.grace / 2
        #expect(tracker.posting)  // events still in flight
        t += InjectedInput.grace
        #expect(!tracker.posting)
    }

    @Test func anExecutedLineCountsAsPosting() {
        let tracker = InjectedInput()
        var t = 50.0
        tracker.clock = { t }
        let e = Executor(mode: .drive, poster: RecordingPoster())
        e.injected = tracker
        _ = e.execute(.press(keys: ["return"]), mapping: nil)
        #expect(tracker.posting)
        t += 1
        #expect(!tracker.posting)
    }

    @Test func ourTagIsRecognised() throws {
        let tagged = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        tagged.setIntegerValueField(.eventSourceUserData, value: Freefall.eventTag)
        let plain = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        #expect(InjectedInput.isOurs(tagged))
        #expect(!InjectedInput.isOurs(plain))
        #expect(!InjectedInput.isOurs(nil))
    }

    @Test func theOverlayDropsKeysAndClicksFreefallPosted() throws {
        let key = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        let click = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                         mouseCursorPosition: CGPoint(x: 10, y: 10), mouseButton: .left))
        for (type, event) in [(NSEvent.EventType.keyDown, key), (.leftMouseDown, click)] {
            #expect(!OverlayPanel.dropsInjected(type, event), "a user's \(type) goes through")
            event.setIntegerValueField(.eventSourceUserData, value: Freefall.eventTag)
            #expect(OverlayPanel.dropsInjected(type, event), "Freefall's own \(type) is dropped")
        }
        for type in [NSEvent.EventType.keyUp, .leftMouseUp, .rightMouseDown, .otherMouseUp, .flagsChanged] {
            #expect(OverlayPanel.dropsInjected(type, key))
        }
    }

    // MARK: Layout and clickability

    @MainActor @Test func longSummaryWrapsWithinMaxWidthAndHugsShortText() async throws {
        _ = NSApplication.shared
        // SwiftUI builds its accessibility tree lazily only for an AX client;
        // turn it on for the in-process walk below, then put it back.
        // Let the AX server see this process as an application before asking
        // it for our own app element.
        NSApp.finishLaunching()
        let app = AXUIElementCreateApplication(getpid())
        let enhanced = "AXEnhancedUserInterface" as CFString
        var previous: CFTypeRef?
        let hadPrevious = AXUIElementCopyAttributeValue(app, enhanced, &previous) == .success
        _ = AXUIElementSetAttributeValue(app, enhanced, kCFBooleanTrue)
        defer {
            if hadPrevious, let previous {
                _ = AXUIElementSetAttributeValue(app, enhanced, previous)
            } else {
                _ = AXUIElementSetAttributeValue(app, enhanced, kCFBooleanFalse)
            }
        }

        let shortHost = FirstClickHostingView(rootView: ConfirmPill(
            summary: "Press Send", remaining: 10, total: 10, onApprove: { _ in }, onCancel: {}
        ))
        #expect(shortHost.acceptsFirstMouse(for: nil))
        let shortSize = shortHost.fittingSize
        #expect(shortSize.width > 120 && shortSize.width < 380)
        #expect(shortSize.height >= 34 && shortSize.height <= 40)
        await Task.yield()

        let longSummary = "type \"I found a UI issue with the approval prompt: when the follow-up text is long, it takes up the entire bar and leaves no room for the Approve button. Can you keep the button visible and clickable by letting the text wrap or truncating it instead?\""
        let longHost = FirstClickHostingView(rootView: ConfirmPill(
            summary: longSummary, remaining: 10, total: 10, onApprove: { _ in }, onCancel: {}
        ))
        let longSize = longHost.fittingSize
        #expect(longSize.width <= ConfirmPill.defaultMaxWidth + 1)
        #expect(longSize.width > shortSize.width)
        #expect(longSize.height > shortSize.height && longSize.height <= 72)

        // Render off-screen so we can verify Cancel and Now stay inside the pill frame.
        let win = NSWindow(
            contentRect: CGRect(x: -10_000, y: -10_000, width: longSize.width, height: longSize.height),
            styleMask: .borderless, backing: .buffered, defer: false
        )
        win.contentView = longHost
        longHost.frame = CGRect(origin: .zero, size: longSize)
        win.orderFrontRegardless()
        defer { win.orderOut(nil) }
        win.displayIfNeeded()
        longHost.layoutSubtreeIfNeeded()
        func collectButtons(_ el: AnyObject, into out: inout [(String, CGRect)]) {
            let label = (el.accessibilityLabel?() ?? nil) ?? (el.accessibilityTitle?() ?? nil)
            if let role = el.accessibilityRole?(), role == .button,
               let label,
               let frame = el.accessibilityFrame?() {
                out.append((label, frame))
            }
            if let kids = el.accessibilityChildren?() as? [AnyObject] {
                for k in kids { collectButtons(k, into: &out) }
            }
        }
        var buttons: [(String, CGRect)] = []
        let deadline = ContinuousClock.now + .seconds(2)
        while ContinuousClock.now < deadline {
            buttons.removeAll()
            collectButtons(longHost, into: &buttons)
            if buttons.contains(where: { $0.0 == "Cancel" }) && buttons.contains(where: { $0.0 == "Now" }) { break }
            try await Task.sleep(nanoseconds: 25_000_000)
        }
        let cancel = try #require(buttons.first(where: { $0.0 == "Cancel" })?.1,
                                  "Cancel button is missing from the pill's accessibility tree")
        let now = try #require(buttons.first(where: { $0.0 == "Now" })?.1,
                               "Now button is missing from the pill's accessibility tree")
        let pillFrame = win.frame
        #expect(cancel.width >= 30 && cancel.height >= 18)
        #expect(now.width >= 24 && now.height >= 18)
        #expect(cancel.minX >= pillFrame.minX && cancel.maxX <= pillFrame.maxX + 1)
        #expect(now.minX >= pillFrame.minX && now.maxX <= pillFrame.maxX + 1)
        #expect(cancel.maxX <= now.minX + 1)
        await Task.yield()

        let unbroken = String(repeating: "x", count: 400)
        let unbrokenHost = FirstClickHostingView(rootView: ConfirmPill(
            summary: unbroken, remaining: 10, total: 10, onApprove: { _ in }, onCancel: {}
        ))
        let unbrokenSize = unbrokenHost.fittingSize
        #expect(unbrokenSize.width <= ConfirmPill.defaultMaxWidth + 1)
        #expect(unbrokenSize.height <= 72)
        await Task.yield()

        // LabelPill also stays capped on long text so the Stop button remains visible.
        let labelHost = FirstClickHostingView(rootView: LabelPill(
            state: .working, text: String(repeating: "working ", count: 40), onStop: {}
        ))
        #expect(labelHost.fittingSize.width <= LabelPill.defaultMaxWidth + 1)
    }

    @Test func maxPillWidthFitsNarrowAndDegenerateScreens() {
        #expect(OverlayLayout.maxPillWidth(for: 1512) == ConfirmPill.defaultMaxWidth)
        #expect(OverlayLayout.maxPillWidth(for: 240) == 224)
        #expect(OverlayLayout.maxPillWidth(for: 240) <= 240 - OverlayLayout.edgeInset * 2)
        for width: CGFloat in [0, 8, 16] {
            #expect(OverlayLayout.maxPillWidth(for: width) == 0)
            #expect(OverlayLayout.maxPillWidth(for: width) <= max(0, width - OverlayLayout.edgeInset * 2))
        }
    }

    @Test func overlayLayoutClampsPillInsideScreenBounds() {
        let screen = CGSize(width: 1512, height: 982)
        let maxW = OverlayLayout.maxPillWidth(for: screen.width)
        let pill = CGSize(width: maxW, height: 48)

        let right = OverlayLayout.pillCenter(around: CGPoint(x: 1490, y: 400), pillSize: pill, maxWidth: maxW, screenSize: screen)
        #expect(right.x + pill.width / 2 <= screen.width - OverlayLayout.edgeInset + 0.01)

        let left = OverlayLayout.pillCenter(around: CGPoint(x: 20, y: 400), pillSize: pill, maxWidth: maxW, screenSize: screen)
        #expect(left.x - pill.width / 2 >= OverlayLayout.edgeInset - 0.01)

        let bottom = OverlayLayout.pillCenter(around: CGPoint(x: 750, y: 950), pillSize: pill, maxWidth: maxW, screenSize: screen)
        #expect(bottom.y < 950)
        #expect(bottom.y + pill.height / 2 <= screen.height - OverlayLayout.edgeInset + 0.01)

        let pointer = CGPoint(x: 750, y: 960)
        let pointerCenter = CGPoint(
            x: pointer.x + Theme.Buddy.restOffset.width + Theme.Buddy.tipToCenter.width,
            y: pointer.y + Theme.Buddy.restOffset.height + Theme.Buddy.tipToCenter.height
        )
        let flipped = OverlayLayout.pillCenter(around: pointerCenter, pillSize: pill, maxWidth: maxW, screenSize: screen)
        #expect(flipped.y + pill.height / 2 < pointer.y)
    }

    @Test func flippedPillClearsThePointerNearBottomEdge() {
        let screen = CGSize(width: 1512, height: 982)
        let pointer = CGPoint(x: 900, y: 960)
        let center = CGPoint(
            x: pointer.x + Theme.Buddy.restOffset.width + Theme.Buddy.tipToCenter.width,
            y: pointer.y + Theme.Buddy.restOffset.height + Theme.Buddy.tipToCenter.height
        )
        let maxW = OverlayLayout.maxPillWidth(for: screen.width)
        let pill = CGSize(width: maxW, height: 48)
        let pos = OverlayLayout.pillCenter(around: center, pillSize: pill, maxWidth: maxW, screenSize: screen)
        #expect(pos.y + pill.height / 2 < pointer.y)
        #expect(pos.y + pill.height / 2 <= pointer.y - 12 + 0.01)
    }

    @Test func multiDisplayPillRectDoesNotClearActiveDisplay() {
        let m = BuddyModel()
        let r1 = CGRect(x: 100, y: 100, width: 300, height: 34)
        let r2 = CGRect(x: 1700, y: 200, width: 420, height: 46)
        m.setPillRect(r1, for: 1)
        #expect(m.pillRect == r1)
        m.setPillRect(r2, for: 2)
        m.setPillRect(nil, for: 1)
        #expect(m.pillRect == r2)
        m.setPillRect(nil, for: 2)
        #expect(m.pillRect == nil)
    }

    @Test func prunePillRectsDropsRemovedDisplays() {
        let m = BuddyModel()
        let r1 = CGRect(x: 100, y: 100, width: 300, height: 34)
        let r2 = CGRect(x: 1700, y: 200, width: 420, height: 46)
        m.setPillRect(r1, for: 1)
        m.setPillRect(r2, for: 2)
        #expect(m.pillRect != nil)
        m.prunePillRects(keeping: [2])
        #expect(m.pillRect == r2)
        m.prunePillRects(keeping: [])
        #expect(m.pillRect == nil)
    }
}
