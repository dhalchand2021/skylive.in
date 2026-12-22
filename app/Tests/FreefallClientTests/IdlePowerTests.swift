import Foundation
import CoreGraphics
import Testing
@testable import FreefallClient
@testable import FreefallCore

@MainActor @Suite struct IdlePowerTests {
    func demand(_ s: ClientSession, _ active: Bool) {
        s.handle(Envelope(type: EventType.captureDemand, ts: 0, data: ["active": .bool(active), "capture_id": .number(1)]))
    }

    @Test func backgroundSkipsMouseTrafficButRetainsEscape() {
        let keys = UserInputTap.eventMask(escapeOnly: true)
        #expect(keys == CGEventMask(1) << CGEventType.keyDown.rawValue)
        #expect(UserInputTap.eventMask(escapeOnly: false) == UserInputTap.mask)
        let tap = UserInputTap(clock: SessionClock())
        let first = ObservedInput(kind: .keyDown, keyCode: 53, time: 1)
        let second = ObservedInput(kind: .keyDown, keyCode: 53, time: 1.25)
        #expect(tap.handle(first) == .ignore)
        #expect(tap.handle(second) == .killAll)
    }

    func standby() -> ClientSession {
        var cfg = SessionConfig()
        cfg.captureOnDemand = true
        cfg.inputTap = false
        cfg.mode = .dryRun
        let s = ClientSession(config: cfg)
        s.startStream = { _ in }
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0,
                          data: ["session": .string("test"), "capture_on_demand": .bool(true)]))
        return s
    }

    @Test func noCaptureUntilNeededAndNoStaleMappings() throws {
        let s = standby()
        defer { s.close() }
        #expect(s.capabilities.contains("capture.on-demand"))
        #expect(s.capturer == nil && s.stateTimer == nil)
        demand(s, true)
        let first = try #require(s.capturer)
        demand(s, true)
        #expect(s.capturer === first)
        s.latest = Mapping(shotW: 20, shotH: 20, display: first.display)
        s.frames[1] = s.latest
        demand(s, false)
        #expect(first.stopped && s.capturer == nil && !s.capturing)
        #expect(s.latest == nil && s.frames.isEmpty && s.stateTimer == nil)
        demand(s, true)
        #expect(s.capturer != nil && s.capturer !== first)
        s.userStop()
        #expect(s.capturer == nil)
    }

    @Test func voiceHandsOffCaptureAndSilenceReleasesIt() async throws {
        let s = standby()
        defer { s.close() }
        s.beginTalkCapture()
        let c = try #require(s.capturer)
        s.endAudio()
        demand(s, true)
        #expect(s.capturer === c && !c.stopped)
        demand(s, false)
        #expect(c.stopped)
        s.beginTalkCapture()
        s.endAudio()
        try await Task.sleep(nanoseconds: 1_800_000_000)
        #expect(s.capturer == nil)
    }

    @Test func liveKeepsCaptureUntilLiveEnds() {
        let s = standby()
        defer { s.close() }
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true]))
        demand(s, true)
        demand(s, false)
        #expect(s.capturing)
        s.handle(Envelope(type: EventType.liveState, ts: 1, data: ["on": false]))
        #expect(!s.capturing && s.capturer == nil)
    }

    @Test func anOlderBrainKeepsStreaming() {
        var cfg = SessionConfig()
        cfg.captureOnDemand = true
        let s = ClientSession(config: cfg)
        defer { s.close() }
        s.startStream = { _ in }
        s.beginTalkCapture()
        demand(s, true)
        #expect(s.capturer == nil && s.stateTimer == nil)
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0, data: ["session": "old"]))
        demand(s, false)
        #expect(s.capturer != nil && s.stateTimer != nil)
    }

    @Test func demandCannotOverrideConsent() {
        var cfg = SessionConfig()
        cfg.captureOnDemand = true
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        defer { s.close() }
        s.startStream = { _ in }
        #expect(!s.capabilities.contains("capture.on-demand"))
        s.handle(Envelope(type: EventType.sessionCreated, ts: 0,
                          data: ["session": "test", "capture_on_demand": true]))
        s.beginTalkCapture()
        demand(s, true)
        #expect(s.capturer == nil)
    }

    @Test func idleAnimationSleepsAndWakesForFeedback() {
        let overlay = OverlayController()
        let model = overlay.model
        model.visible = false
        model.followPointer = false
        overlay.watchAnimations()
        defer { overlay.hide() }
        model.setLabel("Listening")
        overlay.step()
        #expect(overlay.timer == nil)
        model.visible = true
        #expect(overlay.timer != nil)
        overlay.step()
        #expect(overlay.timer != nil)
        model.visible = false
        overlay.step()
        #expect(overlay.timer == nil)
        model.requestConfirm(id: "c", summary: "Test", countdown: 3)
        #expect(overlay.timer != nil)
        model.answerConfirm(false)
        overlay.step()
        #expect(overlay.timer == nil)
        model.fly(to: .zero)
        #expect(overlay.timer != nil)
    }
}
