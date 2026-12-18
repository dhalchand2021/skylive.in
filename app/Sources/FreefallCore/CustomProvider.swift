import Foundation

/// The app's single custom provider slot: any service that speaks the OpenAI
/// Chat Completions API (Groq, Together, Mistral, a gateway, LM Studio, vLLM,
/// ...). The brain spec is `custom:<model>`; the app passes the base URL as
/// FREEFALL_CUSTOM_BASE_URL and the key (from the login Keychain, account
/// CUSTOM_API_KEY) as CUSTOM_API_KEY, only to the brain it starts.
public struct CustomProvider: Codable, Equatable, Sendable {
    /// Shown in Freefall and in the disclosure ("Groq (api.groq.com)").
    public var name: String
    /// Normalized OpenAI-compatible base URL, e.g. https://api.groq.com/openai/v1.
    public var baseURL: String
    /// The model a newly picked custom provider starts on.
    public var defaultModel: String

    /// Brain vendor prefix and env/Keychain account. Kept in step with
    /// src/freefall/config.py (`custom_key_env("custom")`).
    public static let vendor = "custom"
    public static let keyAccount = "CUSTOM_API_KEY"
    public static let baseURLEnvVar = "FREEFALL_CUSTOM_BASE_URL"
    public static let defaultName = "Custom"
    public static let defaultsKey = "customProvider"

    public init(name: String = "", baseURL: String, defaultModel: String) {
        self.name = name
        self.baseURL = baseURL
        self.defaultModel = defaultModel
    }

    /// The name the UI and UserDefaults use ("Custom" when left blank). A
    /// saved slot whose label later becomes a built-in provider (a newer
    /// release adds "Doubao") is renamed "Doubao (custom)" so it never shadows
    /// the built-in in lookups, pickers, the Keychain account or disclosure.
    public var displayName: String {
        let t = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let candidate = t.isEmpty ? Self.defaultName : t
        return Self.collidesWithBuiltin(candidate) ? Self.migratedName(candidate) : candidate
    }

    static func collidesWithBuiltin(_ name: String) -> Bool {
        BrainLaunch.providers.contains { $0.name.caseInsensitiveCompare(name) == .orderedSame }
    }

    static func migratedName(_ candidate: String) -> String {
        func fitted(_ suffix: String) -> String {
            let stem = candidate.count + suffix.count <= 40
                ? candidate : String(candidate.prefix(max(0, 40 - suffix.count))).trimmingCharacters(in: .whitespaces)
            return stem + suffix
        }
        var unique = fitted(" (custom)")
        var n = 2
        while collidesWithBuiltin(unique) {
            unique = fitted(" (custom \(n))")
            n += 1
        }
        return unique
    }

    public var host: String? {
        URL(string: baseURL)?.host?.lowercased()
    }

    /// A server on this Mac needs no key (like Ollama/LM Studio/vLLM).
    public var isLoopback: Bool {
        host.map(Disclosure.isLoopback) ?? false
    }

    /// The provider entry the pickers and BrainLaunch see.
    public var provider: BrainLaunch.Provider {
        BrainLaunch.Provider(name: displayName, vendor: Self.vendor, keyAccount: Self.keyAccount,
                             defaultModel: defaultModel,
                             keyHint: "\(displayName)'s API key, from its developer dashboard",
                             baseURL: baseURL)
    }

    // MARK: - Validation and storage

    /// Trim, drop trailing slashes and a pasted `/chat/completions` suffix, so
    /// the brain's `base + "/chat/completions"` and the key check's
    /// `base + "/models"` land on the right paths.
    public static func normalizeBaseURL(_ raw: String) -> String {
        var url = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while url.hasSuffix("/") { url.removeLast() }
        let suffix = "/chat/completions"
        if url.lowercased().hasSuffix(suffix) {
            url.removeLast(suffix.count)
            while url.hasSuffix("/") { url.removeLast() }
        }
        return url
    }

    /// Plain-words problem with the form fields, nil when it can be saved.
    /// Enforces the brain's own URL rules (`check_base_url`): http/https, a
    /// host, no credentials, and cleartext http only to this Mac unless the
    /// user allowed it with FREEFALL_ALLOW_CLEARTEXT_BASE_URL=1.
    public static func problem(name: String, baseURL: String, model: String,
                               allowCleartext: Bool = false) -> String? {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if n.count > 40 { return "Name must be 40 characters or fewer." }
        let display = n.isEmpty ? defaultName : n
        if collidesWithBuiltin(display) {
            return "\(display) is a built-in provider. Pick another name."
        }
        let base = normalizeBaseURL(baseURL)
        if base.isEmpty { return "Enter the provider's base URL, for example https://api.example.com/v1." }
        guard let c = URLComponents(string: base), let scheme = c.scheme?.lowercased(),
              let host = c.host, !host.isEmpty, c.user == nil, c.password == nil,
              !(c.percentEncodedHost ?? "").contains("@"), c.query == nil, c.fragment == nil else {
            return "Enter a valid http:// or https:// base URL without credentials, a query or a fragment."
        }
        guard ["http", "https"].contains(scheme) else {
            return "The base URL must start with https:// (or http:// for a server on this Mac)."
        }
        if !KeyCheck.brainAllows(baseURL: base, allowCleartext: allowCleartext) {
            return "http:// to another machine would send your screen and key unencrypted. Use https://, or a local address."
        }
        if model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return "Enter a model id, for example llama-3.3-70b-versatile."
        }
        return nil
    }

    /// The validated, normalized value. Call `problem` first to show why.
    public static func validated(name: String, baseURL: String, model: String,
                                 allowCleartext: Bool = false) -> CustomProvider? {
        guard problem(name: name, baseURL: baseURL, model: model, allowCleartext: allowCleartext) == nil else {
            return nil
        }
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let m = model.trimmingCharacters(in: .whitespacesAndNewlines)
        return CustomProvider(name: n, baseURL: normalizeBaseURL(baseURL), defaultModel: m)
    }

    /// The saved slot, nil when none is configured. A legacy label that now
    /// collides with a built-in provider is renamed in place (and saved), so
    /// the built-in selection and its key/recipient win after an upgrade.
    public static func load(from defaults: UserDefaults) -> CustomProvider? {
        loadMigrating(from: defaults).provider
    }

    /// Like `load`, and also returns the old label when a collision was
    /// migrated, so the app can tell that a saved provider selection named
    /// that old custom slot rather than the newly built-in provider.
    public static func loadMigrating(from defaults: UserDefaults)
        -> (provider: CustomProvider?, migratedFrom: String?) {
        guard let data = defaults.data(forKey: defaultsKey),
              var cp = try? JSONDecoder().decode(CustomProvider.self, from: data) else { return (nil, nil) }
        let raw = cp.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let candidate = raw.isEmpty ? defaultName : raw
        let resolved = cp.displayName
        if resolved != candidate {
            cp.name = resolved
            cp.save(to: defaults)
            return (cp, candidate)
        }
        return (cp, nil)
    }

    public func save(to defaults: UserDefaults) {
        if let data = try? JSONEncoder().encode(self) { defaults.set(data, forKey: Self.defaultsKey) }
    }

    public static func clear(from defaults: UserDefaults) {
        defaults.removeObject(forKey: defaultsKey)
    }
}
