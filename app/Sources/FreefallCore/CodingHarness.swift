import Foundation

/// A CLI coding harness that Freefall can detect, describe, and (when direct
/// routing is permitted) offer as a subscription provider — even if the binary
/// is not installed on this Mac.
public struct CodingHarness: Equatable, Hashable, Identifiable, Sendable {
    public let id: String
    public let displayName: String
    public let accountName: String
    public let providerName: String
    public let vendor: String
    public let binary: String
    public let explicitEnvVar: String?
    public let statusArguments: [String]
    public let loginArguments: [String]
    public let defaultModel: String
    public let models: [ModelOption]
    public let company: String?
    public let installHint: String
    public let keyHint: String
    public let cardLine: String
    public let buttonTitle: String
    public let explainer: String
    public let supportsDirectRouting: Bool
    public let verifiesSignIn: Bool

    public init(
        id: String,
        displayName: String,
        accountName: String,
        providerName: String,
        vendor: String,
        binary: String,
        explicitEnvVar: String?,
        statusArguments: [String],
        loginArguments: [String],
        defaultModel: String,
        models: [ModelOption],
        company: String?,
        installHint: String,
        keyHint: String,
        cardLine: String,
        buttonTitle: String,
        explainer: String,
        supportsDirectRouting: Bool,
        verifiesSignIn: Bool = true
    ) {
        self.id = id
        self.displayName = displayName
        self.accountName = accountName
        self.providerName = providerName
        self.vendor = vendor
        self.binary = binary
        self.explicitEnvVar = explicitEnvVar
        self.statusArguments = statusArguments
        self.loginArguments = loginArguments
        self.defaultModel = defaultModel
        self.models = models
        self.company = company
        self.installHint = installHint
        self.keyHint = keyHint
        self.cardLine = cardLine
        self.buttonTitle = buttonTitle
        self.explainer = explainer
        self.supportsDirectRouting = supportsDirectRouting
        self.verifiesSignIn = verifiesSignIn
    }

    public static let antigravity = CodingHarness(
        id: "antigravity",
        displayName: "Antigravity",
        accountName: "Antigravity",
        providerName: "Antigravity",
        vendor: "antigravity",
        binary: "agy",
        explicitEnvVar: "FREEFALL_AGY_BIN",
        statusArguments: ["login", "--status"],
        loginArguments: ["login"],
        defaultModel: "gemini-helium-low",
        models: [
            ModelOption(id: "gemini-helium-low", name: "Gemini Helium (Low)"),
            ModelOption(id: "gemini-helium-medium", name: "Gemini Helium (Medium)"),
            ModelOption(id: "gemini-helium-high", name: "Gemini Helium (High)"),
            ModelOption(id: "gemini-helium-xhigh", name: "Gemini Helium (Extra High)"),
            ModelOption(id: "gemini-4-neon-medium", name: "Gemini 4 Neon (Medium)"),
            ModelOption(id: "gemini-4-neon-high", name: "Gemini 4 Neon (High)"),
            ModelOption(id: "gemini-4-carbon-medium", name: "Gemini 4 Carbon (Medium)"),
            ModelOption(id: "gemini-4-hydrogen-low", name: "Gemini 4 Hydrogen (Low)"),
        ],
        company: "Google",
        installHint: "Install the Antigravity CLI (agy), then run agy login",
        keyHint: "Uses your Antigravity CLI (agy login), no API key",
        cardLine: "Your Google / Antigravity plan through the agy CLI. No API key.",
        buttonTitle: "Use Antigravity",
        explainer: "Plans with your Google / Antigravity plan through the agy CLI you signed in with. No API key; Freefall only runs the CLI and never reads your Antigravity sign-in.",
        supportsDirectRouting: true,
        verifiesSignIn: true
    )

    public static let codex = CodingHarness(
        id: "codex",
        displayName: "ChatGPT plan",
        accountName: "ChatGPT",
        providerName: "ChatGPT plan",
        vendor: "chatgpt",
        binary: "codex",
        explicitEnvVar: "FREEFALL_CODEX_BIN",
        statusArguments: ["login", "status"],
        loginArguments: ["login"],
        defaultModel: "default",
        models: [
            ModelOption(id: "default", name: "Default (Codex CLI plan)"),
        ],
        company: "OpenAI",
        installHint: "npm install -g @openai/codex && codex login",
        keyHint: "Uses your own Codex CLI (codex login), no API key",
        cardLine: "Your ChatGPT plan through the Codex CLI. No API key.",
        buttonTitle: "Use ChatGPT",
        explainer: "Plans with your ChatGPT plan through the Codex CLI you signed in with. No API key; Freefall only runs the CLI and never reads your Codex sign-in.",
        supportsDirectRouting: true,
        verifiesSignIn: true
    )

