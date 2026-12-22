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
        case system
        case openai
        case custom
    }

    public var enabled = false
    public var engine: Engine = .system
    public var voice: String?
    public var rate: Double = 0.5
    public var customEndpoint: String?
    public var customModel: String?
    public var customKeyFile: String?

    public init(
        enabled: Bool = false,
        engine: Engine = .system,
        voice: String? = nil,
        rate: Double = 0.5,
        customEndpoint: String? = nil,
        customModel: String? = nil,
        customKeyFile: String? = nil
    ) {
        self.enabled = enabled
        self.engine = engine
        self.voice = voice
        self.rate = rate
        self.customEndpoint = customEndpoint
        self.customModel = customModel
        self.customKeyFile = customKeyFile
    }

    public static let cloudVoices = ["alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer"]
}

public enum Speech {
    public static func isLoopbackHost(_ host: String) -> Bool {
        let h = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        if h == "localhost" || h == "::1" || h == "0:0:0:0:0:0:0:1" { return true }
        let parts = h.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4, parts[0] == "127" else { return false }
        return parts.allSatisfy { p in
            !p.isEmpty && p.allSatisfy(\.isASCII) && p.allSatisfy(\.isNumber) && (Int(p).map { (0...255).contains($0) } ?? false)
        }
    }

    public static func validatedCustomEndpoint(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let c = URLComponents(string: trimmed),
              let scheme = c.scheme?.lowercased(), scheme == "http" || scheme == "https",
              c.user == nil, c.password == nil, c.fragment == nil,
              let host = c.host, !host.isEmpty,
              c.port.map({ (1...65535).contains($0) }) ?? true,
              scheme == "https" || isLoopbackHost(host),
              let url = c.url else {
            return nil
        }
        return url
    }

    public static func make(_ s: SpeechSettings, openAIKey: () -> String?,
                            customKey: () -> String? = { nil }) -> SpeechEngine? {
        guard s.enabled else { return nil }
        let local = SystemSpeech(voice: s.engine == .system ? s.voice : nil, rate: s.rate)
        if s.engine == .openai, let key = openAIKey()?.trimmingCharacters(in: .whitespacesAndNewlines), !key.isEmpty {
            let voice = s.voice.flatMap { SpeechSettings.cloudVoices.contains($0) ? $0 : nil } ?? "alloy"
            return OpenAISpeech(key: key, voice: voice, rate: s.rate, fallback: local)
        }
        if s.engine == .custom {
            let rawModel = s.customModel?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            guard let url = validatedCustomEndpoint(s.customEndpoint ?? ""), !rawModel.isEmpty else {
                return local
            }
            var resolvedKey: String? = nil
            let rawKeyFile = s.customKeyFile?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !rawKeyFile.isEmpty {
                let expanded = (rawKeyFile as NSString).expandingTildeInPath
                guard let content = try? String(contentsOfFile: expanded, encoding: .utf8) else {
                    return local
                }
                let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !trimmed.isEmpty else { return local }
                resolvedKey = trimmed
            } else if let stored = customKey()?.trimmingCharacters(in: .whitespacesAndNewlines), !stored.isEmpty {
                resolvedKey = stored
            }
            let rawVoice = s.voice?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let voice = rawVoice.isEmpty ? "default" : rawVoice
            return OpenAISpeech(
                key: resolvedKey,
                voice: voice,
                rate: s.rate,
                endpoint: url,
                model: rawModel,
                name: "custom",
                fallback: local
            )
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

private final class NoRedirectDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

public final class OpenAISpeech: SpeechEngine {
    public let name: String
    public static let endpoint = URL(string: "https://api.openai.com/v1/audio/speech")!
    public static let model = "gpt-4o-mini-tts"
    static let chunkBytes = 4_800
    private static let noRedirectSession = URLSession(configuration: .ephemeral, delegate: NoRedirectDelegate(), delegateQueue: nil)

    public typealias Fetch = (URLRequest) -> AsyncThrowingStream<Data, Error>

    let key: String?
    let voice: String
    let speed: Double
    let endpoint: URL
    let model: String
    let sink: PCMSink
    let fetch: Fetch
    let fallback: SpeechEngine?
    public var onError: ((String) -> Void)?

    private let lock = NSLock()
    private var queue: [String] = []
    private var worker: Task<Void, Never>?
    private var generation = 0

    public init(
        key: String?,
        voice: String = "alloy",
        rate: Double = 0.5,
        endpoint: URL = OpenAISpeech.endpoint,
        model: String = OpenAISpeech.model,
        name: String = "openai",
        sink: PCMSink = VoicePlayer(),
        fallback: SpeechEngine? = nil,
        fetch: @escaping Fetch = OpenAISpeech.urlSessionFetch
    ) {
        self.key = key
        self.voice = voice
        self.speed = pow(2, (min(1, max(0, rate)) - 0.5) * 2)
        self.endpoint = endpoint
        self.model = model
        self.name = name
        self.sink = sink
        self.fallback = fallback
        self.fetch = fetch
    }

    public func request(for text: String) -> URLRequest {
        var r = URLRequest(url: endpoint)
        r.httpMethod = "POST"
        r.timeoutInterval = 20
        if let key, !key.isEmpty {
            r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        }
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["model": model, "input": text, "voice": voice, "response_format": "pcm",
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
                    let (bytes, response) = try await OpenAISpeech.noRedirectSession.bytes(for: request)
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
