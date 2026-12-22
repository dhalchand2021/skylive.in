// Offline Parakeet helper. One length-prefixed PCM16LE recording in, one JSON line out.
// A process can handle multiple recordings, but decoder state belongs to one call.
import CoreML
import Darwin
import Foundation

private enum RecognitionError: Error { case audio, model }

private extension MLFeatureProvider {
    func tensor(_ name: String) throws -> MLMultiArray {
        guard let a = featureValue(for: name)?.multiArrayValue else { throw RecognitionError.model }
        return a
    }
}

private func run(_ model: MLModel, _ input: [String: MLMultiArray]) throws -> any MLFeatureProvider {
    try model.prediction(from: MLDictionaryFeatureProvider(dictionary: input))
}

private func scalar(_ n: Int, matrix: Bool = false) throws -> MLMultiArray {
    let a = try MLMultiArray(shape: matrix ? [1, 1] : [1], dataType: .int32)
    a[0] = NSNumber(value: n)
    return a
}

private func zeros(_ shape: [NSNumber]) throws -> MLMultiArray {
    let a = try MLMultiArray(shape: shape, dataType: .float32)
    a.withUnsafeMutableBufferPointer(ofType: Float.self) { p, _ in p.initialize(repeating: 0) }
    return a
}

// A clean EOF between recordings ends the session. A short header or body is an error.
private func readExactly(_ size: Int) throws -> Data? {
    var data = Data()
    while data.count < size {
        guard let chunk = try FileHandle.standardInput.read(upToCount: size - data.count), !chunk.isEmpty else {
            if data.isEmpty { return nil }
            throw RecognitionError.audio
        }
        data.append(chunk)
    }
    return data
}

private func recording() throws -> Data? {
    guard let header = try readExactly(4) else { return nil }
    let size = Int(header.withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(as: UInt32.self)) })
    guard (4_800...720_000).contains(size), size.isMultiple(of: 2),
          let data = try readExactly(size) else { throw RecognitionError.audio }
    return data
}

// Match local_speech.Model's linear interpolation from 24 kHz to 16 kHz.
// Every three PCM samples give the first sample and the midpoint of the next two.
private func waveform(_ pcm: Data) throws -> (MLMultiArray, Int) {
    let n = pcm.count / 3
    let wave = try zeros([1, 240_000])
    pcm.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
        func sample(_ i: Int) -> Float {
            Float(Int16(littleEndian: bytes.loadUnaligned(fromByteOffset: i * 2, as: Int16.self)))
        }
        wave.withUnsafeMutableBufferPointer(ofType: Float.self) { out, _ in
            for i in 0..<(n / 2) {
                out[2 * i] = sample(3 * i) / 32768
                out[2 * i + 1] = (sample(3 * i + 1) + sample(3 * i + 2)) / 65536
            }
            if n % 2 == 1 { out[n - 1] = sample(3 * (n / 2)) / 32768 }
        }
    }
    return (wave, n)
}

private struct Parakeet {
    private let prep, encoder, decoder, joint: MLModel
    private let vocab: [String: String]
    private let blank = 8192

    init(_ folder: URL, prime: Bool) throws {
        func load(_ name: String, units: MLComputeUnits = .cpuOnly) throws -> MLModel {
            let config = MLModelConfiguration()
            config.computeUnits = units
            return try MLModel(contentsOf: folder.appendingPathComponent(name + ".mlmodelc"), configuration: config)
        }
        prep = try load("Preprocessor")
        encoder = try load("Encoder_v2", units: .cpuAndNeuralEngine)
        decoder = try load("Decoder")
        joint = try load("JointDecision")
        let data = try Data(contentsOf: folder.appendingPathComponent("parakeet_v3_vocab.json"))
        vocab = try JSONDecoder().decode([String: String].self, from: data)
        guard vocab.count == blank else { throw RecognitionError.model }
        if prime {
            // Pay the first encoder prediction while the rest of the clip is being recorded.
            _ = try run(encoder, ["mel": zeros([1, 128, 1501]), "mel_length": scalar(16)])
        }
    }

