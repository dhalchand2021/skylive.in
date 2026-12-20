import AppKit
import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// Data-driven coding harness / subscription CLI accounts for Onboarding and Settings > Models.
extension AppState {
    var useAntigravityPlan: Bool { provider == AntigravityPlan.providerName }

    /// True when `name` refers to a direct-routing CLI coding harness (no API key needed).
    static func isSubscriptionProvider(_ name: String) -> Bool {
        let lower = name.lowercased()
        return CodingHarness.all.contains {
            $0.supportsDirectRouting && ($0.providerName.lowercased() == lower || $0.displayName.lowercased() == lower)
        }
    }

    /// Switch to a direct-routing coding harness without touching API keys saved in the Keychain.
    func useCodingHarness(_ harness: CodingHarness) {
        guard harness.supportsDirectRouting else { return }
        useSubscriptionProvider(harness.providerName)
    }

    /// Switch to a subscription/CLI provider without touching any API keys saved in the Keychain.
    func useSubscriptionProvider(_ name: String) {
        if !Self.isSubscriptionProvider(provider) {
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
        case .checking, .installed, .unknown, .timedOut, nil: return .unknown
        }
    }

    func agentStatus(for harness: CodingHarness) -> AgentAccount {
        guard let cli = AgentCLI(rawValue: harness.id) else { return .missing }
        return agentAccounts[cli] ?? .checking
    }

    func isSigningIn(_ harness: CodingHarness) -> Bool {
        signingIn.contains(harness.id)
    }

    private static func nvmBins(home: String) -> [String] {
        (try? FileManager.default.contentsOfDirectory(atPath: home + "/.nvm/versions/node"))?
            .map { "\(home)/.nvm/versions/node/\($0)/bin" } ?? []
    }

