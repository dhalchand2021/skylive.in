import AudioToolbox
import AVFoundation
import Combine
import Foundation
import Speech

/// Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples.
public final class PCMConverter {
    public static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true)!
    let converter: AVAudioConverter

    public init?(from input: AVAudioFormat) {
        guard let c = AVAudioConverter(from: input, to: Self.outputFormat) else { return nil }
        // A discrete microphone layout has no speaker positions for a mono
        // downmix. Core Audio may return full buffers of zeros in that case.
        // Take the first input channel, leaving standard layouts unchanged.
        if input.channelCount > 1,
           input.channelLayout?.layoutTag == (kAudioChannelLayoutTag_DiscreteInOrder | input.channelCount) {
            c.channelMap = [0]
        }
        converter = c
    }

    public func convert(_ buffer: AVAudioPCMBuffer) -> [Int16] {
        let ratio = Self.outputFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
        guard let out = AVAudioPCMBuffer(pcmFormat: Self.outputFormat, frameCapacity: capacity) else { return [] }
        var fed = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        guard err == nil, let p = out.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(out.frameLength)))
    }
}

/// Collects samples and emits fixed-size chunks (default 40 ms at 24 kHz).
public struct PCMChunker {
    public let samplesPerChunk: Int
    var pending: [Int16] = []

    public init(chunkMs: Int = 40, sampleRate: Int = 24_000) {
        precondition((20...40).contains(chunkMs), "chunks are 20-40 ms")
        samplesPerChunk = sampleRate * chunkMs / 1000
    }

    /// Little-endian PCM16 chunks ready to send.
    public mutating func push(_ samples: [Int16]) -> [Data] {
        pending += samples
        var out: [Data] = []
        while pending.count >= samplesPerChunk {
            let chunk = pending.prefix(samplesPerChunk)
            pending.removeFirst(samplesPerChunk)
            out.append(Self.littleEndian(Array(chunk)))
        }
        return out
    }

    public mutating func flush() -> Data? {
        guard !pending.isEmpty else { return nil }
        defer { pending.removeAll() }
        return Self.littleEndian(pending)
    }

    public static func littleEndian(_ s: [Int16]) -> Data {
        var d = Data(capacity: s.count * 2)
        for v in s {
            let u = UInt16(bitPattern: v)
            d.append(UInt8(u & 0xFF))
            d.append(UInt8(u >> 8))
        }
        return d
    }
}

/// RMS level in 0...1 (dBFS -50...0 mapped linearly), drives the listening rings.
public enum AudioLevel {
    public static func rms(_ s: [Int16]) -> Double {
        guard !s.isEmpty else { return 0 }
        var sum = 0.0
        for v in s { let f = Double(v) / 32768; sum += f * f }
        return (sum / Double(s.count)).squareRoot()
    }

    public static func level(_ s: [Int16]) -> Double {
        let r = rms(s)
        guard r > 0 else { return 0 }
        let db = 20 * log10(r)
        return min(1, max(0, (db + 50) / 50))
    }
}

/// Request access without opening an audio stream.
@MainActor
public final class MicrophonePermission: ObservableObject {
    @Published public private(set) var status: AVAuthorizationStatus
    @Published public private(set) var requesting = false
    private let readStatus: () -> AVAuthorizationStatus
    private let request: () async -> Bool

    public convenience init() {
        self.init(readStatus: { MicStreamer.permission },
                  request: { await AVCaptureDevice.requestAccess(for: .audio) })
    }

    init(readStatus: @escaping () -> AVAuthorizationStatus, request: @escaping () async -> Bool) {
        self.readStatus = readStatus
        self.request = request
        status = readStatus()
    }

    public func refresh() {
        let current = readStatus()
        if current != status { status = current }
    }

    public func resolve(openSettings: () -> Void) async {
        guard !requesting else { return }
        refresh()
        guard status == .notDetermined else {
            openSettings()
            return
        }
        requesting = true
        defer { requesting = false }
        _ = await request()
        refresh()
    }
}

/// Microphone -> 24 kHz mono PCM16 chunks. Starting it opens the mic (and may
/// prompt for permission); nothing starts it until the user holds the talk key.
public final class MicStreamer {
    let engine = AVAudioEngine()
    let lock = NSLock()
    var converter: PCMConverter?
    var chunker = PCMChunker()
    var tapInstalled = false
    public var onChunk: ((Data) -> Void)?
    public var onLevel: ((Double) -> Void)?
    public private(set) var running = false

    public init() {}

    deinit {
        stopEngine(flush: false)
    }

    public static var permission: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    public func start() throws {
        guard !running else { return }
        let input = engine.inputNode
        let fmt = Self.tapFormat(hardware: input.inputFormat(forBus: 0), node: input.outputFormat(forBus: 0))
        guard fmt.sampleRate > 0, fmt.channelCount > 0 else {
            throw NSError(domain: "Freefall.Mic", code: 1, userInfo: [NSLocalizedDescriptionKey: "No active audio input device"])
        }
        lock.withLock {
            converter = PCMConverter(from: fmt)
        }
        if tapInstalled {
            input.removeTap(onBus: 0)
            tapInstalled = false
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { [weak self] buf, _ in self?.handle(buf) }
        tapInstalled = true
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            tapInstalled = false
            throw error
        }
        running = true
    }

