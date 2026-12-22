import AppKit
import SwiftUI
import Testing
@testable import FreefallApp

/// Regression for macOS 26 (Tahoe) Settings layout:
/// `.safeAreaInset(edge: .top)` floated the pane heading over the grouped
/// Form's scroll view, so the first section header (e.g. "Brain") overlapped
/// the pane heading ("Models") and scrolled rows bled behind it. Placing the
/// heading above the grouped Form in a VStack reserves dedicated space outside
/// the Form's NSScrollView on every pane.
@MainActor
@Test func settingsPaneHeaderSitsStrictlyAboveFormScrollView() async throws {
    _ = NSApplication.shared
    let suite = "ai.freefall.settings-layout-tests"
    let store = try #require(UserDefaults(suiteName: suite))
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.keyIsSaved = { _ in true }
    state.chatgptSignIn = .missing

    func scrollViews(in view: NSView) -> [NSScrollView] {
        var out: [NSScrollView] = []
        if let sv = view as? NSScrollView { out.append(sv) }
        for child in view.subviews { out.append(contentsOf: scrollViews(in: child)) }
        return out
    }

    for pane in SettingsView.Pane.allCases {
        let host = NSHostingController(
            rootView: SettingsView(state: state, initialPane: pane).detailPane.frame(width: 530, height: 520)
        )
        let window = NSWindow(contentViewController: host)
        window.setContentSize(NSSize(width: 530, height: 520))
        defer { window.orderOut(nil) }

        var measured: (frame: CGRect, bounds: CGRect, flipped: Bool)?
        for _ in 0..<100 {
            host.view.layoutSubtreeIfNeeded()
            if let content = window.contentView {
                for sv in scrollViews(in: content) {
                    let r = sv.convert(sv.bounds, to: content)
                    if r.width > 300 && r.height > 100 {
                        measured = (r, content.bounds, content.isFlipped)
                    }
                }
                if measured != nil { break }
            }
            try await Task.sleep(for: .milliseconds(10))
        }

        let m = try #require(measured, "detail Form NSScrollView not found for \(pane.rawValue)")
        let topReserve = m.flipped ? m.frame.minY : (m.bounds.maxY - m.frame.maxY)
        #expect(topReserve >= 30,
                "\(pane.rawValue): expected >= 30 pt reserved above Form scroll view for pane heading, got \(topReserve) pt (scroll=\(m.frame), bounds=\(m.bounds))")
        #expect(m.frame.height <= m.bounds.height - 30,
                "\(pane.rawValue): Form scroll view must not span under the heading")
    }
}
