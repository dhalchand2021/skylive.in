import Foundation

/// What the companion says when something goes wrong, in two sizes: a plain
/// line that fits the 40-character overlay label, and the full reason for the
/// answer card. Pure, so every message is testable without a window.
public struct CompanionNotice: Equatable, Sendable {
    /// The overlay label's limit, in characters.
    public static let limit = 40

    /// At most `limit` characters, plain words, never cut mid-word.
    public let short: String
    /// Everything we know, for the answer card.
    public let full: String

    public init(short: String, full: String) {
        self.short = Self.fit(short)
        self.full = full
    }

    /// `text` on one line within `limit` characters: whole words, then "…".
    public static func fit(_ text: String, limit: Int = limit) -> String {
        let one = text.split(whereSeparator: \.isNewline).joined(separator: " ")
            .split(separator: " ", omittingEmptySubsequences: true).joined(separator: " ")
        guard one.count > limit else { return one }
        var out = ""
        for word in one.split(separator: " ") {
            let next = out.isEmpty ? String(word) : out + " " + word
            if next.count > limit - 1 { break }
            out = next
        }
        if out.isEmpty { out = String(one.prefix(limit - 1)) }  // one long word
        while let last = out.last, ",;:-".contains(last) { out.removeLast() }
        return out + "…"
    }

    // MARK: - Errors from the brain (`error` events)

    /// A plain line for an `error` event. Short messages pass as they are;
    /// long ones get a plain summary by code, and the card keeps the message.
    public static func error(code: String, message: String) -> CompanionNotice {
        let msg = message.trimmingCharacters(in: .whitespacesAndNewlines)
        if msg.count <= limit, !msg.isEmpty { return CompanionNotice(short: msg, full: withNextStep(msg, code: code)) }
        let lower = msg.lowercased()
        let short: String
        switch code {
        case "timeout":
            short = L10n.t("notice.error.timeout")
        case "stuck":
            short = L10n.t("notice.error.stuck")
        case "max_turns":
            short = L10n.t("notice.error.max_turns")
        case "unverified":
            short = L10n.t("notice.error.unverified")
        case "instant":
            short = L10n.t("notice.error.instant")
        case "insert":
            short = L10n.t("notice.error.insert")
        case "agent_acting":
            short = L10n.t("notice.error.agent_acting")
        case "acting_lock":
            short = L10n.t("notice.error.acting_lock")
        case "audio", "audio_busy", "audio_empty":
            short = L10n.t("notice.error.audio")
        case "capture_start":
            short = L10n.t("notice.error.capture_start")
        default:
            short = modelProblem(lower)?.short ?? L10n.t("notice.error.generic")
        }
        return CompanionNotice(short: short, full: withNextStep(msg.isEmpty ? short : msg, code: code))
    }

    /// The next step for each model failure, in the words the brain uses
    /// (providers/base.py `next_step`).
    static var keyStep: String { L10n.t("notice.model.key_step") }
    static var quotaStep: String { L10n.t("notice.model.quota_step") }
    static var slowStep: String { L10n.t("notice.model.slow_step") }
    static var networkStep: String { L10n.t("notice.model.network_step") }

    static func modelProblem(_ lower: String) -> (short: String, step: String)? {
        if lower.contains("401") || lower.contains("403") || lower.contains("api key") || lower.contains("unauthorized") {
            return (L10n.t("notice.model.key_short"), keyStep)
        } else if lower.contains("429") || lower.contains("quota") || lower.contains("rate limit") {
            return (L10n.t("notice.model.quota_short"), quotaStep)
        } else if lower.contains("timed out") || lower.contains("took longer") || lower.contains("timeout") {
            return (L10n.t("notice.model.slow_short"), slowStep)
        } else if lower.contains("connect") || lower.contains("network") || lower.contains("offline") {
            return (L10n.t("notice.model.network_short"), networkStep)
        }
        return nil
    }

    /// The card says what to do next for a model failure, unless the brain
    /// already did (it leads its message with the step).
    static func withNextStep(_ full: String, code: String) -> String {
        let named = ["timeout", "stuck", "max_turns", "unverified", "instant", "insert", "agent_acting", "acting_lock",
                     "audio", "audio_busy", "audio_empty", "capture_start"]
        guard !named.contains(code), let step = modelProblem(full.lowercased())?.step else { return full }
        let known = [keyStep, quotaStep, slowStep, networkStep, "Re-enter the key", "Wait a minute",
                     "Try again in a minute", "Check your connection"]
        if known.contains(where: { full.contains($0) }) { return full }
        return full + (full.hasSuffix(".") ? " " : ". ") + step
    }

    // MARK: - The connection to the brain

    /// Lost the connection; Freefall is trying again by itself.
    public static func reconnecting(reason: String, attempt: Int, of total: Int) -> CompanionNotice {
        let why = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        let reasonPart = why.isEmpty ? "" : L10n.f("notice.reconnecting.reason_paren", why)
        return CompanionNotice(
            short: L10n.t("notice.reconnecting.short"),
            full: L10n.f("notice.reconnecting.full", reasonPart, attempt, total))
    }

    /// Back after a lost connection.
    public static var reconnected: CompanionNotice {
        CompanionNotice(
            short: L10n.t("notice.reconnected.short"),
            full: L10n.t("notice.reconnected.full"))
    }

    /// Every try failed: the user decides what next.
    public static func gaveUp(reason: String, tries: Int) -> CompanionNotice {
        let why = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        let reasonPart = why.isEmpty ? "" : L10n.f("notice.reconnecting.reason_paren", why)
        return CompanionNotice(
            short: L10n.t("notice.gave_up.short"),
            full: L10n.f("notice.gave_up.full", tries, reasonPart))
    }

    // MARK: - Live

    /// Live was refused because the voice stays on this Mac. Names what keeps
    /// Live off: the speech `model` picked, the "Voice stays on this Mac"
    /// switch (`whisperServer`), or, with neither set in the app, the
    /// connected brain's own choice. Both settings are named when both are
    /// on: changing only one would leave Live refused. What to do comes
    /// first, because the bubble cuts long text. For a setting it never says
    /// the voice stays here: a brain someone else started can ignore it.
    public static func liveRefused(model: LocalSpeechModel?, whisperServer: Bool) -> CompanionNotice {
        let why = L10n.t("notice.live_refused.why")
        if let model {
            return CompanionNotice(
                short: L10n.f("notice.live_refused.model_short", model.name),
                full: (whisperServer
                    ? L10n.t("notice.live_refused.model_and_whisper")
                    : L10n.f("notice.live_refused.model_only", model.name)) + why)
        }
        if whisperServer {
            return CompanionNotice(
                short: L10n.t("notice.live_refused.whisper_short"),
                full: L10n.t("notice.live_refused.whisper_full") + why)
        }
        return CompanionNotice(
            short: L10n.t("notice.live_refused.brain_short"),
            full: L10n.t("notice.live_refused.brain_full"))
    }
}

/// When to try the brain again after the connection drops: a few quick tries
/// that back off, then stop and say so. Pure, so the schedule is testable.
public struct ReconnectPolicy: Equatable, Sendable {
    public let delays: [Double]

    public init(delays: [Double] = [0.5, 1, 2, 4, 8]) { self.delays = delays }

    public var tries: Int { delays.count }

    /// Seconds before try `attempt` (1-based), or nil when every try is used.
    public func delay(before attempt: Int) -> Double? {
        attempt >= 1 && attempt <= delays.count ? delays[attempt - 1] : nil
    }
}