    public static let geminiCLI = CodingHarness(
        id: "gemini-cli",
        displayName: "Gemini CLI",
        accountName: "Gemini CLI",
        providerName: "Gemini CLI",
        vendor: "gemini-cli",
        binary: "gemini",
        explicitEnvVar: "FREEFALL_GEMINI_CLI_BIN",
        statusArguments: ["--version"],
        loginArguments: [],
        defaultModel: "gemini-helium",
        models: [
            ModelOption(id: "gemini-helium", name: "Gemini Helium"),
            ModelOption(id: "gemini-4-neon", name: "Gemini 4 Neon"),
            ModelOption(id: "gemini-4-hydrogen", name: "Gemini 4 Hydrogen"),
            ModelOption(id: "gemini-2.5-pro", name: "Gemini 2.5 Pro"),
            ModelOption(id: "gemini-2.5-flash", name: "Gemini 2.5 Flash"),
        ],
        company: "Google",
        installHint: "npm install -g @google/gemini-cli",
        keyHint: "Uses your Gemini CLI (gemini), no API key",
        cardLine: "Your Google plan through the Gemini CLI. No API key.",
        buttonTitle: "Use Gemini CLI",
        explainer: "Plans through the Gemini CLI you installed and signed in with. No API key; Freefall only runs the CLI and never reads its sign-in files.",
        supportsDirectRouting: true,
        verifiesSignIn: false
    )

    public static let opencode = CodingHarness(
        id: "opencode",
        displayName: "OpenCode",
        accountName: "OpenCode",
        providerName: "OpenCode",
        vendor: "opencode",
        binary: "opencode",
        explicitEnvVar: "FREEFALL_OPENCODE_BIN",
        statusArguments: ["--version"],
        loginArguments: ["auth", "login"],
        defaultModel: "default",
        models: [
            ModelOption(id: "default", name: "Default (OpenCode configured model)"),
        ],
        company: "your OpenCode provider",
        installHint: "curl -fsSL https://opencode.ai/install | bash",
        keyHint: "Uses your OpenCode CLI (opencode auth login), no API key",
        cardLine: "Your configured models through the OpenCode CLI. No API key.",
        buttonTitle: "Use OpenCode",
        explainer: "Plans through the OpenCode CLI using the provider you configured there. No API key stored in Freefall.",
        supportsDirectRouting: true,
        verifiesSignIn: false
    )

    // Anthropic's terms do not let other apps route requests through a
    // Claude Free, Pro, Max or Ultra plan, so a signed-in Claude Code
    // leads to the Anthropic API key instead (docs/onboarding.md).
    public static let claude = CodingHarness(
        id: "claude",
        displayName: "Claude Code",
        accountName: "Claude",
        providerName: "Anthropic",
        vendor: "anthropic",
        binary: "claude",
        explicitEnvVar: nil,
        statusArguments: ["auth", "status"],
        loginArguments: ["auth", "login"],
        defaultModel: "claude-haiku-5-5",
        models: [
            ModelOption(id: "claude-haiku-5-5", name: "Claude Haiku 5.5"),
            ModelOption(id: "claude-sonnet-4-6", name: "Claude Sonnet 4.6"),
            ModelOption(id: "claude-opus-4-6", name: "Claude Opus 4.6"),
        ],
        company: "Anthropic",
        installHint: "npm install -g @anthropic-ai/claude-code",
        keyHint: "console.anthropic.com/settings/keys",
        cardLine: "Anthropic lets only its own apps use a Claude plan. Add an Anthropic API key instead.",
        buttonTitle: "Add Anthropic key",
        explainer: "Anthropic lets only its own apps use a Claude plan. Add an Anthropic API key instead.",
        supportsDirectRouting: false,
        verifiesSignIn: true
    )

    public static let all: [CodingHarness] = [
        .antigravity,
        .codex,
        .geminiCLI,
        .opencode,
        .claude,
    ]

    public static func byID(_ id: String) -> CodingHarness? {
        let needle = id.lowercased()
        return all.first { $0.id.lowercased() == needle }
    }

    public static func byVendor(_ vendor: String) -> CodingHarness? {
        let needle = vendor.lowercased()
        return all.first { $0.vendor.lowercased() == needle }
    }

    public static func byProviderName(_ name: String) -> CodingHarness? {
        let needle = name.lowercased()
        return all.first { $0.supportsDirectRouting && $0.providerName.lowercased() == needle }
    }
}
