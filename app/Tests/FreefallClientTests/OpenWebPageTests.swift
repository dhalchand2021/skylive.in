import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Which browser shows a web page. Offline: `performOpen` is replaced, and
/// which apps show web pages is a fixed list.
@Suite struct OpenWebPageTests {
    final class Opens { var calls: [OpenTarget] = [] }

    static let chrome = URL(fileURLWithPath: "/Applications/Google Chrome.app")
    static let safari = URL(fileURLWithPath: "/Applications/Safari.app")
    static let notes = URL(fileURLWithPath: "/System/Applications/Notes.app")

    func executor(_ mode: InputMode = .drive, target: String? = nil, opens: Opens) -> Executor {
        let e = Executor(mode: mode, targetApp: target)
        e.resolveOpen = { name in
            switch name.lowercased() {
            case "google chrome": return .app(path: Self.chrome.path)
            case "safari": return .app(path: Self.safari.path)
            case "notes": return .app(path: Self.notes.path)
            // "Chrome" with Google Chrome.app in two folders: no app.
            case "chrome": return nil
            default: return OpenTarget.webAddress(name).map { .link(url: $0, browser: nil) }
            }
        }
        e.showsWebPages = { [Self.chrome, Self.safari].contains($0) }
        e.performOpen = { t, _ in
            opens.calls.append(t)
            return nil
        }
        return e
    }

    func page(_ s: String) -> URL { URL(string: s)! }

    @Test func aPageGoesToTheDefaultBrowserUntilABrowserIsOpened() {
        let opens = Opens()
        let e = executor(opens: opens)
        #expect(e.execute(.open(target: "gmail.com"), mapping: nil).observed["open"] == "url")
        #expect(opens.calls.last == .link(url: page("https://gmail.com"), browser: nil))
    }

    @Test func switchingBrowsersMovesThePagesToTheLastOne() {
        let opens = Opens()
        let e = executor(opens: opens)
        #expect(e.execute(.open(target: "Google Chrome"), mapping: nil).ok)
        #expect(e.execute(.open(target: "gmail.com"), mapping: nil).ok)
        #expect(opens.calls.last == .link(url: page("https://gmail.com"), browser: Self.chrome))
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.execute(.open(target: "https://example.org/a"), mapping: nil).ok)
        #expect(opens.calls.last == .link(url: page("https://example.org/a"), browser: Self.safari))
        // An app that shows no web pages leaves the choice alone.
        #expect(e.execute(.open(target: "Notes"), mapping: nil).ok)
        #expect(e.execute(.open(target: "gmail.com"), mapping: nil).ok)
        #expect(opens.calls.last == .link(url: page("https://gmail.com"), browser: Self.safari))
    }

    @Test func anAmbiguousAppNameChangesNoBrowser() {
        let opens = Opens()
        let e = executor(opens: opens)
        #expect(e.execute(.open(target: "Chrome"), mapping: nil).error == "open_not_found")
        #expect(e.recentBrowser == nil)
        #expect(e.execute(.open(target: "gmail.com"), mapping: nil).ok)
        #expect(opens.calls.last == .link(url: page("https://gmail.com"), browser: nil))
        #expect(e.execute(.open(target: "Safari"), mapping: nil).ok)
        #expect(e.execute(.open(target: "Chrome"), mapping: nil).error == "open_not_found")
        #expect(e.execute(.open(target: "gmail.com"), mapping: nil).ok)
        #expect(opens.calls.last == .link(url: page("https://gmail.com"), browser: Self.safari))
    }

    @Test func mailNeverGoesToTheRecentBrowser() {
        let opens = Opens()
        let e = executor(opens: opens)
        #expect(e.execute(.open(target: "Google Chrome"), mapping: nil).ok)
        #expect(e.execute(.open(target: "mailto:a@example.com"), mapping: nil).observed["open"] == "draft")
        #expect(opens.calls.last == .link(url: page("mailto:a@example.com"), browser: nil))
    }

    @Test func aBoundSessionKeepsItsOwnBrowser() {
        let opens = Opens()
        let bound = URL(fileURLWithPath: "/Applications/Test Browser.app")
        let e = executor(target: "Test Browser", opens: opens)
        e.targetBrowser = { bound }
        e.resolveOpen = { name in
            name == "Safari" ? .app(path: Self.safari.path) : OpenTarget.webAddress(name).map { .link(url: $0, browser: nil) }
        }
        #expect(e.execute(.open(target: "Safari"), mapping: nil).error == "off_target_app")
        #expect(e.execute(.open(target: "gmail.com"), mapping: nil).ok)
        #expect(opens.calls.last == .link(url: page("https://gmail.com"), browser: bound))
        #expect(e.execute(.open(target: "mailto:a@example.com"), mapping: nil).error == "off_target_app")
    }

    @Test func aDryRunPicksNothing() {
        let opens = Opens()
        let e = executor(.dryRun, opens: opens)
        #expect(e.execute(.open(target: "Google Chrome"), mapping: nil).ok)
        #expect(e.recentBrowser == nil && opens.calls.isEmpty)
    }
}
