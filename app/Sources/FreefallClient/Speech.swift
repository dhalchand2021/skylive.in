import AVFoundation
import Foundation

/// Spoken replies: every `say` line is spoken as it arrives.
///
/// The default engine is the on-device voice (AVSpeechSynthesizer): no key,
/// no network. The optional cloud voice uses the OpenAI key the app already
/// keeps for the brain, streams PCM and starts playing on the first chunk.
/// It is off by default and falls back to the on-device voice without a key.
/// `stop()` silences either engine at once (talk shortcut, Esc).
public protocol SpeechEngine: AnyObject {
    var name: String { get }
    /// Queue one line; lines play in order.
    func speak(_ text: String)
    /// Stop now and drop everything queued.
    func stop()
}

/// What the user picked in Settings > Voice.
public struct SpeechSettings: Equatable, Sendable {
    public enum Engine: String, CaseIterable, Sendable {
        case system  // on-device, default
        case openai  // cloud, optional
    }

    /// Spoken replies are opt-in: off unless the user turned them on.
    public var enabled = false
    public var engine: Engine = .system
    /// On-device: an AVSpeechSynthesisVoice identifier (nil = the system
    /// voice for the user's language). Cloud: an OpenAI voice name.
    public var voice: String?
    /// 0...1, 0.5 is normal speed.
    public var rate: Double = 0.5
    /// One word = spoken form per line. Applied only to spoken replies.
    public var pronunciations = ""

    public init(enabled: Bool = false, engine: Engine = .system, voice: String? = nil, rate: Double = 0.5, pronunciations: String = "") {
        self.enabled = enabled
        self.engine = engine
        self.voice = voice
        self.rate = rate
        self.pronunciations = pronunciations
    }

    public static let cloudVoices = ["alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer"]
}

public enum Speech {
    /// The engine for these settings, or nil when voice is off. The cloud
    /// voice needs an OpenAI key; without one the on-device voice speaks.
    public static func make(_ s: SpeechSettings, openAIKey: () -> String?) -> SpeechEngine? {
        guard let engine = makeEngine(s, openAIKey: openAIKey) else { return nil }
        guard !s.pronunciations.isEmpty else { return engine }
        return PronouncedSpeech(engine: engine, rules: s.pronunciations)
    }

    private static func makeEngine(_ s: SpeechSettings, openAIKey: () -> String?) -> SpeechEngine? {
        guard s.enabled else { return nil }
        let local = SystemSpeech(voice: s.engine == .system ? s.voice : nil, rate: s.rate)
        if s.engine == .openai, let key = openAIKey()?.trimmingCharacters(in: .whitespacesAndNewlines), !key.isEmpty {
            let voice = s.voice.flatMap { SpeechSettings.cloudVoices.contains($0) ? $0 : nil } ?? "alloy"
            return OpenAISpeech(key: key, voice: voice, rate: s.rate, fallback: local)
        }
        return local
    }
}

// MARK: - On-device

public final class SystemSpeech: SpeechEngine {
    public let name = "system"
    let synth = AVSpeechSynthesizer()
    let voice: AVSpeechSynthesisVoice?
    let rate: Float
    private let requestedVoice: String?
    private(set) var siriProcess: Process?
    private var siriQueue: [String] = []

    public init(voice: String? = nil, rate: Double = 0.5) {
        self.requestedVoice = voice
        self.voice = voice.flatMap { AVSpeechSynthesisVoice(identifier: $0) }
        // AVSpeechUtterance's own scale: 0...1, default 0.5.
        let lo = Double(AVSpeechUtteranceMinimumSpeechRate), hi = Double(AVSpeechUtteranceMaximumSpeechRate)
        self.rate = Float(lo + (hi - lo) * min(1, max(0, rate)))
    }

