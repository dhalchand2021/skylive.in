import Foundation

/// Whether a provider Settings > Models lists can answer right now: one free
/// models-list request per provider that has what it needs (the same request
/// the key check sends), or the plain reason it cannot be asked. Nothing is
/// billed and no prompt is sent.
public enum ProviderAvailability {
    public enum Status: Equatable, Sendable {
        case checking
        case ready
        /// The provider accepted the key but says it is over its limit or out of credit.
        case limited
        /// Nothing to ask: a missing key, the scripted Demo model, an unsaved Codex sign-in, a table the brain refuses.
        case off(String)
        /// Asked and got no usable answer: the provider refused the key, or nothing answered.
        case failed(String)

        public var summary: String {
            switch self {
            case .checking: return "Checking..."
            case .ready: return "Ready"
            case .limited: return "Over its limit"
            case .off(let why), .failed(let why): return why
            }
        }
    }

    public struct Check: Equatable, Sendable {
        public var request: URLRequest
        /// A custom base URL: no usable answer saves as "not verified" rather than a failure.
        public var custom: Bool
    }

    /// The request that tells whether this provider answers, nil when none is
    /// made: the Demo model and the ChatGPT plan need no request, a key the
    /// user has not saved cannot be sent, and a base URL the brain would
    /// refuse never gets the key.
    public static func check(for p: BrainLaunch.Provider, key: String?, keySaved: Bool,
                             baseURL: String? = nil, allowCleartext: Bool = false) -> Check? {
        if p.scripted || p.vendor == "chatgpt" { return nil }
        if p.keyError != nil { return nil }
        if p.custom {
            let base = (p.baseURL ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
            guard !base.isEmpty, KeyCheck.brainAllows(baseURL: base, allowCleartext: allowCleartext) else { return nil }
            if p.keyAccount != nil && !keySaved { return nil }
            guard let url = URL(string: base + "/models") else { return nil }
            var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
            req.httpMethod = "GET"
            let k = (key ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !k.isEmpty { req.setValue("Bearer \(k)", forHTTPHeaderField: "Authorization") }
            return Check(request: req, custom: false)
        }
        if p.vendor == "ollama" {
            let base = (baseURL ?? "http://127.0.0.1:11434/v1").trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
            guard let url = URL(string: base + "/models") else { return nil }
            var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 2)
            req.httpMethod = "GET"
            return Check(request: req, custom: false)
        }
        guard p.keyAccount != nil, keySaved, let k = key, !k.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        else { return nil }
        switch KeyCheck.plan(provider: p.name, key: k, baseURL: baseURL, allowCleartext: allowCleartext) {
        case .send(let r, let custom): return Check(request: r, custom: custom)
        case .none, .saveUnchecked: return nil
        }
    }

    /// The status a provider has without any network: nil when a request decides it.
    public static func statusWithoutRequest(for p: BrainLaunch.Provider, keySaved: Bool,
                                            chatgpt: ChatGPTPlan.SignIn) -> Status? {
        if p.scripted { return .off("Demo: scripted model, no network") }
        if p.vendor == "chatgpt" { return chatgpt.usable ? .ready : .off(chatgpt.summary) }
        if let e = p.keyError { return .off(e) }
        if let a = p.keyAccount, !keySaved { return .off("No \(a) key saved") }
        return nil
    }

    /// The HTTP status of the availability request -> a status.
    public static func status(http status: Int?, custom: Bool = false) -> Status {
        switch KeyCheck.verdict(status: status, custom: custom) {
        case .valid: return .ready
        case .limited: return .limited
        case .refused: return .failed("The provider refused the key")
        case .unreachable: return .failed("No answer from the provider")
        case .notVerified: return .off("Saved, not verified: the base URL gave no usable answer")
        }
    }
}
