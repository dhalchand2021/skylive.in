import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// Subscription CLI accounts (`Antigravity` via `agy` and `ChatGPT plan` via
/// `codex`) for Onboarding and Settings > Models.
extension AppState {
    var useAntigravityPlan: Bool { provider == AntigravityPlan.providerName }

    /// Switch to a subscription provider (`Antigravity` or `ChatGPT plan`)
    /// without touching any API keys saved in the Keychain.
    func useSubscriptionProvider(_ name: String) {
        if provider != ChatGPTPlan.providerName && provider != AntigravityPlan.providerName {
            defaults.set(provider, forKey: "providerBeforeChatGPT")
            defaults.set(model, forKey: "modelBeforeChatGPT")
        }
        provider = name
        model = BrainLaunch.provider(named: name).defaultModel
        brainSettingsChanged()
    }

    static func chatGPTStatus(from account: AgentAccount?) -> ChatGPTPlan.SignIn {
        switch account {
        case .signedIn: return .chatgpt
        case .apiKeyOnly: return .apiKey
        case .signedOut: return .signedOut
        case .missing: return .missing
        case .checking, .unknown, .timedOut, nil: return .unknown
        }
    }

    private static func nvmBins(home: String) -> [String] {
        (try? FileManager.default.contentsOfDirectory(atPath: home + "/.nvm/versions/node"))?
            .map { "\(home)/.nvm/versions/node/\($0)/bin" } ?? []
    }

    /// Probe installed agent CLIs (`codex`, `agy`) off the main thread.
    /// Freefall only runs each CLI's status command and discards raw output.
    func checkAgentAccounts() {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        for cli in [AgentCLI.codex, .antigravity] where agentAccounts[cli] == nil {
            agentAccounts[cli] = .checking
        }
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let nvm = Self.nvmBins(home: home)
            let found = AgentAccounts.detect([.codex, .antigravity], env: env, home: home, nvmBins: nvm)
            DispatchQueue.main.async {
                guard let self else { return }
                self.agentAccounts = found
                self.chatgptSignIn = Self.chatGPTStatus(from: found[.codex])
            }
        }
    }

    /// Launch the interactive `agy login` flow in Terminal so the user can see
    /// and finish the browser sign-in, then re-check account status.
    func signInToAntigravity() {
        guard !antigravitySigningIn else { return }
        antigravitySigningIn = true
        cliLoginError = nil
        runCLILogin(.antigravity, arguments: AntigravityPlan.signInArguments) { [weak self] in
            self?.antigravitySigningIn = false
            self?.checkAgentAccounts()
        }
    }

    /// Launch the interactive `codex login` flow in Terminal so the user can
    /// see and finish the browser sign-in, then re-check account status.
    func signInToChatGPT() {
        guard !chatgptSigningIn else { return }
        chatgptSigningIn = true
        cliLoginError = nil
        runCLILogin(.codex, arguments: ["login"]) { [weak self] in
            self?.chatgptSigningIn = false
            self?.checkAgentAccounts()
        }
    }

    private static func shellQuoted(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    private static func appleScriptQuoted(_ value: String) -> String {
        "\"" + value
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"") + "\""
    }

    /// Opens Terminal running the CLI's interactive login. Never binds the
    /// child to null devices: the sign-in window is the point.
    private func runCLILogin(_ cli: AgentCLI, arguments: [String], completion: @escaping () -> Void) {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let nvm = Self.nvmBins(home: home)
            let explicit = cli.explicitVariable.flatMap { env[$0] }
            guard let exe = AgentAccounts.find(cli, path: env["PATH"], home: home, explicit: explicit,
                                               nvmBins: nvm, isTrusted: { ChatGPTPlan.trustedExecutable($0) }) else {
                let name = cli == .antigravity ? "Antigravity CLI (agy)" : "Codex CLI (codex)"
                let message = "\(name) isn't installed. Install it, then try signing in again."
                DispatchQueue.main.async {
                    self?.cliLoginError = message
                    completion()
                }
                return
            }

            let sentinel = FileManager.default.temporaryDirectory
                .appendingPathComponent("freefall-login-\(UUID().uuidString).done")
            try? FileManager.default.removeItem(at: sentinel)
            let args = arguments.map(Self.shellQuoted).joined(separator: " ")
            let shell = "cd \(Self.shellQuoted(home)) && \(Self.shellQuoted(exe)) \(args); "
                + "printf '%s' \"$?\" > \(Self.shellQuoted(sentinel.path))"
            let script = "tell application \"Terminal\"\nactivate\ndo script \(Self.appleScriptQuoted(shell))\nend tell"

            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
            p.arguments = ["-e", script]
            let errPipe = Pipe()
            p.standardError = errPipe
            p.standardOutput = Pipe()
            do {
                try p.run()
                p.waitUntilExit()
            } catch {
                let message = "Could not open Terminal to sign in. Open Terminal and run \(cli.binary) login."
                DispatchQueue.main.async {
                    self?.cliLoginError = message
                    completion()
                }
                return
            }
            if p.terminationStatus != 0 {
                let detail = String(decoding: errPipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                let message = "Could not open Terminal to sign in. Open Terminal and run \(cli.binary) login."
                DispatchQueue.main.async {
                    self?.cliLoginError = detail.isEmpty ? message : "\(message) \(detail)"
                    completion()
                }
                return
            }

            // Wait for the login command to finish (or the account to flip to
            // signed in), then re-check status. Bounded so it can never hang.
            let deadline = Date().addingTimeInterval(180)
            var ticks = 0
            while Date() < deadline {
                if FileManager.default.fileExists(atPath: sentinel.path) { break }
                if ticks % 6 == 0,
                   case .signedIn = AgentAccounts.check(cli, env: env, home: home, nvmBins: nvm, timeout: 2) {
                    break
                }
                ticks += 1
                Thread.sleep(forTimeInterval: 0.5)
            }
            try? FileManager.default.removeItem(at: sentinel)
            DispatchQueue.main.async { completion() }
        }
    }
}

