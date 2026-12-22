import AppKit
import SwiftUI
import Testing
@testable import FreefallApp

#if DEBUG
@MainActor
@Test func eachSettingsPaneHasAScrollingHeadingAndWindowTitle() async throws {
    _ = NSApplication.shared
    let state = onboardingState()
    let window = AppWindows.make("settings", state: state)
    func detailScroll(in view: NSView) -> NSScrollView? {
        if let scroll = view as? NSScrollView, scroll.bounds.width > window.frame.width / 2 {
            return scroll
        }
        for child in view.subviews {
            if let scroll = detailScroll(in: child) { return scroll }
        }
        return nil
    }

    for pane in SettingsView.Pane.allCases {
        var frame: CGRect?
        var settings = SettingsView(state: state, pane: pane)
        settings.headingFrame = { name, rect in
            if name == pane { frame = rect }
        }
        let host = NSHostingView(rootView: settings)
        window.contentView = host
        host.layoutSubtreeIfNeeded()
        await Task.yield()
        #expect(window.title == "Settings")
        #expect(window.accessibilityTitle() == "Settings")
        let heading = try #require(frame, "Missing heading for \(pane.rawValue)")
        #expect(heading.height > 0)
        #expect(host.bounds.intersects(heading))

        let scroll = try #require(detailScroll(in: host))
        let document = try #require(scroll.documentView)
        let clip = scroll.contentView
        let initial = clip.bounds.minY
        #expect(-initial <= host.safeAreaInsets.top + 1)
        let distance = min(100, document.bounds.height - clip.bounds.height)
        if pane == .general { #expect(distance == 100) }
        guard distance > 1 else { continue }
        clip.scroll(to: NSPoint(x: clip.bounds.minX, y: initial + distance))
        scroll.reflectScrolledClipView(clip)
        host.layoutSubtreeIfNeeded()
        await Task.yield()
        let moved = try #require(frame)
        #expect(clip.bounds.minY > initial + distance - 1)
        #expect(moved.minY < heading.minY - distance + 1, "Pinned heading for \(pane.rawValue)")
    }
}
#endif
