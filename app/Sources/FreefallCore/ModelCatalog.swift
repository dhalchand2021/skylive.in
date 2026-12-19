import Foundation

/// Selectable model metadata used by Settings, Onboarding, and offline catalogue tests.
public struct ModelOption: Identifiable, Equatable, Hashable, Sendable {
    public let id: String
    public let name: String
    public let supportsVision: Bool
    public let contextLength: Int?
    public let promptPerMillion: Double?
    public let created: Int?

    public init(
        id: String,
        name: String,
        supportsVision: Bool = true,
        contextLength: Int? = nil,
        promptPerMillion: Double? = nil,
        created: Int? = nil
    ) {
        self.id = id
        self.name = name
        self.supportsVision = supportsVision
        self.contextLength = contextLength
        self.promptPerMillion = promptPerMillion
        self.created = created
    }

    public var isBatchVariant: Bool { id.hasSuffix(":batch") }
    public var displayName: String { name.isEmpty ? id : name }

    public var subtitle: String {
        var parts: [String] = []
        if let ctx = contextLength, ctx > 0 {
            if ctx >= 1_000_000 {
                parts.append("\(ctx / 1_000_000)M ctx")
            } else if ctx >= 1_000 {
                parts.append("\(ctx / 1_000)k ctx")
            } else {
                parts.append("\(ctx) ctx")
            }
        }
        if let price = promptPerMillion, price >= 0 {
            if price == 0 {
                parts.append("Free")
            } else {
                parts.append(String(format: "$%.2f/M", locale: Locale(identifier: "en_US_POSIX"), price))
            }
        }
        return parts.joined(separator: " · ")
    }
}

/// Parses, filters, and provides presets for OpenRouter and first-party providers.
public enum ModelCatalog {
    public static let openRouterEndpoint = URL(string: "https://openrouter.ai/api/v1/models")!

    private struct WireList: Decodable {
        let data: [WireModel]
    }

    private struct WireModel: Decodable {
        let id: String
        let name: String?
        let created: Int?
        let contextLength: Int?
        let architecture: WireArchitecture?
        let pricing: WirePricing?

        enum CodingKeys: String, CodingKey {
            case id, name, created, architecture, pricing
            case contextLength = "context_length"
        }
    }

    private struct WireArchitecture: Decodable {
        let modality: String?
        let inputModalities: [String]?

        enum CodingKeys: String, CodingKey {
            case modality
            case inputModalities = "input_modalities"
        }
    }

    private struct WirePricing: Decodable {
        let prompt: String?

