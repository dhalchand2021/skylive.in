import AVFoundation
import Foundation

/// Voicebox 0.5's local, history-free generation API.
public enum VoiceboxAPI {
    public struct Profile: Decodable, Identifiable, Sendable {
        public let id: String
        public let name: String
        public let language: String
        let presetEngine: String?
        let defaultEngine: String?
    }

    private final class LocalOnly: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
        func urlSession(_ session: URLSession, task: URLSessionTask,
                        willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.urlCache = nil
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: LocalOnly(), delegateQueue: nil)
    }()
    private static let base = URL(string: "http://127.0.0.1:17493")!
    typealias Fetch = (URLRequest) async throws -> Data

    private static func fetch(_ request: URLRequest) async throws -> Data {
        let (data, response) = try await session.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }

    public static func profiles() async throws -> [Profile] {
        try await profiles(using: fetch)
    }

    static func profiles(using send: Fetch) async throws -> [Profile] {
        let data = try await send(URLRequest(url: base.appendingPathComponent("profiles"), timeoutInterval: 5))
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode([Profile].self, from: data)
    }

    static func render(_ id: String, _ text: String, using send: Fetch = fetch) async throws -> Data {
        guard !id.isEmpty, let profile = try await profiles(using: send).first(where: { $0.id == id })
        else { throw URLError(.resourceUnavailable) }
        try Task.checkCancellation()
        var request = URLRequest(url: base.appendingPathComponent("generate/stream"), timeoutInterval: 120)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: [
            "profile_id": id, "text": text, "language": profile.language,
            "engine": profile.presetEngine ?? profile.defaultEngine ?? "qwen", "personality": false
        ] as [String: Any])
        let audio = try await send(request)
        guard audio.starts(with: "RIFF".utf8), audio.dropFirst(8).starts(with: "WAVE".utf8)
        else { throw URLError(.cannotDecodeContentData) }
        return audio
    }
}

public final class VoiceboxSpeech: SpeechEngine {
    public let name = "voicebox"
    public var onError: ((String) -> Void)?
    private let fallback: SpeechEngine
    private let render: (String) async throws -> Data
    private let play: @MainActor (Data) async throws -> Void
    @MainActor private var pending: [String] = []
    @MainActor private var worker: Task<Void, Never>?

    init(fallback: SpeechEngine, render: @escaping (String) async throws -> Data,
         play: @escaping @MainActor (Data) async throws -> Void) {
        self.fallback = fallback
        self.render = render
        self.play = play
    }

    convenience init(profileID: String?, rate: Double, fallback: SpeechEngine) {
        self.init(fallback: fallback, render: { try await VoiceboxAPI.render(profileID ?? "", $0) }) { data in
            let player = try AVAudioPlayer(data: data)
            player.enableRate = true
            player.rate = Float(pow(2.0, 2 * min(1, max(0, rate)) - 1))
            guard player.play() else { throw URLError(.cannotOpenFile) }
            defer { player.stop() }
            while player.isPlaying { try await Task.sleep(for: .milliseconds(30)) }
        }
    }

    public func speak(_ text: String) {
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        DispatchQueue.main.async { [self] in
            pending.append(text)
            guard worker == nil else { return }
            worker = Task { @MainActor in await self.drain() }
        }
    }

    @MainActor private func drain() async {
        defer { if !Task.isCancelled { worker = nil } }
        while !pending.isEmpty && !Task.isCancelled {
            let text = pending.removeFirst()
            do {
                let audio = try await render(text)
                try Task.checkCancellation()
                try await play(audio)
            } catch {
                guard !Task.isCancelled else { return }
                onError?("Voicebox could not speak. Using the Mac voice. Check Voicebox and refresh the profile list.")
                fallback.speak(text)
                while (fallback as? SystemSpeech)?.synth.isSpeaking == true && !Task.isCancelled {
                    try? await Task.sleep(for: .milliseconds(50))
                }
            }
        }
    }

    public func stop() {
        DispatchQueue.main.async { [self] in
            worker?.cancel()
            worker = nil
            pending.removeAll()
            fallback.stop()
        }
    }
}
