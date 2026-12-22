import FreefallClient
import FreefallCore
import SwiftUI

/// Settings > General > Claude Code: one click registers this Freefall as an
/// MCP server in Claude Code (`claude mcp add --scope user freefall -- ...`).
/// The `claude` commands run off the main thread; the row checks once when it appears.
@MainActor
final class ClaudeCodeLinkModel: ObservableObject {
    @Published private(set) var status: ClaudeCodeLink.Status = .checking
    @Published private(set) var busy = false

    private var server: [String]? { (try? BrainProcess.tool(["mcp"])).map(ClaudeCodeLink.serverCommand) }

    func refresh() { run { server, env, home, nvm in ClaudeCodeLink.status(server: server, env: env, home: home, nvmBins: nvm) } }
    func connect() { run { server, env, home, nvm in ClaudeCodeLink.connect(server: server, env: env, home: home, nvmBins: nvm) } }
    func disconnect() {
        run { server, env, home, nvm in ClaudeCodeLink.disconnect(server: server, env: env, home: home, nvmBins: nvm) }
    }

    private func run(_ work: @escaping @Sendable ([String]?, [String: String], String, [String]) -> ClaudeCodeLink.Status) {
        guard !busy else { return }
        busy = true
        if status == .checking || status == .timedOut { status = .checking }
        let server = server
        let env = ProcessInfo.processInfo.environment
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        DispatchQueue.global(qos: .userInitiated).async {
            let nvm = (try? FileManager.default.contentsOfDirectory(atPath: home + "/.nvm/versions/node"))?
                .map { "\(home)/.nvm/versions/node/\($0)/bin" } ?? []
            let result = work(server, env, home, nvm)
            DispatchQueue.main.async {
                self.status = result
                self.busy = false
            }
        }
    }
}

struct ClaudeCodeSection: View {
    @StateObject private var link = ClaudeCodeLinkModel()

    var body: some View {
        Section(header: FormHeader("Claude Code")) {
            LabeledContent {
                HStack(spacing: 8) {
                    if link.busy { ProgressView().controlSize(.small) }
                    button
                }
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Use Freefall from Claude Code")
                    Text("Claude Code thinks with your Claude plan; Freefall lets it see the screen and act, through the same safety checks and confirmations.")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            HStack(spacing: 6) {
                Image(systemName: icon).foregroundStyle(color).accessibilityHidden(true)
                Text(ClaudeCodeLink.line(link.status)).font(T.callout).foregroundStyle(P.ink2)
                    .textSelection(.enabled)
                Spacer()
                if !link.busy, link.status != .checking {
                    Button("Check again") { link.refresh() }.buttonStyle(.link).font(T.callout)
                }
            }
            .accessibilityElement(children: .combine)
        }
        .onAppear { link.refresh() }
    }

    @ViewBuilder var button: some View {
        switch link.status {
        case .connected:
            Button("Disconnect") { link.disconnect() }.disabled(link.busy)
                .accessibilityHint("Removes Freefall from Claude Code's MCP servers.")
        case .connectedElsewhere:
            Button("Reconnect") { link.connect() }.disabled(link.busy)
                .accessibilityHint("Points Claude Code's freefall server at this Freefall.")
        case .noClaude, .noBrain, .checking:
            Button("Connect") {}.disabled(true)
        default:
            Button("Connect") { link.connect() }.disabled(link.busy)
                .accessibilityHint("Adds Freefall to Claude Code as an MCP server for every folder.")
        }
    }

    var icon: String {
        switch link.status {
        case .connected: return "checkmark.circle.fill"
        case .checking: return "ellipsis.circle"
        case .notConnected: return "circle"
        default: return "exclamationmark.circle"
        }
    }

    var color: Color {
        switch link.status {
        case .connected: return P.landed
        case .notConnected, .checking: return P.ink3
        default: return P.hold
        }
    }
}