        enum CodingKeys: String, CodingKey { case prompt }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            if let s = try? c.decode(String.self, forKey: .prompt) {
                prompt = s
            } else if let n = try? c.decode(Double.self, forKey: .prompt) {
                prompt = String(n)
            } else {
                prompt = nil
            }
        }
    }

    public static func parseOpenRouterJSON(_ data: Data) throws -> [ModelOption] {
        let list = try JSONDecoder().decode(WireList.self, from: data)
        var seen = Set<String>()
        var options: [ModelOption] = []
        options.reserveCapacity(list.data.count)

        for item in list.data {
            let id = item.id.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !id.isEmpty, seen.insert(id).inserted else { continue }
            let name = (item.name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let inputs = item.architecture?.inputModalities ?? []
            let modality = item.architecture?.modality?.lowercased() ?? ""
            let supportsVision = inputs.contains { $0.caseInsensitiveCompare("image") == .orderedSame }
                || modality.contains("image")
            let promptPerMillion: Double?
            if let raw = item.pricing?.prompt, let perToken = Double(raw), perToken >= 0 {
                promptPerMillion = perToken * 1_000_000
            } else {
                promptPerMillion = nil
            }
            options.append(ModelOption(
                id: id,
                name: name,
                supportsVision: supportsVision,
                contextLength: item.contextLength,
                promptPerMillion: promptPerMillion,
                created: item.created
            ))
        }

        return options.sorted { lhs, rhs in
            if lhs.isBatchVariant != rhs.isBatchVariant {
                return !lhs.isBatchVariant
            }
            let lc = lhs.created ?? 0
            let rc = rhs.created ?? 0
            if lc != rc {
                return lc > rc
            }
            return lhs.id.localizedCaseInsensitiveCompare(rhs.id) == .orderedAscending
        }
    }

    public static func filter(_ models: [ModelOption], query: String, visionOnly: Bool) -> [ModelOption] {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let tokens = trimmed.split(whereSeparator: \.isWhitespace).map(String.init)
        let wantsBatch = tokens.contains { $0.contains("batch") }

        let base = models.filter { m in
            (!visionOnly || m.supportsVision) && (wantsBatch || !m.isBatchVariant)
        }
        guard !tokens.isEmpty else { return base }

        let ranked: [(rank: Int, index: Int, model: ModelOption)] = base.enumerated().compactMap { idx, m in
            let idLower = m.id.lowercased()
            let nameLower = m.name.lowercased()
            guard tokens.allSatisfy({ tok in idLower.contains(tok) || nameLower.contains(tok) }) else {
                return nil
            }
            let rank: Int
            if idLower == trimmed {
                rank = 0
            } else if idLower.hasPrefix(trimmed) {
                rank = 1
            } else if nameLower.hasPrefix(trimmed) {
                rank = 2
            } else {
                rank = 3
            }
            return (rank, idx, m)
        }

        return ranked.sorted { lhs, rhs in
            if lhs.rank != rhs.rank { return lhs.rank < rhs.rank }
            return lhs.index < rhs.index
        }.map(\.model)
    }

    public static func curatedPresets(for providerName: String) -> [ModelOption] {
        switch providerName.lowercased() {
        case "openrouter":
            return [
                ModelOption(id: "google/gemini-helium", name: "Google: Gemini Helium"),
                ModelOption(id: "google/gemini-3.1-flash-lite", name: "Google: Gemini 3.1 Flash Lite"),
                ModelOption(id: "google/gemini-4-hydrogen", name: "Google: Gemini 4 Hydrogen"),
                ModelOption(id: "google/gemini-4-neon", name: "Google: Gemini 4 Neon"),
                ModelOption(id: "google/gemini-4-carbon", name: "Google: Gemini 4 Carbon"),
                ModelOption(id: "google/gemini-3.8-flash", name: "Google: Gemini 3.8 Flash"),
                ModelOption(id: "deepseek/deepseek-v4.1-flash-1214", name: "DeepSeek: DeepSeek V4.1 Flash 1214"),
                ModelOption(id: "openai/gpt-6.3-astra", name: "OpenAI: GPT-6.3 Astra"),
                ModelOption(id: "google/gemini-nano-banana-3", name: "Google: Nano Banana 3"),
            ]
        case "openai":
            return [
                ModelOption(id: "gpt-6-luna", name: "GPT-6 Luna"),
                ModelOption(id: "gpt-5.4", name: "GPT-5.4"),
                ModelOption(id: "gpt-4o", name: "GPT-4o"),
            ]
        case "anthropic":
            return [
                ModelOption(id: "claude-haiku-5-5", name: "Claude Haiku 5.5"),
                ModelOption(id: "claude-sonnet-4-6", name: "Claude Sonnet 4.6"),
                ModelOption(id: "claude-opus-4-6", name: "Claude Opus 4.6"),
            ]
        case "gemini":
            return [
                ModelOption(id: "gemini-helium", name: "Gemini Helium — fast, replaces Hydrogen"),
                ModelOption(id: "gemini-3.8-flash", name: "Gemini 3.8 Flash"),
                ModelOption(id: "gemini-4-hydrogen", name: "Gemini 4 Hydrogen"),
                ModelOption(id: "gemini-4-neon", name: "Gemini 4 Neon"),
                ModelOption(id: "gemini-4-carbon", name: "Gemini 4 Carbon"),
                ModelOption(id: "gemini-4-argon", name: "Gemini 4 Argon"),
                ModelOption(id: "gemini-3.5-flash-lite", name: "Gemini 3.5 Flash Lite"),
                ModelOption(id: "gemini-3.1-flash-lite", name: "Gemini 3.1 Flash Lite"),
                ModelOption(id: "gemini-2.5-flash", name: "Gemini 2.5 Flash"),
                ModelOption(id: "gemini-2.5-pro", name: "Gemini 2.5 Pro"),
            ]
        case "gemini computer use":
            return [
                ModelOption(id: "gemini-4-neon", name: "Gemini 4 Neon"),
                ModelOption(id: "gemini-4-hydrogen", name: "Gemini 4 Hydrogen"),
            ]
        case "local":
            return [
                ModelOption(id: "qwen2.5vl:7b", name: "Qwen 2.5 VL 7B"),
                ModelOption(id: "qwen2.5vl:32b", name: "Qwen 2.5 VL 32B"),
                ModelOption(id: "llama3.2-vision:11b", name: "Llama 3.2 Vision 11B"),
            ]
        case "chatgpt plan":
            return [
                ModelOption(id: "default", name: "Default (Codex CLI plan)"),
            ]
        case "antigravity":
            return [
                ModelOption(id: "gemini-4-hydrogen-low", name: "Gemini 4 Hydrogen (Low)"),
                ModelOption(id: "gemini-helium", name: "Gemini Helium"),
                ModelOption(id: "gemini-helium-low", name: "Gemini Helium (Low)"),
                ModelOption(id: "gemini-helium-medium", name: "Gemini Helium (Medium)"),
                ModelOption(id: "gemini-4-hydrogen-medium", name: "Gemini 4 Hydrogen (Medium)"),
                ModelOption(id: "gemini-4-neon-medium", name: "Gemini 4 Neon (Medium)"),
                ModelOption(id: "gemini-4-neon-high", name: "Gemini 4 Neon (High)"),
                ModelOption(id: "gemini-4-carbon-medium", name: "Gemini 4 Carbon (Medium)"),
                ModelOption(id: "gemini-4-argon-medium", name: "Gemini 4 Argon (Medium)"),
                ModelOption(id: "gemini-3.8-flash-medium", name: "Gemini 3.8 Flash (Medium)"),
            ]
        default:
            let fallback = BrainLaunch.provider(named: providerName).defaultModel
            return [ModelOption(id: fallback, name: fallback)]
        }
    }
}