    /// Probe all registered agent CLIs off the main thread.
    /// Freefall only runs each CLI's status command and discards raw output.
    func checkAgentAccounts() {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let allCLIs = AgentCLI.allCases
        for cli in allCLIs where agentAccounts[cli] == nil {
            agentAccounts[cli] = .checking
        }
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let nvm = Self.nvmBins(home: home)
            let found = AgentAccounts.detect(allCLIs, env: env, home: home, nvmBins: nvm)
            DispatchQueue.main.async {
                guard let self else { return }
                self.agentAccounts = found
                self.chatgptSignIn = Self.chatGPTStatus(from: found[.codex])
            }
        }
    }

    /// Launch the harness's interactive login command in Terminal, then re-check account status.
    func signIn(to harness: CodingHarness) {
        guard !harness.loginArguments.isEmpty else {
            cliLoginError = "Open Terminal and run \(harness.binary) to sign in to \(harness.displayName)."
            return
        }
        guard !signingIn.contains(harness.id) else { return }
        signingIn.insert(harness.id)
        cliLoginError = nil
        runCLILogin(harness, arguments: harness.loginArguments) { [weak self] in
            self?.signingIn.remove(harness.id)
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

    private static func findExecutable(for harness: CodingHarness, env: [String: String], home: String, nvmBins: [String]) -> String? {
        let explicit = harness.explicitEnvVar.flatMap { env[$0] }
        let isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) }
        if let cli = AgentCLI(rawValue: harness.id) {
            return AgentAccounts.find(cli, path: env["PATH"], home: home, explicit: explicit,
                                      nvmBins: nvmBins, isTrusted: isTrusted)
        }
        if let explicit, !explicit.trimmingCharacters(in: .whitespaces).isEmpty {
            let expanded = (explicit as NSString).expandingTildeInPath
            return expanded.hasPrefix("/") && isTrusted(expanded) ? expanded : nil
        }
        var seen = Set<String>()
        let cwd = FileManager.default.currentDirectoryPath
        for dir in ChatGPTPlan.candidateDirectories(home: home, nvmBins: nvmBins)
            + ChatGPTPlan.pathDirectories(env["PATH"], cwd: cwd)
        where dir.hasPrefix("/") && seen.insert(dir).inserted {
            let candidate = (dir as NSString).appendingPathComponent(harness.binary)
            if isTrusted(candidate) { return candidate }
        }
        return nil
    }

    /// Opens Terminal running the CLI's interactive login. Never binds the
    /// child to null devices: the sign-in window is the point.
    private func runCLILogin(_ harness: CodingHarness, arguments: [String], completion: @escaping () -> Void) {
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let loginCommand = ([harness.binary] + arguments).joined(separator: " ")
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let nvm = Self.nvmBins(home: home)
            guard let exe = Self.findExecutable(for: harness, env: env, home: home, nvmBins: nvm) else {
                let raw = "\(harness.displayName) (\(harness.binary)) is not installed. Install it, then try signing in again."
                let plain = ConnectionCopy.plain(rawError: raw)
                DispatchQueue.main.async {
                    self?.lastDiagnostic = raw
                    self?.cliLoginError = plain.detail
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
                let message = "Could not open Terminal to sign in. Open Terminal and run \(loginCommand)."
                DispatchQueue.main.async {
                    self?.cliLoginError = message
                    completion()
                }
                return
            }
            if p.terminationStatus != 0 {
                let detail = String(decoding: errPipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                let fallback = "Could not open Terminal to sign in. Open Terminal and run \(loginCommand)."
                let plain = detail.isEmpty ? nil : ConnectionCopy.plain(rawError: detail)
                DispatchQueue.main.async {
                    if !detail.isEmpty {
                        self?.lastDiagnostic = detail
                    }
                    if let plain, plain.title != "Freefall couldn't connect" {
                        self?.cliLoginError = plain.detail
                    } else {
                        self?.cliLoginError = fallback
                    }
                    completion()
                }
                return
            }

            // Wait for the login command to finish (or the account to flip to
            // signed in when the probe checks real auth state). Bounded so it can never hang.
            let checksAuthState = harness.verifiesSignIn
            let cli = AgentCLI(rawValue: harness.id)
            let deadline = Date().addingTimeInterval(180)
            var ticks = 0
            while Date() < deadline {
                if FileManager.default.fileExists(atPath: sentinel.path) { break }
                if checksAuthState, let cli, ticks % 6 == 0,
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

/// Data-driven coding harness list shared by Onboarding and Settings > Models.
/// Adding an entry to `CodingHarness.all` automatically updates this view.
struct SubscriptionAccountsSection: View {
    struct Partition: Equatable {
        let installedDirect: [CodingHarness]
        let installedNonDirect: [CodingHarness]
        let checking: [CodingHarness]
        let more: [CodingHarness]
    }

    static func partition(_ harnesses: [CodingHarness] = CodingHarness.all,
                          accounts: [AgentCLI: AgentAccount]) -> Partition {
        var installedDirect: [CodingHarness] = []
        var installedNonDirect: [CodingHarness] = []
        var checking: [CodingHarness] = []
        var more: [CodingHarness] = []

        for harness in harnesses {
            let status: AgentAccount
            if let cli = AgentCLI(rawValue: harness.id) {
                status = accounts[cli] ?? .checking
            } else {
                status = .missing
            }
            switch status {
            case .checking:
                if harness.supportsDirectRouting {
                    checking.append(harness)
                } else {
                    more.append(harness)
                }
            case .missing:
                more.append(harness)
            case .signedIn, .installed, .signedOut, .apiKeyOnly, .unknown, .timedOut:
                if harness.supportsDirectRouting {
                    installedDirect.append(harness)
                } else {
                    installedNonDirect.append(harness)
                }
            }
        }
        return Partition(
            installedDirect: installedDirect,
            installedNonDirect: installedNonDirect,
            checking: checking,
            more: more
        )
    }

    @ObservedObject var state: AppState
    var title: String = "Subscription accounts"
    var compact: Bool = false
    @State private var showMore = false
    @State private var copiedID: String?
    @State private var copyResetTask: Task<Void, Never>?

    private var grouped: Partition {
        Self.partition(CodingHarness.all, accounts: state.agentAccounts)
    }

    private var moreSummary: String {
        let count = grouped.more.count
        return count == 1 ? "1 more" : "\(count) more"
    }

    var body: some View {
        let parts = grouped
        VStack(alignment: .leading, spacing: compact ? 6 : 8) {
            HStack(spacing: 6) {
                Text(title)
                    .font(compact ? T.label : T.callout)
                    .foregroundStyle(P.ink2)
                Spacer()
                Button("Check again") { state.checkAgentAccounts() }
                    .buttonStyle(QuietButton(minHeight: 28))
                    .accessibilityLabel("Check coding harnesses again")
            }

            let visibleRows = parts.installedDirect.count + parts.installedNonDirect.count + parts.checking.count
            if visibleRows > 0 {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(parts.installedDirect.enumerated()), id: \.element.id) { index, harness in
                        installedDirectCard(harness)
                        if index < parts.installedDirect.count - 1 || !parts.installedNonDirect.isEmpty || !parts.checking.isEmpty {
                            Divider().overlay(P.hairline)
                        }
                    }

                    ForEach(Array(parts.installedNonDirect.enumerated()), id: \.element.id) { index, harness in
                        installedNonDirectCard(harness)
                        if index < parts.installedNonDirect.count - 1 || !parts.checking.isEmpty {
                            Divider().overlay(P.hairline)
                        }
                    }

                    ForEach(Array(parts.checking.enumerated()), id: \.element.id) { index, harness in
                        checkingRow(harness)
                        if index < parts.checking.count - 1 {
                            Divider().overlay(P.hairline)
                        }
                    }
                }
            } else {
                Text("No coding harnesses found on this Mac yet.")
                    .font(T.caption)
                    .foregroundStyle(P.ink3)
            }

            if !parts.more.isEmpty {
                DisclosureGroup(isExpanded: $showMore) {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(parts.more.enumerated()), id: \.element.id) { index, harness in
                            uninstalledRow(harness)
                            if index < parts.more.count - 1 {
                                Divider().overlay(P.hairline)
                            }
                        }
                    }
                    .padding(.top, 4)
                } label: {
                    HStack(spacing: 6) {
                        Text("More coding harnesses")
                            .font(compact ? T.label : T.callout)
                            .foregroundStyle(P.ink2)
                        Text(moreSummary)
                            .font(T.caption)
                            .foregroundStyle(P.ink3)
                    }
                }
                .accessibilityLabel("More coding harnesses, \(moreSummary)")
            }

            if let error = state.cliLoginError, !error.isEmpty {
                InlineNotice(message: error, diagnostic: state.lastDiagnostic, onDismiss: { state.cliLoginError = nil })
            }
        }
        .onAppear {
            if state.agentAccounts.isEmpty { state.checkAgentAccounts() }
        }
        .onDisappear {
            copyResetTask?.cancel()
            copyResetTask = nil
        }
    }

    private func installedDirectCard(_ harness: CodingHarness) -> some View {
        let status = state.agentStatus(for: harness)
        let isActive = state.provider.lowercased() == harness.providerName.lowercased()
        let isSigningIn = state.isSigningIn(harness)
        let label = "\(harness.displayName) (\(harness.binary))"
        return HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(label)
                        .font(T.callout)
                        .foregroundStyle(P.ink)
                        .lineLimit(1)
                    StatusChip(label: chipLabel(status), tone: chipTone(status))
                }
                if !status.isAvailable && harness.loginArguments.isEmpty {
                    Text("Run \(harness.binary) in Terminal to sign in")
                        .font(T.caption)
                        .foregroundStyle(P.ink3)
                }
            }
            Spacer(minLength: 4)
            if status.isAvailable {
                if isActive {
                    StatusChip(label: "Active", tone: .active)
                } else {
                    Button(harness.buttonTitle) {
                        state.useCodingHarness(harness)
                    }
                    .buttonStyle(QuietButton(minHeight: 28))
                    .accessibilityLabel("Use \(harness.displayName) as the model provider")
                }
            } else if status == .signedOut || status == .apiKeyOnly || status == .unknown || status == .timedOut {
                if isSigningIn {
                    StatusChip(label: "Signing in", tone: .info)
                        .accessibilityLabel("Signing in to \(harness.displayName)")
                } else if !harness.loginArguments.isEmpty {
                    Button("Sign in") {
                        state.signIn(to: harness)
                    }
                    .buttonStyle(QuietButton(minHeight: 28))
                    .accessibilityLabel("Sign in to \(harness.displayName)")
                }
            }
        }
        .frame(minHeight: compact ? 32 : 36)
        .padding(.vertical, compact ? 4 : 6)
    }

    private func installedNonDirectCard(_ harness: CodingHarness) -> some View {
        let status = state.agentStatus(for: harness)
        let label = "\(harness.displayName) (\(harness.binary))"
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Text(label)
                    .font(T.callout)
                    .foregroundStyle(P.ink)
                    .lineLimit(1)
                StatusChip(label: chipLabel(status), tone: chipTone(status))
                Spacer(minLength: 4)
                StatusChip(label: "API key required", tone: .neutral)
            }
            Text(harness.cardLine)
                .font(T.caption)
                .foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, compact ? 5 : 7)
    }

    private func checkingRow(_ harness: CodingHarness) -> some View {
        HStack(spacing: 8) {
            Text("\(harness.displayName) (\(harness.binary))")
                .font(T.callout)
                .foregroundStyle(P.ink)
                .lineLimit(1)
            StatusChip(label: "Checking", tone: .info)
            Spacer(minLength: 4)
        }
        .frame(minHeight: compact ? 32 : 34)
        .padding(.vertical, compact ? 2 : 4)
    }

    private func uninstalledRow(_ harness: CodingHarness) -> some View {
        let copied = copiedID == harness.id
        let status = state.agentStatus(for: harness)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(harness.displayName)
                    .font(T.callout)
                    .foregroundStyle(P.ink)
                StatusChip(label: status == .checking ? "Checking" : "Not installed",
                           tone: status == .checking ? .info : .neutral)
                if !harness.supportsDirectRouting {
                    StatusChip(label: "API key required", tone: .neutral)
                }
                Spacer(minLength: 4)
            }
            Text(harness.cardLine)
                .font(T.caption)
                .foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Text(harness.installHint)
                    .font(T.mono)
                    .foregroundStyle(P.ink2)
                    .textSelection(.enabled)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Button(copied ? "Copied" : "Copy install command") {
                    copyText(harness.installHint, id: harness.id,
                             announcement: "Install command copied for \(harness.displayName)")
                }
                .buttonStyle(QuietButton(minHeight: 28))
                .accessibilityLabel(copied
                    ? "Install command copied for \(harness.displayName)"
                    : "Copy install command for \(harness.displayName)")
            }
        }
        .padding(.vertical, compact ? 5 : 7)
    }

    private func copyText(_ text: String, id: String, announcement: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        copiedID = id
        NSAccessibility.post(
            element: NSApp as Any,
            notification: .announcementRequested,
            userInfo: [.announcement: announcement, .priority: NSAccessibilityPriorityLevel.medium.rawValue]
        )
        copyResetTask?.cancel()
        copyResetTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(2))
            if !Task.isCancelled, copiedID == id {
                copiedID = nil
            }
        }
    }

    private func chipTone(_ status: AgentAccount) -> StatusChip.Tone {
        switch status {
        case .checking, .installed: return .info
        case .signedIn: return .success
        case .signedOut, .apiKeyOnly, .unknown, .timedOut: return .warning
        case .missing: return .neutral
        }
    }

    private func chipLabel(_ status: AgentAccount) -> String {
        switch status {
        case .checking: return "Checking"
        case .installed: return "Installed"
        case .signedIn: return "Signed in"
        case .signedOut: return "Signed out"
        case .apiKeyOnly: return "API key only"
        case .missing: return "Not installed"
        case .unknown, .timedOut: return "Unknown"
        }
    }
}
