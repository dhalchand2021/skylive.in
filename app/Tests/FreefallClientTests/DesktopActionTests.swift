import Testing
@testable import FreefallClient
@testable import FreefallCore

struct DesktopActionTests {
    @MainActor @Test func requiresOwnedScreenDrive() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.captureMode = .screen
        cfg.driveConsent = true
        #expect(!ClientSession(config: cfg).capabilities.contains("desktop.folder"))
        cfg.ownerToken = "test"
        let caps = ClientSession(config: cfg).capabilities
        #expect(caps.contains("desktop.folder") && caps.contains("click.recheck"))
        cfg.captureMode = .app
        #expect(!ClientSession(config: cfg).capabilities.contains("desktop.folder"))
        cfg.captureMode = .screen
        cfg.mode = .guide
        #expect(!ClientSession(config: cfg).capabilities.contains("click.recheck"))
    }

    @Test func freshChecksExpireAndRejectChanges() {
        var history = FrameHistory()
        history.record(seq: 1, ts: 1, changedRect: nil)
        #expect(history.acceptsRecheck(seq: 1, now: 1.1))
        #expect(!history.acceptsRecheck(seq: 1, now: 1.8))
        #expect(!history.acceptsRecheck(seq: 0, now: 1.1))
        history.record(seq: 2, ts: 1.2, changedRect: [])
        #expect(history.acceptsRecheck(seq: 1, now: 1.3))
        history.record(seq: 3, ts: 1.4, changedRect: nil)
        #expect(!history.acceptsRecheck(seq: 1, now: 1.5))
        history.record(seq: 4, ts: 1.5, changedRect: [10, 10, 20, 20])
        #expect(!history.acceptsRecheck(seq: 3, now: 1.6))
    }
}
