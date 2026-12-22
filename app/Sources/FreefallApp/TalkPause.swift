import Foundation

/// 24 kHz PCM16. Count delivered samples so a stalled microphone never
/// looks like a pause. Keep a short lead-in for soft initial consonants.
struct TalkPause {
    var pauseSeconds: Double
    private var peak = 0.0
    private var low = Double.infinity
    private var high = 0.0
    private var noiseFloor = 0.0

    init(pauseSeconds: Double) {
        self.pauseSeconds = pauseSeconds
    }

    private var lead = [Data]()
    private var quietSamples = 0
    private(set) var speaking = false

    mutating func feed(_ pcm: Data, send: (Data) -> Void) -> Bool {
        let count = pcm.count / 2
        guard count > 0 else { return false }
        let energy = pcm.withUnsafeBytes { bytes in
            var sum = 0.0
            for i in 0..<count {
                let sample = Double(bytes.loadUnaligned(fromByteOffset: i * 2, as: Int16.self))
                sum += sample * sample
            }
            return sum / Double(count)
        }
        let level = energy.squareRoot()
        if !speaking {
            // Keep a learned hum from opening a new clip. Follow it back down
            // when the room gets quieter.
            noiseFloor = min(noiseFloor, level)
            if level <= max(185, noiseFloor * 2) {
                lead.append(pcm)
                if lead.count > 8 { lead.removeFirst() }
                return false
            }
            lead.forEach(send)
            lead.removeAll()
            speaking = true
        }
        // Like EnergyVAD, count a steady tail at least 10 dB below the
        // speech peak as a pause. A change over 6 dB restarts the window.
        peak = max(peak, level)
        let quiet = level <= 110
        let candidate = quiet || level <= peak * 0.316
        let bounded = max(110, level)
        if !candidate || max(high, bounded) > min(low, bounded) * 2 {
            quietSamples = 0
            low = .infinity
            high = 0
        }
        if candidate {
            low = min(low, bounded)
            high = max(high, bounded)
            quietSamples += count
        }
        // Leave a little padding for recognition, without uploading the full pause.
        if quietSamples <= 12_000 { send(pcm) }
        guard quietSamples >= Int(pauseSeconds * 24_000) else { return false }
        let floor = quiet ? 0 : low
        self = TalkPause(pauseSeconds: pauseSeconds)
        noiseFloor = floor
        return true
    }
}
