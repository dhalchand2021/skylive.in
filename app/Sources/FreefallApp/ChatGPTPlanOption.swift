import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// Subscription CLI accounts (`Antigravity` via `agy`, `ChatGPT plan` via `codex`,
/// and `Claude` detection note) for Onboarding and Settings > Models.
extension AppState {
    var useChatGPTPlan: Bool { provider == ChatGPTPlan.providerName }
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

    func setUseChatGPTPlan(_ on: Bool) {
        guard on != useChatGPTPlan else { return }
        if on {
            useSubscriptionProvider(ChatGPTPlan.providerName)
        } else {
            let previous = defaults.string(forKey: "providerBeforeChatGPT")
            let restored = (previous == nil || previous?.lowercased() == "demo") ? "OpenAI" : previous!
            provider = restored
            model = defaults.string(forKey: "modelBeforeChatGPT") ?? BrainLaunch.provider(named: restored).defaultModel
            brainSettingsChanged()
        }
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

    /// Probe installed agent CLIs (`codex`, `claude`, `agy`) off the main thread.
    /// Freefall only runs each CLI's status command and discards raw output.
    func checkAgentAccounts() {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        for cli in AgentCLI.allCases where agentAccounts[cli] == nil {
            agentAccounts[cli] = .checking
        }
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let nvm = Self.nvmBins(home: home)
            let found = AgentAccounts.detect(env: env, home: home, nvmBins: nvm)
            DispatchQueue.main.async {
                guard let self else { return }
                self.agentAccounts = found
                self.chatgptSignIn = Self.chatGPTStatus(from: found[.codex])
            }
        }
    }

    func checkChatGPTPlan() {
        checkAgentAccounts()
    }

    /// Run `agy login` off the main thread and re-check account status when it finishes.
    func signInToAntigravity() {
        guard !antigravitySigningIn else { return }
        antigravitySigningIn = true
        runCLILogin(.antigravity, arguments: AntigravityPlan.signInArguments) { [weak self] in
            self?.antigravitySigningIn = false
            self?.checkAgentAccounts()
        }
    }

    /// Run `codex login` off the main thread and re-check account status when it finishes.
    func signInToChatGPT() {
        guard !chatgptSigningIn else { return }
        chatgptSigningIn = true
        runCLILogin(.codex, arguments: ["login"]) { [weak self] in
            self?.chatgptSigningIn = false
            self?.checkAgentAccounts()
        }
    }

    private func runCLILogin(_ cli: AgentCLI, arguments: [String], completion: @escaping () -> Void) {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        DispatchQueue.global(qos: .userInitiated).async {
            defer { DispatchQueue.main.async { completion() } }
            let nvm = Self.nvmBins(home: home)
            let explicit = cli.explicitVariable.flatMap { env[$0] }
            guard let exe = AgentAccounts.find(cli, path: env["PATH"], home: home, explicit: explicit,
                                               nvmBins: nvm, isTrusted: { ChatGPTPlan.trustedExecutable($0) }) else {
                return
            }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: exe)
            p.arguments = arguments
            p.environment = ChatGPTPlan.childEnvironment(env, codex: exe, home: home, nvmBins: nvm)
            p.currentDirectoryURL = URL(fileURLWithPath: home)
            p.standardInput = FileHandle.nullDevice
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            do {
                try p.run()
                let deadline = Date().addingTimeInterval(120)
                while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.1) }
                if p.isRunning { p.terminate() }
            } catch {
                return
            }
        }
    }
}

/// Compact subscription accounts card/section shared by Onboarding and Settings > Models.
struct SubscriptionAccountsSection: View {
    @ObservedObject var state: AppState
    var title: String = "Subscription accounts"
    var compact: Bool = false
    var onSelectAnthropicKey: () -> Void = {}

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 6 : 8) {
            HStack(spacing: 6) {
                Text(title)
                    .font(compact ? T.label : T.callout)
                    .foregroundStyle(P.ink2)
                Spacer()
                Button("Check again") { state.checkAgentAccounts() }
                    .buttonStyle(LinkButton())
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
            if state.agentAccounts[.claude]?.signedIn == true {
                claudeNoteRow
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
            statusBadge(status)
            Text(label)
                .font(T.callout)
                .foregroundStyle(P.ink)
            Text(statusText(status))
                .font(T.caption)
                .foregroundStyle(status == .signedIn ? P.landed : P.ink3)
            Spacer(minLength: 4)
            if status == .signedIn {
                if isActive {
                    Text("Active")
                        .font(T.caption)
                        .foregroundStyle(P.canopy)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(P.canopySoft))
                } else {
                    Button(cli.buttonTitle) {
                        state.useSubscriptionProvider(providerName)
                    }
                    .buttonStyle(LinkButton())
                }
            } else if status == .signedOut || status == .apiKeyOnly || status == .unknown {
                if signingIn {
                    HStack(spacing: 4) {
                        ProgressView().controlSize(.mini)
                        Text("Signing in").font(T.caption).foregroundStyle(P.ink3)
                    }
                } else {
                    Button("Sign in", action: onSignIn)
                        .buttonStyle(LinkButton())
                }
            } else if status == .missing {
                Text("Install \(cli.binary)")
                    .font(T.caption)
                    .foregroundStyle(P.ink3)
            }
        }
        .padding(.horizontal, compact ? 8 : 0)
        .padding(.vertical, compact ? 4 : 2)
        .background {
            if compact {
                RoundedRectangle(cornerRadius: 6).fill(P.surfaceSunken)
            }
        }
    }

    private var claudeNoteRow: some View {
        HStack(spacing: 8) {
            Image(systemName: "info.circle")
                .font(.system(size: 11))
                .foregroundStyle(P.ink3)
            Text("Claude detected: use an Anthropic API key.")
                .font(T.caption)
                .foregroundStyle(P.ink2)
                .lineLimit(1)
            Spacer(minLength: 4)
            Button(AgentCLI.claude.buttonTitle, action: onSelectAnthropicKey)
                .buttonStyle(LinkButton())
        }
        .padding(.horizontal, compact ? 8 : 0)
        .padding(.vertical, compact ? 4 : 2)
    }

    @ViewBuilder
    private func statusBadge(_ status: AgentAccount) -> some View {
        switch status {
        case .checking:
            ProgressView().controlSize(.mini).frame(width: 12, height: 12)
        case .signedIn:
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 11))
                .foregroundStyle(P.landed)
        case .signedOut, .apiKeyOnly, .unknown, .timedOut:
            Image(systemName: "circle")
                .font(.system(size: 11))
                .foregroundStyle(P.hold)
        case .missing:
            Image(systemName: "minus.circle")
                .font(.system(size: 11))
                .foregroundStyle(P.ink3)
        }
    }

    private func statusText(_ status: AgentAccount) -> String {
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
