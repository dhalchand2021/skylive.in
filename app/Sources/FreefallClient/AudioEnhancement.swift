import Foundation

// Microphone preprocessing for speech recognition.
//
// The preset values follow PauliBot's VoiceAudio.swift (Copyright 2026 CyboPal,
// Apache License 2.0, https://github.com/cybopal/PauliBot): a simple RMS
// automatic gain control with a peak limiter. It lifts quiet speech towards
// the recognizer's comfortable level, skips boosting a frame below the noise
// floor (so background hiss is not amplified), and never lets a frame go past
// the limiter. Independent implementation for Freefall.

/// How much the microphone samples are enhanced before they are sent.
public enum VoiceEnhancement: String, CaseIterable, Sendable {
    case off
    case standard
    case strong
}

/// RMS automatic gain control + peak limiter, stateful across frames.
///
/// Feed it about 20 ms of samples at a time (one buffer from the microphone);
/// the gain moves towards the wanted value with an attack when it rises and
/// a release when it falls, so the level does not jump on every frame.
public struct AgcLimiter: Sendable {
    public struct Config: Equatable, Sendable {
        /// The RMS the gain aims for, in 0...1 of full scale.
        public let targetRMS: Float
        /// Frames quieter than this keep gain 1: no amplification of background hiss.
        public let noiseFloor: Float
        public let minGain: Float
        public let maxGain: Float
        /// Fraction of the remaining gap to close per frame while rising / falling.
        public let attack: Float
        public let release: Float
        /// The output may not go past this share of full scale.
        public let peakLimit: Float

        public init(targetRMS: Float, noiseFloor: Float, minGain: Float, maxGain: Float,
                    attack: Float, release: Float, peakLimit: Float) {
            self.targetRMS = targetRMS
            self.noiseFloor = noiseFloor
            self.minGain = minGain
            self.maxGain = maxGain
            self.attack = attack
            self.release = release
            self.peakLimit = peakLimit
        }
    }

    /// The current gain; 1 at the start and after `reset()`.
    public private(set) var gain: Float = 1

    public init() {}

    public mutating func reset() { gain = 1 }

    /// The preset's configuration, or nil when enhancement is off.
    public static func config(for level: VoiceEnhancement) -> Config? {
        switch level {
        case .off: return nil
        case .standard:
            return Config(targetRMS: 0.07, noiseFloor: 0.0008, minGain: 1, maxGain: 6, attack: 0.45, release: 0.08,
                          peakLimit: 0.92)
        case .strong:
            return Config(targetRMS: 0.10, noiseFloor: 0.0008, minGain: 1, maxGain: 10, attack: 0.55, release: 0.10,
                          peakLimit: 0.95)
        }
    }

    /// RMS amplitude of `samples`, in 0...1 of full scale.
    public static func rms(_ samples: [Int16]) -> Float {
        guard !samples.isEmpty else { return 0 }
        var sum: Float = 0
        let scale = Float(Int16.max)
        for s in samples {
            let v = Float(s) / scale
            sum += v * v
        }
        return min(max((sum / Float(samples.count)).squareRoot(), 0), 1)
    }

    /// Scales `samples` in place by the frame's gain and clamps them to the
    /// limiter. Empty input leaves the gain unchanged.
    public mutating func process(_ samples: inout [Int16], config: Config) {
        guard !samples.isEmpty else { return }
        let r = Self.rms(samples)
        // Below the noise floor the gain goes back towards 1 (never boosts the hiss).
        let desired: Float = r < config.noiseFloor
            ? 1
            : min(max(config.targetRMS / r, config.minGain), config.maxGain)
        let k = desired > gain ? config.attack : config.release
        gain += (desired - gain) * min(max(k, 0), 1)
        let limit = max(config.peakLimit * Float(Int16.max), 1)
        for i in samples.indices {
            samples[i] = Int16(min(max(Float(samples[i]) * gain, -limit), limit))
        }
    }

    /// Non-mutating convenience for callers that keep their own copy.
    public mutating func process(_ samples: [Int16], config: Config) -> [Int16] {
        var out = samples
        process(&out, config: config)
        return out
    }
}
