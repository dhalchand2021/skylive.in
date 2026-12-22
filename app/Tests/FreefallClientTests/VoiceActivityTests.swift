import Foundation
import Testing
@testable import FreefallClient

private final class FakeDetector: VoiceFrameDetector {
    var decision: Bool?
    private(set) var calls = 0
    init(_ decision: Bool?) { self.decision = decision }
    func isVoiced(_ samples: [Int16]) -> Bool? {
        calls += 1
        return decision
    }
}

@Suite struct VoiceActivityTests {
    @Test func confirmationNeedsSixVoicedFramesOfTheLastTen() {
        var guardState = SpeechConfirmation()
        for _ in 0..<5 { let c = guardState.observe(true); #expect(!c) }
        #expect(!guardState.confirmed)
        let now = guardState.observe(true)  // 6 voiced in the window: latched
        #expect(now && guardState.confirmed)
        let after = guardState.observe(false)  // stays confirmed once latched
        #expect(after)
        guardState.reset()
        #expect(!guardState.confirmed)
    }

    @Test func oneVoiceFrameAmongSilenceDoesNotConfirm() {
        var c = SpeechConfirmation()
        for i in 0..<30 { let v = c.observe(i % 5 == 0); #expect(!v) }  // 1 in 5: never 6 of 10
        #expect(!c.confirmed)
    }

    @Test func aQuietGapThenSpeechConfirmsWhenTheWindowReachesSix() {
        var c = SpeechConfirmation()
        for _ in 0..<5 { c.observe(true) }
        for _ in 0..<4 { let v = c.observe(false); #expect(!v) }  // 5 of 9
        let now = c.observe(true)  // 6 of 10
        #expect(now)
        #expect(c.confirmed)
    }

    @Test func theResamplerTurnsFortyMillisecondsInto640Samples() {
        var r = VoiceResampler()
        let input = [Int16](repeating: 1_000, count: 960)
        let out = r.process(input)
        #expect(out.count == 640)
        #expect(out.allSatisfy { $0 == 1_000 })
        #expect(r.process([]).isEmpty)
    }

    @Test func resamplingIsContinuousAcrossChunks() {
        var whole = VoiceResampler()
        let input = (0..<1_000).map { Int16(($0 * 31) % 20_000 - 10_000) }
        let one = whole.process(input)
        var split = VoiceResampler()
        let a = split.process(Array(input[..<333]))
        let b = split.process(Array(input[333..<700]))
        let c = split.process(Array(input[700...]))
        #expect(a + b + c == one)
    }

    @Test func theMonitorConfirmsOnVoicedFramesAndLatches() {
        let detector = FakeDetector(true)
        let monitor = VoiceActivityMonitor(detector: detector)!
        #expect(monitor.observe([Int16](repeating: 100, count: 960)) == false)  // 640 at 16 kHz = 2 frames
        #expect(monitor.observe([Int16](repeating: 100, count: 960)) == false)  // 4 frames
        #expect(monitor.observe([Int16](repeating: 100, count: 960)) == true)  // 6 frames: confirmed
        #expect(monitor.confirmed)
        #expect(monitor.observe([]) == true)  // latched
        #expect(detector.calls == 6)
    }

    @Test func silenceOrAFailedDetectorNeverConfirms() {
        for decision: Bool? in [false, nil] {
            let monitor = VoiceActivityMonitor(detector: FakeDetector(decision))!
            for _ in 0..<40 { #expect(monitor.observe([Int16](repeating: 0, count: 480)) == false) }
            #expect(!monitor.confirmed)
        }
    }

    @Test func resetStartsANewRecording() {
        let monitor = VoiceActivityMonitor(detector: FakeDetector(true))!
        for _ in 0..<3 { monitor.observe([Int16](repeating: 100, count: 960)) }
        #expect(monitor.confirmed)
        monitor.reset()
        #expect(!monitor.confirmed)
        #expect(monitor.observe([Int16](repeating: 100, count: 480)) == false)
    }

    @Test func theRealWebRtcDetectorLoadsAndRejectsWrongFrameLengths() {
        let detector = WebRtcVoiceDetector()
        #expect(detector != nil)
        guard let detector else { return }
        #expect(detector.isVoiced([]) == nil)
        #expect(detector.isVoiced([Int16](repeating: 0, count: 100)) == nil)
        #expect(detector.isVoiced([Int16](repeating: 0, count: 320)) == false)
        #expect(detector.isVoiced([Int16](repeating: 0, count: 320)) != nil)
    }
}
