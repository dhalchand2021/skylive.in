import CoreMedia
import CoreVideo
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Adaptive capture rate after an input: the stream asks for changed frames
/// at burstFPS for burstSeconds and returns to maxFPS on the next callback,
/// so a screen reaction reaches the brain in tens of milliseconds.
@Suite struct CaptureBurstTests {
    final class Box: @unchecked Sendable {
        var rates: [Double] = []
        var frames: [CapturedFrame] = []
    }

    func approx(_ a: Double, _ b: Double) -> Bool { abs(a - b) < 1e-6 }

    func capturer(_ configure: (inout CaptureOptions) -> Void = { _ in }) -> (ScreenCapturer, Box) {
        let box = Box()
        var options = CaptureOptions()
        configure(&options)
        let c = ScreenCapturer(options: options, clock: SessionClock()) { box.frames.append($0) }
        c.display = SecureFieldMaskTests.area
        c.fullDisplay = SecureFieldMaskTests.area
        c.secureFields = { _ in .mask([]) }
        c.applyConfiguration = { cfg, done in
            box.rates.append(CMTimeGetSeconds(cfg.minimumFrameInterval))
            done(nil)
        }
        return (c, box)
    }

    func drain(_ c: ScreenCapturer) {
        for _ in 0..<3 { c.queue.sync {} }
    }

    @Test func burstRaisesTheCaptureRateThenReturnsToIdle() throws {
        let (c, box) = capturer()
        #expect(approx(CMTimeGetSeconds(c.configuration(for: SecureFieldMaskTests.area).minimumFrameInterval), 0.25))
        c.burst()
        drain(c)
        #expect(box.rates.count == 1 && approx(box.rates[0], 0.05))  // 20 fps
        #expect(c.burstApplied && c.streamFPS == 20)
        // The window passes: the next check restores 4 fps without a timer.
        c.queue.sync {
            c.burstUntil = c.clock.now() - 0.01
            c.endBurstIfDue()
        }
        drain(c)
        #expect(box.rates.count == 2 && approx(box.rates[1], 0.25))
        #expect(!c.burstApplied && c.streamFPS == 4)
    }

    @Test func repeatedInputsExtendTheWindowWithoutAnotherStreamUpdate() {
        let (c, box) = capturer()
        c.burst()
        drain(c)
        let first = c.burstUntil
        c.burst()
        drain(c)
        #expect(box.rates.count == 1)  // already at the burst rate
        #expect(c.burstUntil >= first && c.burstApplied)
    }

    @Test func aSilentBurstEndsOnTheNextFrameCallback() throws {
        let (c, box) = capturer()
        c.burst()
        drain(c)
        c.queue.sync { c.burstUntil = c.clock.now() - 0.01 }
        c.lastRegionCheck = -10
        c.lastSent = -10
        c.process(try SecureFieldMaskTests.white(), status: nil, displayTime: nil, captured: nil)
        drain(c)
        #expect(box.rates.count == 2 && approx(box.rates[1], 0.25))
        #expect(!c.burstApplied)
    }

    @Test func theBurstRateIsConfigurableDownToFifteenFramesPerSecond() {
        let (c, box) = capturer { $0.burstFPS = 15 }
        c.burst()
        drain(c)
        #expect(box.rates.count == 1 && approx(box.rates[0], 1.0 / 15.0))
    }

    @Test func aDisconnectedBurstStaysAtIdleRate() {
        let (c, box) = capturer { $0.burstFPS = 4 }
        c.burst()
        drain(c)
        #expect(box.rates.isEmpty && !c.burstApplied)
    }
}

/// A spy capturer: ClientSession.burst calls are counted without a stream.
final class BurstSpy: ScreenCapturer {
    var bursts = 0
    override public func burst() { bursts += 1 }
}

extension CaptureBurstTests {
    @MainActor @Test func anActingCommandKicksTheCaptureBurstAndDryRunDoesNot() async {
        var config = SessionConfig()
        config.targetApp = "com.freefall.absent.burst.test"  // never found: the command fails before any input
        let s = ClientSession(config: config)
        let spy = BurstSpy(options: CaptureOptions(), clock: s.clock) { _ in }
        s.capturer = spy
        let m = Mapping(shotW: 100, shotH: 100, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 100, heightPt: 100, scale: 1))
        s.frames[1] = m
        s.latest = m
        let act = await withCheckedContinuation { (cont: CheckedContinuation<ExecOutcome, Never>) in
            s.events.commandDone = { _, out in cont.resume(returning: out) }
            s.queue = [WireCommand(cmdID: "act1", line: "click 60 50", frameSeq: 1, mode: "background")]
            s.pump()
        }
        #expect(!act.ok && act.error == "no_target_app")
        #expect(spy.bursts == 1)
        let dry = await withCheckedContinuation { (cont: CheckedContinuation<ExecOutcome, Never>) in
            s.events.commandDone = { _, out in cont.resume(returning: out) }
            s.queue = [WireCommand(cmdID: "act2", line: "click 60 50", frameSeq: 1, mode: "dry-run")]
            s.pump()
        }
        #expect(dry.ok && spy.bursts == 1)
    }
}
