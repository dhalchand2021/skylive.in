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
        case local   // the user's own voice app, an OpenAI-style /v1/audio/speech on 127.0.0.1 (#1598)
    }

    /// Spoken replies are opt-in: off unless the user turned them on.
    public var enabled = false
    public var engine: Engine = .system
    /// On-device: an AVSpeechSynthesisVoice identifier (nil = the system
    /// voice for the user's language). Cloud: an OpenAI voice name. Custom
    /// local: the voice name the local server takes.
    public var voice: String?
    /// 0...1, 0.5 is normal speed.
    public var rate: Double = 0.5
    /// Custom local engine: the server base (e.g. http://127.0.0.1:8080/v1)
    /// and the model name it expects; the voice field above is its voice.
    public var localURL: String = ""
    public var localModel: String = ""

    public init(enabled: Bool = false, engine: Engine = .system, voice: String? = nil, rate: Double = 0.5,
                localURL: String = "", localModel: String = "") {
        self.enabled = enabled
        self.engine = engine
        self.voice = voice
        self.rate = rate
        self.localURL = localURL
        self.localModel = localModel
    }

    public static let cloudVoices = ["alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer"]
}

public enum Speech {
    /// The engine for these settings, or nil when voice is off. The cloud
    /// voice needs an OpenAI key; without one the on-device voice speaks.
    /// A custom local engine needs a loopback URL; an unusable one falls
    /// back to the on-device voice, never to the cloud.
    public static func make(_ s: SpeechSettings, openAIKey: () -> String?) -> SpeechEngine? {
        guard s.enabled else { return nil }
        let local = SystemSpeech(voice: s.engine == .system ? s.voice : nil, rate: s.rate)
        if s.engine == .openai, let key = openAIKey()?.trimmingCharacters(in: .whitespacesAndNewlines), !key.isEmpty {
            let voice = s.voice.flatMap { SpeechSettings.cloudVoices.contains($0) ? $0 : nil } ?? "alloy"
            return OpenAISpeech(key: key, voice: voice, rate: s.rate, fallback: local)
        }
        if s.engine == .local, let server = LocalSpeech.Server(s.localURL) {
            return LocalSpeech(server: server, model: s.localModel, voice: s.voice ?? "", rate: s.rate, fallback: local)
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

    public init(voice: String? = nil, rate: Double = 0.5) {
        self.voice = voice.flatMap { AVSpeechSynthesisVoice(identifier: $0) }
        // AVSpeechUtterance's own scale: 0...1, default 0.5.
        let lo = Double(AVSpeechUtteranceMinimumSpeechRate), hi = Double(AVSpeechUtteranceMaximumSpeechRate)
        self.rate = Float(lo + (hi - lo) * min(1, max(0, rate)))
    }

    /// The utterance `speak` plays for a line; nil for a blank one.
    public func utterance(_ text: String) -> AVSpeechUtterance? {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return nil }
        let u = AVSpeechUtterance(string: t)
        u.voice = voice
        u.rate = rate
        return u
    }

    public func speak(_ text: String) {
        guard let u = utterance(text) else { return }
        synth.speak(u)  // queued after anything still speaking
    }

    public func stop() { synth.stopSpeaking(at: .immediate) }

    /// Installed voices for the Settings picker: (identifier, "Name (language)").
    public static var voices: [(id: String, name: String)] {
        AVSpeechSynthesisVoice.speechVoices()
            .sorted { ($0.language, $0.name) < ($1.language, $1.name) }
            .map { ($0.identifier, "\($0.name) (\($0.language))") }
    }
}

// MARK: - Cloud (OpenAI), streamed

/// Where streamed PCM16 24 kHz mono audio goes. `VoicePlayer` plays it.
public protocol PCMSink: AnyObject {
    func play(_ pcm: Data)
    func flush()
}

extension VoicePlayer: PCMSink {}

public class OpenAISpeech: SpeechEngine {
    public var name: String { "openai" }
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

// MARK: - Custom local (OpenAI-style /v1/audio/speech on loopback)

/// The user's own voice app behind a local server (#1598): the same streaming
/// PCM contract as the cloud voice, but the endpoint must listen on loopback —
/// a reply's text never leaves this Mac and no key is sent. A server that is
/// not loopback is refused at the door (`Server.init` returns nil) so the
/// on-device voice speaks instead.
public final class LocalSpeech: OpenAISpeech {
    /// A validated loopback base URL, e.g. http://127.0.0.1:8080/v1.
    public struct Server: Equatable, Sendable {
        public let base: URL

        public init?(_ raw: String) {
            let t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let u = URLComponents(string: t),
                  let scheme = u.scheme?.lowercased(), ["http", "https"].contains(scheme),
                  let host = u.host?.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]")),
                  host == "127.0.0.1" || host == "localhost" || host == "::1",
                  u.user == nil, u.password == nil,
                  let base = u.url
            else { return nil }
            self.base = base
        }
    }

    public override var name: String { "local" }
    let server: Server
    let model: String

    /// The contract an agent needs to bridge a voice app to Freefall (the
    /// "Give this to your agent" button in Settings > Voice copies it).
    public static let agentBrief = """
        Make my local voice app serve Freefall's spoken replies.

        Contract: an OpenAI-style speech endpoint reachable only on loopback.
        - POST http://127.0.0.1:<port>/v1/audio/speech
        - JSON body: {"model": "<name>", "input": "<reply text>", "voice": "<name>", "response_format": "pcm", "speed": <0.25-4.0>}
        - Response: raw PCM16 24 kHz mono audio, streamed; non-2xx means error.
        - No auth header is sent; the server must bind to 127.0.0.1/localhost only.
        - Settings > Voice > Voice engine > Custom (local server) takes the base
          URL (the part before /audio/speech), the model name and a voice name.
        - Test: curl -s -X POST http://127.0.0.1:<port>/v1/audio/speech \\
            -H 'Content-Type: application/json' \\
            -d '{"model":"<name>","input":"hello","voice":"<voice>","response_format":"pcm"}' | wc -c
          then pick the server in Settings and press "Play a test reply".
        """

    public init(server: Server, model: String, voice: String, rate: Double = 0.5, sink: PCMSink = VoicePlayer(),
                fallback: SpeechEngine? = nil, fetch: @escaping Fetch = OpenAISpeech.urlSessionFetch) {
        self.server = server
        self.model = model
        super.init(key: "", voice: voice, rate: rate, sink: sink, fallback: fallback, fetch: fetch)
    }

    /// Same request shape as the cloud voice minus the key, pointed at the
    /// local server. Voice and model names are whatever the server takes.
    public override func request(for text: String) -> URLRequest {
        var r = URLRequest(url: server.base.appendingPathComponent("audio/speech"))
        r.httpMethod = "POST"
        r.timeoutInterval = 20
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = [
            "model": model.isEmpty ? "default" : model,
            "input": text,
            "voice": voice.isEmpty ? "default" : voice,
            "response_format": "pcm",
            "speed": (speed * 100).rounded() / 100,
        ]
        r.httpBody = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys])
        return r
    }
}
