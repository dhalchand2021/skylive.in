import CFVAD
import Foundation

// WebRTC Voice Activity Detection (libfvad, BSD-3-Clause) for the microphone.
//
// The VAD runs on 16 kHz mono 20 ms frames (320 samples). The client's audio
// is 24 kHz, so every chunk is resampled with linear interpolation into its
// own stream and cut into frames. A frame decision is not acted on alone: the
// confirmation asks for 6 voiced frames of the last 10 (PauliBot's majority
// guard, Copyright 2026 CyboPal, Apache License 2.0), which tolerates soft
// syllables while filtering a click or a single noisy frame.

/// A frame-level voice decision. Tests supply a fake.
public protocol VoiceFrameDetector: AnyObject {
    /// Whether one 16 kHz mono frame (320 samples) contains speech; nil on a
    /// detector error or a frame of the wrong length.
    func isVoiced(_ samples: [Int16]) -> Bool?
}

/// WebRTC VAD in Aggressive mode (2) at 16 kHz: the balance of stationary
/// noise suppression and short-utterance recall.
public final class WebRtcVoiceDetector: VoiceFrameDetector, @unchecked Sendable {
    private let instance: OpaquePointer

    public init?(mode: Int32 = 2) {
        guard let created = fvad_new() else { return nil }
        guard fvad_set_mode(created, mode) == 0, fvad_set_sample_rate(created, 16_000) == 0 else {
            fvad_free(created)
            return nil
        }
        instance = created
    }

    deinit { fvad_free(instance) }

    public func isVoiced(_ samples: [Int16]) -> Bool? {
        guard samples.count == 320 || samples.count == 160 || samples.count == 480 else { return nil }
        let result = samples.withUnsafeBufferPointer { fvad_process(instance, $0.baseAddress, $0.count) }
        return result < 0 ? nil : result == 1
    }
}

/// Majority guard over the last ten 20 ms frames; latches on 6 voiced frames.
public struct SpeechConfirmation: Equatable, Sendable {
    public static let decisionWindow = 10
    public static let framesToCommit = 6
    private var recent: [Bool] = []
    public private(set) var confirmed = false

    public init() {}

    /// Adds one decision. Returns true once speech is confirmed (and stays
    /// true for the rest of the recording; call `reset()` to start over).
    @discardableResult
    public mutating func observe(_ voiced: Bool) -> Bool {
        guard !confirmed else { return true }
        recent.append(voiced)
        if recent.count > Self.decisionWindow { recent.removeFirst() }
        confirmed = recent.filter { $0 }.count >= Self.framesToCommit
        return confirmed
    }

    public mutating func reset() {
        recent.removeAll()
        confirmed = false
    }
}

/// Streaming 24 kHz -> 16 kHz mono Int16 resampler (3:2). Linear
/// interpolation, with the fractional position and the last sample carried
/// across chunks so arbitrary buffer sizes give one continuous stream.
public struct VoiceResampler {
    public static let inputRate = 24_000
    public static let outputRate = 16_000
    private var position: Double = 0
    private var previous: Int16?

    public init() {}

    public mutating func reset() {
        position = 0
        previous = nil
    }

    public mutating func process(_ input: [Int16]) -> [Int16] {
        guard !input.isEmpty else { return [] }
        var out: [Int16] = []
        let step = Double(Self.inputRate) / Double(Self.outputRate)  // 1.5
        var i = position
        while true {
            let j = Int(i.rounded(.down))
            let frac = i - Double(j)
            let a: Int16?
            if j == -1 { a = previous } else if j >= 0 && j < input.count { a = input[j] } else { break }
            let bIndex = j + 1
            let b: Int16? = bIndex >= 0 && bIndex < input.count ? input[bIndex] : nil
            guard let aa = a, let bb = b else { break }
            out.append(Int16((Double(aa) + (Double(bb) - Double(aa)) * frac).rounded()))
            i += step
        }
        position = i - Double(input.count)
        previous = input.last
        return out
    }
}

/// Feeds 24 kHz microphone chunks to a WebRtcVoiceDetector and reports whether
/// speech has been confirmed for the current recording.
public final class VoiceActivityMonitor {
    private let detector: VoiceFrameDetector
    private var resampler = VoiceResampler()
    private var confirmation = SpeechConfirmation()
    private var pending: [Int16] = []

    /// `detector` nil: the real WebRTC VAD. Returns nil when it cannot be created.
    public init?(detector: VoiceFrameDetector? = nil) {
        if let detector { self.detector = detector }
        else {
            guard let real = WebRtcVoiceDetector() else { return nil }
            self.detector = real
        }
    }

    public var confirmed: Bool { confirmation.confirmed }

    public func reset() {
        resampler.reset()
        confirmation.reset()
        pending.removeAll()
    }

    /// Adds 24 kHz mono samples; true once speech is confirmed (latched for
    /// this recording).
    @discardableResult
    public func observe(_ samples24: [Int16]) -> Bool {
        guard !confirmation.confirmed else { return true }
        let samples = resampler.process(samples24)
        pending.append(contentsOf: samples)
        var offset = 0
        while pending.count - offset >= 320 {
            let frame = Array(pending[offset..<offset + 320])
            offset += 320
            _ = confirmation.observe(detector.isVoiced(frame) ?? false)
            if confirmation.confirmed {
                pending.removeAll()
                return true
            }
        }
        if offset > 0 { pending.removeFirst(offset) }
        return false
    }
}