    func recognize(_ pcm: Data) throws -> String {
        let (audio, count) = try waveform(pcm)
        let mel = try run(prep, ["audio_signal": audio, "audio_length": scalar(count)])
        let result = try run(encoder, ["mel": mel.tensor("mel"), "mel_length": mel.tensor("mel_length")])
        let encoded = try result.tensor("encoder")
        let end = try result.tensor("encoder_length")[0].intValue
        guard encoded.shape == [1, 1024, 188], encoded.dataType == .float32,
              (1...188).contains(end) else { throw RecognitionError.model }

        // Greedy TDT decoding. Token and duration are separate outputs.
        let frame = try zeros([1, 1024, 1])
        let length = try scalar(1)
        let target = try scalar(blank, matrix: true)
        var hidden = try zeros([2, 1, 640])
        var cell = try zeros([2, 1, 640])
        var state: (any MLFeatureProvider)?
        var words = ""
        var t = 0
        var emissions = 0
        let channels = encoded.strides[1].intValue
        let stride = encoded.strides[2].intValue
        try encoded.withUnsafeBufferPointer(ofType: Float.self) { src in
            guard channels > 0, stride > 0, 1023 * channels + (end - 1) * stride < src.count
            else { throw RecognitionError.model }
            while t < end {
                try autoreleasepool {
                    if state == nil {
                        state = try run(decoder, ["targets": target, "target_length": length,
                                                  "h_in": hidden, "c_in": cell])
                    }
                    guard let step = state else { throw RecognitionError.model }
                    frame.withUnsafeMutableBufferPointer(ofType: Float.self) { out, _ in
                        for i in 0..<1024 { out[i] = src[i * channels + t * stride] }
                    }
                    let j = try run(joint, ["encoder_step": frame, "decoder_step": step.tensor("decoder")])
                    let token = try j.tensor("token_id")[0].intValue
                    let duration = try j.tensor("duration")[0].intValue
                    guard (0...4).contains(duration) else { throw RecognitionError.model }
                    // A blank advances time without changing the label history.
                    if token != blank {
                        guard let word = vocab[String(token)] else { throw RecognitionError.model }
                        words += word
                        target[0] = NSNumber(value: token)
                        hidden = try step.tensor("h_out")
                        cell = try step.tensor("c_out")
                        state = nil
                        emissions += 1
                    }
                    if duration > 0 || token == blank || emissions == 10 {
                        t += max(1, duration)
                        emissions = 0
                    }
                }
            }
        }
        return words.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

private struct Reply: Encodable {
    let text: String
    let cpuNS = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID)
    let peakRSS: Int
    let peakNeural: UInt64?

    init(_ text: String) {
        self.text = text
        var usage = rusage()
        getrusage(RUSAGE_SELF, &usage)
        peakRSS = usage.ru_maxrss
        var info = rusage_info_v6()
        let status = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) {
                proc_pid_rusage(getpid(), RUSAGE_INFO_V6, $0)
            }
        }
        peakNeural = status == 0 ? info.ri_lifetime_max_neural_footprint : nil
    }
}

let arguments = CommandLine.arguments
guard arguments.count == 2 || (arguments.count == 3 && arguments[2] == "--prime") else { exit(64) }
do {
    let model = try Parakeet(URL(fileURLWithPath: arguments[1]), prime: arguments.count == 3)
    while let pcm = try recording() {
        try autoreleasepool {
            var result = try JSONEncoder().encode(Reply(model.recognize(pcm)))
            result.append(10)
            try FileHandle.standardOutput.write(contentsOf: result)
        }
    }
} catch RecognitionError.audio {
    exit(65)
} catch {
    FileHandle.standardError.write(Data("Could not load or run the Parakeet Core ML models.\n".utf8))
    exit(70)
}
