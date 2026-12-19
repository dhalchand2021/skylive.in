import Foundation

/// "Use my Antigravity plan": the brain plans through the `agy` CLI the user
/// installed and signed in with (`agy login`). Pure logic here, so it is
/// testable: the provider name, explainer, sign-in command, and status
/// classification.
///
/// Freefall never installs or downloads `agy`, and never opens its credential
/// files: it only runs the CLI.
public enum AntigravityPlan {
    /// The name in the provider list (`BrainLaunch.providers`) and in UserDefaults.
    public static let providerName = "Antigravity"

    /// The one line shown next to the option.
    public static let explainer =
        "Plans with your Google / Antigravity plan through the agy CLI you signed in with. No API key; Freefall only runs the CLI and never reads your Antigravity sign-in."

    /// Arguments to start an interactive sign-in in Terminal.
    public static let signInArguments = ["login"]

    /// `agy login --status` -> `AgentAccount`. The raw output is never kept.
    public static func classify(exitCode: Int32, output: String) -> AgentAccount {
        let t = output.lowercased()
        if exitCode != 0 || t.contains("not logged in") || t.contains("not signed in") || t.contains("logged out") {
            return .signedOut
        }
        return .signedIn
    }
}