    /// The format the microphone tap is installed with: the input hardware's
    /// own (public #1207). After a switch to the saved device, the node's
    /// output format can still carry the output device's rate (44.1 kHz with
    /// the input at 48 kHz), and installTap then raises "format mismatch" and
    /// the mic never starts. `PCMConverter` resamples either way. The node's
    /// format stays the fallback when the hardware reports none.
    static func tapFormat(hardware: AVAudioFormat, node: AVAudioFormat) -> AVAudioFormat {
        hardware.sampleRate > 0 && hardware.channelCount > 0 ? hardware : node
    }

    public func stop() {
        stopEngine(flush: true)
    }

    private func stopEngine(flush: Bool) {
        guard running || tapInstalled else { return }
        if tapInstalled {
            engine.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
        engine.stop()
        running = false
        let tail: Data? = lock.withLock {
            flush ? chunker.flush() : nil
        }
        if let tail { onChunk?(tail) }
    }

    /// Public so tests can feed generated buffers without a microphone.
    public func handle(_ buf: AVAudioPCMBuffer) {
        let (lv, chunks): (Double?, [Data]) = lock.withLock {
            if converter == nil { converter = PCMConverter(from: buf.format) }
            guard let samples = converter?.convert(buf), !samples.isEmpty else { return (nil, []) }
            return (AudioLevel.level(samples), chunker.push(samples))
        }
        if let lv { onLevel?(lv) }
        for c in chunks { onChunk?(c) }
    }
}

/// On-device macOS Speech Recognition fallback so push-to-talk and the mic
/// button work with any provider (e.g. OpenRouter) without an OpenAI STT key.
public final class LocalSpeechRecognizer {
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var tapInstalled = false
    private var silenceTimer: DispatchWorkItem?
    private var latestTranscript = ""
    private var delivered = false
    private var autoStop = false
    private let lock = NSLock()

    public var onPartial: ((String) -> Void)?
    public var onFinal: ((String) -> Void)?
    public var onLevel: ((Double) -> Void)?
    public var onError: ((String) -> Void)?
    public private(set) var running = false

    public init() {}

    deinit {
        cancel()
    }

    public func start(autoStopOnSilence: Bool) {
        guard !running else { return }
        autoStop = autoStopOnSilence
        latestTranscript = ""
        delivered = false

        let auth = SFSpeechRecognizer.authorizationStatus()
        if auth == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { [weak self] status in
                DispatchQueue.main.async {
                    guard let self else { return }
                    if status == .authorized {
                        self.beginCapture()
                    } else {
                        self.onError?("Allow Speech Recognition in System Settings to use local voice")
                    }
                }
            }
            return
        }
        guard auth == .authorized else {
            onError?("Allow Speech Recognition in System Settings to use local voice")
            return
        }
        beginCapture()
    }

    private func beginCapture() {
        guard !running else { return }
        guard let recognizer = SFSpeechRecognizer(locale: .current) ?? SFSpeechRecognizer(),
              recognizer.isAvailable else {
            onError?("On-device speech recognition is currently unavailable")
            return
        }
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        if recognizer.supportsOnDeviceRecognition {
            req.requiresOnDeviceRecognition = true
        }
        request = req

        let input = engine.inputNode
        let fmt = MicStreamer.tapFormat(hardware: input.inputFormat(forBus: 0), node: input.outputFormat(forBus: 0))
        guard fmt.sampleRate > 0, fmt.channelCount > 0 else {
            onError?("No active audio input device")
            return
        }
        if tapInstalled {
            input.removeTap(onBus: 0)
            tapInstalled = false
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { [weak self] buf, _ in
            guard let self else { return }
            self.request?.append(buf)
            if let ch = buf.floatChannelData?[0] {
                let n = Int(buf.frameLength)
                var sum: Float = 0
                for i in 0..<n { let v = ch[i]; sum += v * v }
                let rms = n > 0 ? sqrt(sum / Float(n)) : 0
                let level = min(1.0, Double(rms) * 8.0)
                DispatchQueue.main.async { self.onLevel?(level) }
            }
        }
        tapInstalled = true

        do {
            engine.prepare()
            try engine.start()
            running = true
        } catch {
            cleanupAudio()
            onError?("Microphone unavailable")
            return
        }

        task = recognizer.recognitionTask(with: req) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self else { return }
                if let result {
                    let text = result.bestTranscription.formattedString.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !text.isEmpty {
                        self.latestTranscript = text
                        self.onPartial?(text)
                        if self.autoStop && self.running {
                            self.resetSilenceTimer()
                        }
                    }
                    if result.isFinal {
                        self.finish(deliver: true)
                    }
                }
                if error != nil && self.running {
                    self.finish(deliver: !self.latestTranscript.isEmpty)
                }
            }
        }
    }

    private func resetSilenceTimer() {
        silenceTimer?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.stop()
        }
        silenceTimer = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.35, execute: work)
    }

    public func stop() {
        guard running else { return }
        finish(deliver: true)
    }

    public func cancel() {
        finish(deliver: false)
    }

    private func finish(deliver: Bool) {
        let shouldDeliver: Bool = lock.withLock {
            if delivered { return false }
            delivered = true
            return deliver
        }
        silenceTimer?.cancel()
        silenceTimer = nil
        request?.endAudio()
        request = nil
        task?.cancel()
        task = nil
        cleanupAudio()
        running = false
        onLevel?(0)
        if shouldDeliver {
            let text = latestTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
            latestTranscript = ""
            onFinal?(text)
        } else {
            latestTranscript = ""
        }
    }

    private func cleanupAudio() {
        if tapInstalled {
            engine.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
        if engine.isRunning {
            engine.stop()
        }
    }
}
