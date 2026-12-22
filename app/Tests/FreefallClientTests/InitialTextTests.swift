import Testing
@testable import FreefallClient
import FreefallCore

@MainActor @Suite struct InitialTextTests {
    let state = ClientState(held: [], frontmostApp: "Fixture", pointerX: 0, pointerY: 0, axFocus: ("AXButton", "Find"))

    @Test func previewWaitsForTheScreenAndFocusThenSubmitsOnce() {
        var config = SessionConfig()
        config.mode = .dryRun
        let s = ClientSession(config: config)
        var sent = 0
        s.afterInitialContext(live: false) { sent += 1 }
        s.submitInitialRequest(after: state)
        #expect(sent == 0)
        s.history.record(seq: 1, ts: s.clock.now(), changedRect: nil)
        var pending = state
        pending.ax_focus = nil
        s.submitInitialRequest(after: pending)
        #expect(sent == 0)
        s.submitInitialRequest(after: state)
        #expect(sent == 1)
        s.submitInitialRequest(after: state)
        s.submitInitialRequest()
        #expect(sent == 1)
    }

    @Test func guideAlsoNeedsTheTargetsControls() {
        var config = SessionConfig()
        config.mode = .guide
        config.targetApp = "Fixture"
        let s = ClientSession(config: config)
        s.history.record(seq: 1, ts: s.clock.now(), changedRect: nil)
        var sent = 0
        s.afterInitialContext(live: false) { sent += 1 }
        s.submitInitialRequest(after: state)
        #expect(sent == 0)
        s.reportedTableFrame = 1
        s.history.record(seq: 2, ts: s.clock.now(), changedRect: nil)
        s.submitInitialRequest(after: state)
        #expect(sent == 0)
        s.reportedTableFrame = 2
        s.submitInitialRequest(after: state)
        #expect(sent == 1)
    }

    @Test func takeoverDropsTheRequestBeforeEitherTriggerCanSubmitIt() {
        var config = SessionConfig()
        config.mode = .dryRun
        let s = ClientSession(config: config)
        var sent = 0
        s.afterInitialContext(live: false) { sent += 1 }
        s.halt(nack: .userInput)
        s.history.record(seq: 1, ts: s.clock.now(), changedRect: nil)
        s.submitInitialRequest(after: state)
        s.submitInitialRequest()
        #expect(sent == 0)
    }

    @Test func liveAndNoCaptureStillUseTheFallback() {
        for (live, capture) in [(true, true), (false, false)] {
            var config = SessionConfig()
            config.mode = .dryRun
            config.captureEnabled = capture
            let s = ClientSession(config: config)
            s.history.record(seq: 1, ts: s.clock.now(), changedRect: nil)
            var sent = 0
            s.afterInitialContext(live: live) { sent += 1 }
            s.submitInitialRequest(after: state)
            #expect(sent == 0)
            s.submitInitialRequest()
            #expect(sent == 1)
        }
    }
}
