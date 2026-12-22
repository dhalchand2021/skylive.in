import Foundation
import Testing
import FreefallClient

@Suite struct AudioEnhancementTests {
    func samples(_ value: Int16, count: Int = 480) -> [Int16] {
        [Int16](repeating: value, count: count)
    }

    @Test func presetsMatchTheKnownValuesAndOffHasNoConfig() {
        #expect(AgcLimiter.config(for: .off) == nil)
        let standard = AgcLimiter.config(for: .standard)
        #expect(standard?.targetRMS == 0.07 && standard?.noiseFloor == 0.0008)
        #expect(standard?.minGain == 1 && standard?.maxGain == 6)
        #expect(standard?.attack == 0.45 && standard?.release == 0.08 && standard?.peakLimit == 0.92)
        let strong = AgcLimiter.config(for: .strong)
        #expect(strong?.targetRMS == 0.10 && strong?.maxGain == 10 && strong?.peakLimit == 0.95)
        #expect(strong?.attack == 0.55 && strong?.release == 0.10)
    }

    @Test func rmsIsInFullScaleAndEmptyIsZero() {
        #expect(AgcLimiter.rms([]) == 0)
        #expect(abs(AgcLimiter.rms(samples(Int16.max)) - 1) < 0.0001)
        #expect(abs(AgcLimiter.rms(samples(16384)) - 0.5) < 0.001)
        #expect(AgcLimiter.rms(samples(-16384)) == AgcLimiter.rms(samples(16384)))
    }

    @Test func aFrameBelowTheNoiseFloorIsNotBoosted() {
        var limiter = AgcLimiter()
        var quiet = samples(2)  // rms ~0.000061 < the 0.0008 noise floor
        let before = quiet
        limiter.process(&quiet, config: AgcLimiter.config(for: .standard)!)
        #expect(limiter.gain == 1)
        #expect(quiet == before)
    }

    @Test func quietSpeechMovesTowardTheTargetByAttack() {
        var limiter = AgcLimiter()
        let config = AgcLimiter.config(for: .standard)!
        var quiet = samples(240)  // rms ~0.00732: target/ rms > maxGain
        limiter.process(&quiet, config: config)
        // desired = 6 (clamped), attack 0.45 -> gain = 1 + (6 - 1) * 0.45
        #expect(abs(limiter.gain - 3.25) < 0.001)
        #expect(quiet.allSatisfy { abs(Int($0) - 780) <= 2 })
    }

    @Test func gainFallsByReleaseWhenTheFrameIsQuiet() {
        var limiter = AgcLimiter()
        let config = AgcLimiter.config(for: .standard)!
        var loud = samples(240)
        limiter.process(&loud, config: config)
        let boosted = limiter.gain
        #expect(boosted > 1)
        var quiet = samples(0)
        limiter.process(&quiet, config: config)
        // desired is 1; release 0.08 closes that share of the gap
        #expect(abs(limiter.gain - (boosted + (1 - boosted) * 0.08)) < 0.0001)
        #expect(limiter.gain < boosted && limiter.gain > 1)
    }

    @Test func theLimiterClampsThePeak() {
        var limiter = AgcLimiter()
        let config = AgcLimiter.Config(targetRMS: 0.5, noiseFloor: 0, minGain: 1, maxGain: 1,
                                       attack: 1, release: 1, peakLimit: 0.5)
        var loud = samples(30_000)
        limiter.process(&loud, config: config)
        let limit = Int16(0.5 * Float(Int16.max))
        #expect(limiter.gain == 1)
        #expect(loud.allSatisfy { $0 == limit })
    }

    @Test func resetReturnsToUnityAndEmptyInputChangesNothing() {
        var limiter = AgcLimiter()
        let config = AgcLimiter.config(for: .strong)!
        var s = samples(200)
        limiter.process(&s, config: config)
        #expect(limiter.gain > 1)
        var empty: [Int16] = []
        let held = limiter.gain
        limiter.process(&empty, config: config)
        #expect(limiter.gain == held && empty.isEmpty)
        limiter.reset()
        #expect(limiter.gain == 1)
    }

    @Test func theNonMutatingOverloadLeavesItsArgumentAlone() {
        var limiter = AgcLimiter()
        let config = AgcLimiter.config(for: .standard)!
        let input = samples(240)
        let output = limiter.process(input, config: config)
        #expect(input == samples(240))
        #expect(output != input)
    }
}
