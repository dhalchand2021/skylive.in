import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@MainActor
@Suite struct ParallelScreenClientTests {
    func session() -> ClientSession {
        var cfg = SessionConfig()
        cfg.mode = .background
        cfg.parallelScreen = true
        return ClientSession(config: cfg)
    }

    @Test func nothingOfTheUsersScreenIsCapturedOrReported() {
        let s = session()
        s.opened()
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: ["session": .string("s")]))
        #expect(s.brainVerified)
        #expect(s.capturer == nil && s.stateTimer == nil)
        #expect(s.connection.sentEvents == 1)  // session.create
    }

    @Test func aCommandNeverRunsOnTheUsersScreen() throws {
        let s = session()
        let cmd = try JSONDecoder().decode(
            WireCommand.self, from: Data(#"{"cmd_id": "1", "line": "click 10 10", "mode": "background"}"#.utf8))
        #expect(s.backend(for: cmd) == nil)
    }

    @Test func onlyAPageOnThisMacIsWatched() {
        let s = session()
        var seen: [URL] = []
        s.events.parallelScreen = { seen.append($0) }
        for url in ["http://127.0.0.1:5/d/a", "https://example.com/", "file:///etc/hosts", "http://127.0.0.1.example.com/"] {
            s.handle(Envelope(type: EventType.parallelScreen, ts: 0, data: ["url": .string(url)]))
        }
        #expect(seen.map(\.absoluteString) == ["http://127.0.0.1:5/d/a"])
    }

    @Test func freefallPutsNoWindowOverAgentScreensDisplays() {
        #expect(!Displays.isUsers(9, vendor: { _ in 21331 }))
        #expect(Displays.isUsers(1, vendor: { _ in 1552 }))
    }

    @Test func theUsersOwnInputNeverInterruptsIt() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        #expect(cfg.interruptsOnInput)
        cfg.parallelScreen = true
        #expect(!cfg.interruptsOnInput)
    }
}
