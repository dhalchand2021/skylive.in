import SwiftUI
import Testing
@testable import FreefallClient
@testable import FreefallCore

@MainActor @Suite struct TaskPointerTests {
    @Test func taskOnlyKeepsFeedbackAndConfirmations() {
        let model = BuddyModel()
        #expect(model.showsPointerForState)
        model.taskOnly = true
        for state in BuddyState.allCases {
            model.set(state: state)
            #expect(model.showsPointerForState == [.thinking, .working, .waiting].contains(state))
        }
        model.set(state: .listening)
        #expect(model.showsStatusForState && !model.showsPointerForState)
        model.showError("Failed")
        #expect(model.showsStatusForState && !model.showsPointerForState)
        model.requestConfirm(id: "1", summary: "Test", countdown: 3)
        #expect(model.showsStatusForState && model.showsPointerForState)
        model.answerConfirm(false)
        #expect(!model.showsStatusForState && !model.showsPointerForState)
    }

    /// Render offscreen against black so an empty overlay has a known background.
    /// No windows, capture, input events or network connections.
    @Test func thePointerAndRippleVanishWhenTheTaskEnds() throws {
        let overlay = OverlayController()
        let model = overlay.model
        model.taskOnly = true
        var config = SessionConfig()
        config.captureEnabled = false
        config.inputTap = false
        let session = ClientSession(config: config, overlay: overlay)
        func receive(_ label: String) {
            session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string(label)]))
        }
        func hasContent() throws -> Bool {
            let tip = model.pose.tip
            let view = OverlayRootView(model: model, origin: CGPoint(x: tip.x - 140, y: tip.y - 80),
                                       size: CGSize(width: 320, height: 180))
            let image = try #require(ImageRenderer(content: view.background(Color.black)).cgImage)
            let ctx = try #require(CGContext(data: nil, width: 320, height: 180, bitsPerComponent: 8,
                                             bytesPerRow: 320, space: CGColorSpaceCreateDeviceGray(),
                                             bitmapInfo: CGImageAlphaInfo.none.rawValue))
            ctx.draw(image, in: CGRect(x: 0, y: 0, width: 320, height: 180))
            let data = try #require(ctx.data).assumingMemoryBound(to: UInt8.self)
            return withExtendedLifetime(ctx) {
                UnsafeBufferPointer(start: data, count: 320 * 180).contains { $0 != 0 }
            }
        }
        receive("Listening")
        #expect(try !hasContent())
        receive("Thinking")
        #expect(try hasContent())
        receive("Working")
        #expect(try hasContent())
        model.clickRipple(at: model.pose.tip)
        model.set(state: .done)
        #expect(try !hasContent())
        receive("Paused")
        #expect(try !hasContent())
        receive("Listening")
        #expect(try !hasContent())
        model.taskOnly = false
        #expect(try hasContent())
    }
}
