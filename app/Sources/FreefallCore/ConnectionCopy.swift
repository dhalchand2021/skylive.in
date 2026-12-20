import Foundation

/// Translates raw technical connection and startup errors into calm,
/// plain-English copy without jargon, URLs, environment variable names, or
/// shell commands.
public enum ConnectionCopy {
    public enum ActionHint: Equatable, Sendable {
        case retry
        case openInputMonitoring
        case openSettings
        case openModels
    }

    public static func plain(rawError: String) -> (title: String, detail: String, action: ActionHint) {
        let lower = rawError.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

        if lower.contains("drive requires input monitoring") || lower.contains("input monitoring") {
            return (
                title: "Input Monitoring needed",
                detail: "Allow Freefall in System Settings under Privacy & Security, then Input Monitoring.",
                action: .openInputMonitoring
            )
        }

        if (lower.contains("port") && (lower.contains("is taken") || lower.contains("in use")))
            || lower.contains("already in use")
            || lower.contains("address already in use")
            || lower.contains("errno 48")
            || lower.contains("eaddrinuse") {
            return (
                title: "Local port is busy",
                detail: "Another app is using Freefall's local port.",
                action: .openSettings
            )
        }

        if lower.contains("invalid url")
            || lower.contains("unsupported url")
            || lower.contains("invalid service address")
            || lower.contains("invalid brain url") {
            return (
                title: "Invalid service address",
                detail: "Check the local service address in Settings.",
                action: .openSettings
            )
        }

        if lower.contains("is not installed")
            || lower.contains("isn't installed")
            || lower.contains("not installed")
            || lower.contains("cli not found")
            || lower.contains("command not found") {
            return (
                title: "CLI not installed",
                detail: "Install this coding harness or pick another model in Settings under Models.",
                action: .openModels
            )
        }

        if lower.contains("api key")
            || lower.contains("api_key")
            || lower.contains("missing key")
            || lower.contains("no key")
            || lower.contains("http 401")
            || lower.contains("unauthorized")
            || lower.contains("needs openrouter")
            || lower.contains("needs openai")
            || lower.contains("needs anthropic")
            || lower.contains("needs gemini") {
            return (
                title: "API key needed",
                detail: "Add or update your key in Settings under Models.",
                action: .openModels
            )
        }

        if lower.contains("closed (1006)")
            || lower.contains("send failed")
            || lower.contains("ping failed")
            || lower.contains("could not connect")
            || lower.contains("connection refused")
            || lower.contains("connection reset")
            || lower.contains("connection lost")
            || lower.contains("disconnected") {
            return (
                title: "Connection dropped",
                detail: "Freefall lost its local connection.",
                action: .retry
            )
        }

        return (
            title: "Freefall couldn't connect",
            detail: "Try connecting again, or view technical details.",
            action: .retry
        )
    }
}
