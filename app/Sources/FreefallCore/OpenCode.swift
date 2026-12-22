import Foundation

/// The OpenCode inference plans and their different endpoints (docs:
/// opencode.ai/docs/console/go and /docs/console/harnesses). OpenCode has one
/// API key (`OPENCODE_API_KEY`, `oc_sk_...`), but pay-as-you-go, Go and a
/// Console provider connection are served from different base URLs.
public enum OpenCodePlan: String, CaseIterable, Codable, Sendable {
    /// OpenCode Models, paid from workspace credits: https://opencode.ai/inference/openai/v1
    case models
    /// OpenCode Go, Go Plus and Go Teams: https://opencode.ai/inference/go/openai/v1
    case go
    /// A provider connected in Console > Providers: https://opencode.ai/inference/custom/<connection_id>
    case provider

    public var title: String {
        switch self {
        case .models: return "OpenCode Models (pay-as-you-go)"
        case .go: return "OpenCode Go (Go, Go Plus, Go Teams)"
        case .provider: return "OpenCode provider connection"
        }
    }

    public var shortTitle: String {
        switch self {
        case .models: return "Models"
        case .go: return "Go"
        case .provider: return "Provider"
        }
    }

    /// Brain vendor (provider spec prefix) for this endpoint.
    public var vendor: String {
        switch self {
        case .models: return "opencode"
        case .go: return "opencode-go"
        case .provider: return "opencode-provider"
        }
    }

    public var detail: String {
        switch self {
        case .models:
            return "Pay as you go from your OpenCode Console workspace credits. Endpoint: https://opencode.ai/inference/openai/v1"
        case .go:
            return "Your OpenCode Go, Go Plus or Go Teams subscription. Endpoint: https://opencode.ai/inference/go/openai/v1"
        case .provider:
            return "A provider connected in OpenCode Console > Providers, called through its Console API URL (https://opencode.ai/inference/custom/conn_...)."
        }
    }
}

public enum OpenCode {
    public static let providerName = "OpenCode"
    public static let keyAccount = "OPENCODE_API_KEY"
    /// Present on both OpenCode Models and Go.
    public static let defaultModel = "claude-haiku-5-5"
    public static let providerBaseURLEnvVar = "FREEFALL_OPENCODE_PROVIDER_BASE_URL"

    /// The Console API URL for a provider connection: accepts the connection id
    /// (`conn_...`) or the full https://opencode.ai/inference/custom/<id> URL,
    /// with an optional trailing slash or `/chat/completions`. nil when invalid.
    public static func connectionBaseURL(_ input: String) -> String? {
        var s = input.trimmingCharacters(in: .whitespacesAndNewlines)
        while s.hasSuffix("/") { s.removeLast() }
        let suffix = "/chat/completions"
        if s.lowercased().hasSuffix(suffix) {
            s.removeLast(suffix.count)
            while s.hasSuffix("/") { s.removeLast() }
        }
        guard !s.isEmpty else { return nil }
        let id: String
        if s.contains("://") {
            guard let c = URLComponents(string: s), let scheme = c.scheme?.lowercased(), scheme == "https",
                  let host = c.host?.lowercased(), host == "opencode.ai",
                  c.user == nil, c.password == nil, c.query == nil, c.fragment == nil else { return nil }
            let parts = c.path.split(separator: "/").map(String.init)
            guard parts.count == 3, parts[0] == "inference", parts[1] == "custom" else { return nil }
            id = parts[2]
        } else {
            id = s
        }
        guard !id.isEmpty, id.count <= 128,
              id.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-") }) else {
            return nil
        }
        return "https://opencode.ai/inference/custom/\(id)"
    }

    // MARK: - Model scan

    /// The model list endpoint for a plan: OpenCode Models and Go have their
    /// own `/v1/models`; a provider connection is read from the Console model
    /// list (which includes connected providers and their API base URLs).
    public static func modelsURL(plan: OpenCodePlan, connectionBaseURL: String? = nil) -> URL? {
        switch plan {
        case .models: return URL(string: "https://opencode.ai/inference/v1/models")
        case .go: return URL(string: "https://opencode.ai/inference/go/v1/models")
        case .provider:
            guard connectionBaseURL != nil else { return nil }
            return URL(string: "https://opencode.ai/console/api/v1/models")
        }
    }

    /// GET the plan's model list with the user's OpenCode key. Only opencode.ai
    /// is contacted, with no cookies or cache (an ephemeral URLSession in the app).
    public static func modelsRequest(plan: OpenCodePlan, connectionBaseURL: String?, key: String) -> URLRequest? {
        let k = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !k.isEmpty, let url = modelsURL(plan: plan, connectionBaseURL: connectionBaseURL) else { return nil }
        if plan == .provider && connectionBaseURL == nil { return nil }
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        req.httpMethod = "GET"
        req.setValue("Bearer \(k)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        return req
    }

    /// Parse the JSON answer of a model scan. Both OpenCode's inference list
    /// (`{"data": [...]}`) and the Console list (`{providerID: {"models": {...}}}`)
    /// are accepted. Only chat models are returned, sorted by name. For a
    /// provider connection the Console list is filtered to models whose API
    /// base URL is that connection, when one is known.
    public static func parseModels(plan: OpenCodePlan, data: Data, connectionBaseURL: String? = nil) throws
        -> [OpenCodeModel] {
        let root: Any
        do {
            root = try JSONSerialization.jsonObject(with: data)
        } catch {
            throw OpenCodeModelsError.notJSON
        }
        var found: [OpenCodeModel] = []
        var seen = Set<String>()
        func add(_ entry: [String: Any]) {
            guard let model = OpenCodeModel(entry: entry) else { return }
            if plan == .provider, let base = connectionBaseURL, !model.matchesConnection(base) { return }
            if seen.insert(model.id).inserted { found.append(model) }
        }
        if let dict = root as? [String: Any], let rows = dict["data"] as? [[String: Any]] {
            rows.forEach(add)
        } else if let dict = root as? [String: Any] {
            var sawProvider = false
            for value in dict.values {
                guard let provider = value as? [String: Any], let models = provider["models"] as? [String: Any] else {
                    continue
                }
                sawProvider = true
                for value in models.values {
                    if let entry = value as? [String: Any] { add(entry) }
                }
            }
            if !sawProvider { throw OpenCodeModelsError.noModelList }
        } else {
            throw OpenCodeModelsError.noModelList
        }
        return found.sorted {
            let order = $0.name.localizedCaseInsensitiveCompare($1.name)
            return order == .orderedSame ? $0.id < $1.id : order == .orderedAscending
        }
    }
}

