import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@Suite struct PlanningTakeoverTests {
    @MainActor @Test func stopPendingPlanningBeforeTheFirstCommand() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let session = ClientSession(config: cfg)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        #expect(session.inFlight == nil && session.queue.isEmpty)
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 1)
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 1)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))
        session.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Thinking"]))
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 2)
    }

    @MainActor @Test func takeoverUsesTheExistingInputThresholdAndStopsLateCommands() {
        var config = SessionConfig()
        config.mode = .dryRun
        let s = ClientSession(config: config)
        let tap = UserInputTap(clock: s.clock)
        tap.agentBusy = { s.acceptsTakeover }
        tap.onDecision = { d, _ in s.userInput(d) }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        #expect(s.acceptsTakeover)
        #expect(tap.handle(ObservedInput(kind: .keyDown, userData: Freefall.eventTag, time: 0)) == .ignore)
        for i in 0..<8 {
            tap.handle(ObservedInput(kind: .mouseMove, time: 0.01 * Double(i), x: 12 * Double(i), y: 0))
        }
        #expect(!s.acceptsTakeover && s.connection.sentEvents == 1)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Working"]))
        s.handle(Envelope(type: EventType.commands, ts: 1,
                          data: ["cmds": [["cmd_id": "late", "line": "click 10 10", "mode": "dry-run"]]]))
        #expect(!s.acceptsTakeover && !s.busy && s.queue.isEmpty && s.connection.sentEvents == 1)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Paused"]))
        #expect(!s.acceptsTakeover)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 3, data: ["label": "Working"]))
        #expect(s.acceptsTakeover)
    }

    @MainActor @Test func typingDuringGuideBackgroundOrConfirmationDoesNotCancelTheTask() {
        for mode in InputMode.allCases {
            var config = SessionConfig()
            config.mode = mode
            let s = ClientSession(config: config)
            #expect(!s.acceptsTakeover)
            s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
            #expect(s.acceptsTakeover == (mode == .dryRun || mode == .drive))
            s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Waiting for you"]))
            #expect(!s.acceptsTakeover)
            s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Listening"]))
            #expect(!s.acceptsTakeover)
        }
    }

    @MainActor @Test func pendingConfirmationSuppressesTakeover() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let overlay = OverlayController()
        let s = ClientSession(config: cfg, overlay: overlay)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Working"]))
        #expect(s.acceptsTakeover)
        overlay.model.requestConfirm(id: "c1", summary: "Press Return", countdown: 10)
        #expect(!s.acceptsTakeover)
        overlay.model.answerConfirm(false)
        #expect(overlay.model.confirm == nil)
    }

    @MainActor @Test func pointerMotionRightAfterApprovingConfirmationDoesNotPause() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let overlay = OverlayController()
        let s = ClientSession(config: cfg, overlay: overlay)
        let tap = UserInputTap(clock: s.clock)
        tap.agentBusy = { s.acceptsTakeover }
        tap.onDecision = { d, _ in s.userInput(d) }
        s.tap = tap

        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Waiting for you"]))
        s.confirm(ConfirmRequest(confirmID: "c1", cmdID: "cmd1", summary: "Press Return", countdown: 10))
        let approveAt = s.clock.now()
        overlay.model.confirm = nil
        s.confirmAnswered(id: "c1", approved: true)
        #expect(s.connection.sentEvents == 1)

        // Brain immediately replies with Working (dispatch.py) while the user's
        // hand is still leaving the Now button.
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Working"]))
        #expect(s.acceptsTakeover)
        for i in 0..<6 {
            let d = tap.handle(ObservedInput(kind: .mouseMove, time: approveAt + 0.05 + 0.08 * Double(i),
                                             x: 400 + Double(i) * 15, y: 300))
            #expect(d == .ignore)
        }
        #expect(s.connection.sentEvents == 1 && s.acceptsTakeover)

        // After the grace window ends, normal pointer motion takes over again.
        let afterGrace = approveAt + ClientSession.confirmPointerGrace + 0.1
        for i in 0..<4 {
            tap.handle(ObservedInput(kind: .mouseMove, time: afterGrace + 0.02 * Double(i),
                                     x: 500 + Double(i) * 10, y: 300))
        }
        #expect(s.connection.sentEvents == 2 && !s.acceptsTakeover)
    }
}
