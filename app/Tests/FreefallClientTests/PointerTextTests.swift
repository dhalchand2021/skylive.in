import CoreGraphics
import Testing
@testable import FreefallClient

@MainActor @Test func pinnedTextTracksPointerWhileBuddyIsHiddenAndStationary() {
    let overlay = OverlayController()
    let session = ClientSession(config: SessionConfig(), overlay: overlay)
    let model = overlay.model
    model.pinTextToPointer = true
    model.visible = false
    model.followPointer = false
    let tip = model.pose.tip
    model.say("Latest reply")
    let now = BuddyModel.now
    let pointer = CGPoint(x: -400, y: 35)
    model.advance(pointer: pointer, now: now + 30)
    #expect(model.pose.pointer == pointer)
    #expect(model.pose.tip == tip)
    #expect(model.bubble?.text == "Latest reply")
    model.transcript("Next question")
    #expect(model.bubble?.text == "Next question")
    session.escapePressed()
    #expect(model.bubble == nil)
    model.say("Temporary reply")
    model.pinTextToPointer = false
    model.advance(pointer: .zero, now: now + 31)
    #expect(model.bubble == nil)
}

@MainActor @Test func pointerTextStaysInsideItsDisplay() throws {
    let size = CGSize(width: 1024, height: 768)
    let bounds = CGRect(origin: .zero, size: size)
    for point in [CGPoint.zero, CGPoint(x: 1023, y: 767)] {
        let frame = try #require(OverlayRootView.pointerBubbleFrame(at: point, in: size))
        #expect(bounds.contains(frame))
        #expect(!frame.contains(point))
    }
    #expect(OverlayRootView.pointerBubbleFrame(at: CGPoint(x: -1, y: 300), in: size) == nil)
}