    /// The utterance `speak` plays for a line; nil for a blank one.
    public func utterance(_ text: String) -> AVSpeechUtterance? {
        let t = text.precomposedStringWithCanonicalMapping.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return nil }
        let u = AVSpeechUtterance(string: t)
        u.voice = voice
        u.rate = rate
        return u
    }

    public func speak(_ text: String) {
        guard let u = utterance(text) else { return }
        if let id = requestedVoice, Self.isSiriVoice(id) {
            DispatchQueue.main.async { [weak self] in
                self?.siriQueue.append(text)
                self?.startNextSiri()
            }
        } else {
            synth.speak(u)
        }
    }

    public func stop() {
        synth.stopSpeaking(at: .immediate)
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.siriQueue.removeAll()
            let p = self.siriProcess
            self.siriProcess = nil
            if let p, p.isRunning { p.terminate() }
        }
    }

    // Siri voices may be unavailable to an app's AVSpeechSynthesizer.
    // Resolve and speak them in a separate system process. Text goes over
    // stdin so it is absent from the process argument list.
    private static let siriSpeak = #"""
    ObjC.import("AVFoundation");
    ObjC.import("Foundation");
    function run(args) {
      var v = $.AVSpeechSynthesisVoice.voiceWithIdentifier(args[0]);
      ObjC.unwrap(v.identifier);
      var data = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
      var t = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding));
      var u = $.AVSpeechUtterance.speechUtteranceWithString(t);
      u.voice = v;
      u.rate = Number(args[1]);
      var synth = $.AVSpeechSynthesizer.alloc.init;
      synth.speakUtterance(u);
      var deadline = Date.now() + 900000;
      do {
        $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.05));
      } while (synth.isSpeaking && Date.now() < deadline);
      if (synth.isSpeaking) synth.stopSpeakingAtBoundary(0);
    }
    """#

    private func startNextSiri() {
        guard siriProcess == nil, !siriQueue.isEmpty, let id = requestedVoice else { return }
        let text = siriQueue.removeFirst()
        let p = Process()
        let input = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-l", "JavaScript", "-e", Self.siriSpeak, id, String(rate)]
        p.standardInput = input
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        p.terminationHandler = { [weak self, weak p] _ in
            DispatchQueue.main.async {
                guard let self, let p, self.siriProcess === p else { return }
                if p.terminationStatus != 0 { NSLog("Freefall: Siri speech failed") }
                self.siriProcess = nil
                self.startNextSiri()
            }
        }
        do {
            try p.run()
            siriProcess = p
            DispatchQueue.global().async {
                try? input.fileHandleForWriting.write(contentsOf: Data(text.utf8))
                try? input.fileHandleForWriting.close()
            }
        } catch {
            NSLog("Freefall: unable to start Siri speech")
            startNextSiri()
        }
    }

    /// Installed voices for the Settings picker: (identifier, "Name (language)").
    static func isSiriVoice(_ id: String) -> Bool {
        id.hasPrefix("com.apple.siri.") || id.contains(".gryphon_")
    }

    private static let siriList = #"""
    ObjC.import("AVFoundation");
    var vs = $.AVSpeechSynthesisVoice.speechVoices, out = [];
    for (var i = 0; i < Number(vs.count); i++) {
      var v = vs.objectAtIndex(i), id = ObjC.unwrap(v.identifier);
      if (id.indexOf("com.apple.siri.") === 0 || id.indexOf(".gryphon_") >= 0)
        out.push([id, ObjC.unwrap(v.name), ObjC.unwrap(v.language)]);
    }
    JSON.stringify(out);
    """#

    // The helper sees the same Siri catalog as the speech helper.
    private static let siriVoices: [[String]] = {
        let p = Process(), output = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-l", "JavaScript", "-e", siriList]
        p.standardOutput = output
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return [] }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        guard p.terminationStatus == 0 else { return [] }
        return (try? JSONDecoder().decode([[String]].self, from: data)) ?? []
    }()

    static func voiceCatalog(_ entries: [[String]]) -> [(id: String, name: String)] {
        let ordered = entries.filter { $0.count == 3 }.sorted {
            let a = $0[0].hasPrefix("com.apple.siri.") ? 0 : 1
            let b = $1[0].hasPrefix("com.apple.siri.") ? 0 : 1
            return (a, $0[2], $0[1], $0[0]) < (b, $1[2], $1[1], $1[0])
        }
        var seen = Set<String>()
        return ordered.compactMap { v -> (id: String, name: String)? in
            guard seen.insert(v[2] + "|" + v[1]).inserted else { return nil }
            return (v[0], "Siri (\(v[1])) (\(v[2]))")
        }.sorted { $0.name < $1.name }
    }

    public static func language(for id: String) -> String? {
        siriVoices.first { $0.count == 3 && $0[0] == id }?[2]
            ?? AVSpeechSynthesisVoice(identifier: id)?.language
    }

    public static var voices: [(id: String, name: String)] {
        let standard = AVSpeechSynthesisVoice.speechVoices()
            .filter { !isSiriVoice($0.identifier) }
            .map { ($0.identifier, "\($0.name) (\($0.language))") }
        return (standard + voiceCatalog(siriVoices)).sorted { $0.name < $1.name }
    }
}

// MARK: - Cloud (OpenAI), streamed

/// Where streamed PCM16 24 kHz mono audio goes. `VoicePlayer` plays it.
public protocol PCMSink: AnyObject {
    func play(_ pcm: Data)
    func flush()
}

extension VoicePlayer: PCMSink {}

public final class OpenAISpeech: SpeechEngine {
    public let name = "openai"
    public static let endpoint = URL(string: "https://api.openai.com/v1/audio/speech")!
    public static let model = "gpt-4o-mini-tts"
    /// 100 ms of PCM16 at 24 kHz: the first chunk played, and each after it.
    static let chunkBytes = 4_800

    /// Bytes of the response body as they arrive; throws on a non-2xx status.
    public typealias Fetch = (URLRequest) -> AsyncThrowingStream<Data, Error>

    let key: String
    let voice: String
    let speed: Double
    let sink: PCMSink
    let fetch: Fetch
    let fallback: SpeechEngine?
    /// Plain-words errors (never the key), for the client log.
    public var onError: ((String) -> Void)?

    private let lock = NSLock()
    private var queue: [String] = []
    private var worker: Task<Void, Never>?
    private var generation = 0

    public init(key: String, voice: String = "alloy", rate: Double = 0.5, sink: PCMSink = VoicePlayer(),
                fallback: SpeechEngine? = nil, fetch: @escaping Fetch = OpenAISpeech.urlSessionFetch) {
        self.key = key
        self.voice = voice
        // 0.5 -> 1x; 0 -> 0.5x; 1 -> 2x (the API takes 0.25...4).
        self.speed = pow(2, (min(1, max(0, rate)) - 0.5) * 2)
        self.sink = sink
        self.fallback = fallback
        self.fetch = fetch
    }

    public func request(for text: String) -> URLRequest {
        var r = URLRequest(url: Self.endpoint)
        r.httpMethod = "POST"
        r.timeoutInterval = 20
        r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["model": Self.model, "input": text, "voice": voice, "response_format": "pcm",
                                   "speed": (speed * 100).rounded() / 100]
        r.httpBody = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys])
        return r
    }

    public func speak(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        lock.lock()
        queue.append(String(t.prefix(4_000)))
        let start = worker == nil
        let gen = generation
        if start { worker = Task { [weak self] in await self?.drain(gen) } }
        lock.unlock()
    }

    public func stop() {
        lock.lock()
        generation += 1
        queue.removeAll()
        worker?.cancel()
        worker = nil
        lock.unlock()
        sink.flush()
        fallback?.stop()
    }

    func next(_ gen: Int) -> String? {
        lock.lock()
        defer { lock.unlock() }
        guard gen == generation, !queue.isEmpty else {
            if gen == generation { worker = nil }
            return nil
        }
        return queue.removeFirst()
    }

    func current(_ gen: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return gen == generation && !Task.isCancelled
    }

    /// One line at a time; each line's audio is scheduled while it streams,
    /// so the player starts on the first chunk and lines stay in order.
    func drain(_ gen: Int) async {
        while let text = next(gen) {
            var pending = Data()
            var played = false
            do {
                for try await bytes in fetch(request(for: text)) {
                    guard current(gen) else { return }
                    pending.append(bytes)
                    while pending.count >= Self.chunkBytes {
                        sink.play(pending.prefix(Self.chunkBytes))
                        pending.removeFirst(Self.chunkBytes)
                        played = true
                    }
                }
                guard current(gen) else { return }
                let even = pending.count - pending.count % 2
                if even > 0 { sink.play(pending.prefix(even)); played = true }
            } catch {
                guard current(gen) else { return }
                onError?("cloud voice failed: \(Self.describe(error)); using the on-device voice")
                if !played { fallback?.speak(text) }
            }
        }
    }

    public enum FetchError: Error, Equatable { case status(Int) }

    static func describe(_ error: Error) -> String {
        if case FetchError.status(let code) = error { return "HTTP \(code)" }
        return (error as? URLError).map { "network error \($0.code.rawValue)" } ?? "error"
    }

    /// URLSession streaming: yields the body in pieces as they arrive.
    public static func urlSessionFetch(_ request: URLRequest) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, response) = try await URLSession.shared.bytes(for: request)
                    if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                        throw FetchError.status(http.statusCode)
                    }
                    var buf = Data()
                    buf.reserveCapacity(chunkBytes)
                    for try await b in bytes {
                        buf.append(b)
                        if buf.count >= chunkBytes {
                            continuation.yield(buf)
                            buf = Data()
                            buf.reserveCapacity(chunkBytes)
                        }
                    }
                    if !buf.isEmpty { continuation.yield(buf) }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
