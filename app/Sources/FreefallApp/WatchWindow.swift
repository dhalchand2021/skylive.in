import AppKit
import WebKit

/// Shows Agent Screen's view-only page of the parallel screen, full screen:
/// macOS gives it its own Space, so the user swipes to it and back.
final class WatchWindow: NSWindow, WKNavigationDelegate {
    private static var current: WatchWindow?
    private let web: WKWebView

    static func show(_ url: URL) {
        let w = current ?? WatchWindow()
        current = w
        if w.web.url != url { w.web.load(URLRequest(url: url)) }
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
        if !w.styleMask.contains(.fullScreen) { w.toggleFullScreen(nil) }
    }

    init() {
        let c = WKWebViewConfiguration()
        c.websiteDataStore = .nonPersistent()
        web = WKWebView(frame: .zero, configuration: c)
        super.init(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
                   styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        title = "Freefall's parallel screen"
        collectionBehavior = .fullScreenPrimary
        isReleasedWhenClosed = false
        contentView = web
        web.navigationDelegate = self
        center()
    }

    override func close() {
        super.close()
        Self.current = nil
    }

    /// Only Agent Screen's page on this Mac.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        action.request.url?.scheme == "http" && action.request.url?.host == "127.0.0.1" ? .allow : .cancel
    }
}