/// Compact subscription accounts card/section shared by Onboarding and Settings > Models.
struct SubscriptionAccountsSection: View {
    @ObservedObject var state: AppState
    var title: String = "Subscription accounts"
    var compact: Bool = false

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 6 : 8) {
            HStack(spacing: 6) {
                Text(title)
                    .font(compact ? T.label : T.callout)
                    .foregroundStyle(P.ink2)
                Spacer()
                Button("Check again") { state.checkAgentAccounts() }
                    .buttonStyle(QuietButton(minHeight: 28))
                    .accessibilityLabel("Check subscription accounts again")
            }
            accountRow(
                cli: .antigravity,
                label: "Antigravity (agy)",
                providerName: AntigravityPlan.providerName,
                signingIn: state.antigravitySigningIn,
                onSignIn: { state.signInToAntigravity() }
            )
            accountRow(
                cli: .codex,
                label: "ChatGPT plan (codex)",
                providerName: ChatGPTPlan.providerName,
                signingIn: state.chatgptSigningIn,
                onSignIn: { state.signInToChatGPT() }
            )
            if let error = state.cliLoginError, !error.isEmpty {
                InlineNotice(message: error, onDismiss: { state.cliLoginError = nil })
            }
        }
        .onAppear {
            if state.agentAccounts.isEmpty { state.checkAgentAccounts() }
        }
    }

    private func accountRow(cli: AgentCLI, label: String, providerName: String,
                            signingIn: Bool, onSignIn: @escaping () -> Void) -> some View {
        let status = state.agentAccounts[cli] ?? .checking
        let isActive = state.provider == providerName
        return HStack(spacing: 8) {
            Text(label)
                .font(T.callout)
                .foregroundStyle(P.ink)
                .lineLimit(1)
            StatusChip(label: chipLabel(status), tone: chipTone(status))
            Spacer(minLength: 4)
            if status == .signedIn {
                if isActive {
                    StatusChip(label: "Active", tone: .active)
                } else {
                    Button(cli.buttonTitle) {
                        state.useSubscriptionProvider(providerName)
                    }
                    .buttonStyle(QuietButton(minHeight: 28))
                    .accessibilityLabel("Use \(label) as the model provider")
                }
            } else if status == .signedOut || status == .apiKeyOnly || status == .unknown {
                if signingIn {
                    StatusChip(label: "Signing in", tone: .info)
                        .accessibilityLabel("Signing in to \(label)")
                } else {
                    Button("Sign in", action: onSignIn)
                        .buttonStyle(QuietButton(minHeight: 28))
                        .accessibilityLabel("Sign in to \(label)")
                }
            } else if status == .missing {
                Text("Install \(cli.binary)")
                    .font(T.caption)
                    .foregroundStyle(P.ink3)
                    .accessibilityLabel("\(cli.binary) is not installed")
            }
        }
        .frame(minHeight: compact ? 32 : 34)
        .padding(.horizontal, compact ? 8 : 0)
        .padding(.vertical, compact ? 2 : 0)
        .background {
            if compact {
                RoundedRectangle(cornerRadius: Theme.Radius.row).fill(P.surfaceSunken)
            }
        }
    }

    private func chipTone(_ status: AgentAccount) -> StatusChip.Tone {
        switch status {
        case .checking: return .info
        case .signedIn: return .success
        case .signedOut, .apiKeyOnly, .unknown, .timedOut: return .warning
        case .missing: return .neutral
        }
    }

    private func chipLabel(_ status: AgentAccount) -> String {
        switch status {
        case .checking: return "Checking"
        case .signedIn: return "Signed in"
        case .signedOut: return "Signed out"
        case .apiKeyOnly: return "API key only"
        case .missing: return "Not installed"
        case .unknown, .timedOut: return "Unknown"
        }
    }
}