public enum OpenCodeModelsState: Equatable, Sendable {
    case idle
    case missingKey
    case scanning
    case loaded
    case failed(String)
}

public enum OpenCodeModelsError: LocalizedError, Equatable {
    case notJSON
    case noModelList

    public var errorDescription: String? {
        switch self {
        case .notJSON: return "OpenCode's model list was not JSON."
        case .noModelList: return "OpenCode's answer did not contain a model list."
        }
    }
}

public struct OpenCodeModel: Equatable, Hashable, Identifiable, Sendable {
    public let id: String
    public let name: String
    public let vision: Bool
    public let tools: Bool
    /// Provider IDs from the Console list that carry this model ID (empty for
    /// the inference lists). Used to filter a provider connection.
    public let connectionBaseURLs: [String]

    public init(id: String, name: String, vision: Bool = false, tools: Bool = false,
                connectionBaseURLs: [String] = []) {
        self.id = id
        self.name = name
        self.vision = vision
        self.tools = tools
        self.connectionBaseURLs = connectionBaseURLs
    }

    init?(entry: [String: Any]) {
        guard let id = entry["id"] as? String, !id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return nil
        }
        let type = entry["type"] as? String
        if let type, type.lowercased() != "chat" { return nil }
        let name = (entry["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? id
        let modalities = entry["modalities"] as? [String: Any]
        let inputs = (modalities?["input"] as? [Any])?.compactMap { ($0 as? String)?.lowercased() } ?? []
        let capabilities = entry["capabilities"] as? [String: Any]
        let tools = ((capabilities?["tools"] as? [String: Any])?["supported"] as? Bool) ?? false
        let api = entry["api"] as? [String: Any] ?? [:]
        let bases = api.values.compactMap { ($0 as? [String: Any])?["base_url"] as? String }
        self.init(id: id, name: name, vision: inputs.contains { $0.hasPrefix("image/") }, tools: tools,
                  connectionBaseURLs: bases)
    }

    public var tags: [String] {
        var out: [String] = []
        if vision { out.append("images") }
        if tools { out.append("tools") }
        return out
    }

    func matchesConnection(_ base: String) -> Bool {
        guard !connectionBaseURLs.isEmpty else { return false }
        return connectionBaseURLs.contains { $0 == base || $0.hasPrefix(base + "/") }
    }
}
