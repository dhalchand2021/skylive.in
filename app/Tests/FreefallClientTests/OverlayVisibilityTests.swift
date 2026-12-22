import AppKit
import SwiftUI
import Testing

@testable import FreefallClient

@Suite(.serialized) struct OverlayVisibilityTests {
    @MainActor @Test func confirmationIsLaidOutWithBuddyHiddenOrShown() {
        _ = NSApplication.shared
        for visible in [false, true] {
            let model = BuddyModel()
            model.visible = visible
            model.requestConfirm(id: "test", summary: "Press Send", countdown: 30)
            let tip = model.pose.tip
            let size = CGSize(width: 800, height: 600)
            let origin = CGPoint(x: tip.x - 400, y: tip.y - 300)
            let host = NSHostingView(rootView: OverlayRootView(model: model, origin: origin, size: size))
            let window = NSWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: .borderless, backing: .buffered, defer: false)
            window.contentView = host
            window.orderFront(nil)
            host.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.25))
            #expect(model.pillRect != nil, "buddy visible: \(visible)")
            window.orderOut(nil)
        }
    }
}
