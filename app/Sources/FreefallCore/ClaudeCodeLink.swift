import Foundation

/// "Use Freefall from Claude Code": registers `freefall mcp` as an MCP server
/// in the user's Claude Code, with Claude Code's own `claude mcp` commands.
///
/// This is the allowed way to pair Freefall with a Claude plan: Claude Code
/// (Anthropic's app) does the thinking with the user's plan, and Freefall
/// gives it eyes and hands through the same safety gate. Freefall itself
/// still never sends requests through a Claude plan (see `AgentCLI.route`).
///
/// Same boundary as `AgentAccounts`: the CLI is found in the usual install
/// folders, run only if `trustedExecutable` passes, with a trimmed
/// environment (no keys) and the home folder as working folder. Freefall
/// never opens Claude Code's settings or credential files; it reads only the
/// "Command:" and "Args:" lines of `claude mcp get freefall` and drops the
/// rest of the output.
public enum ClaudeCodeLink {
    /// The server's name in Claude Code.
    public static let serverName = "freefall"

    /// Seconds one `claude mcp` command may take.
    public static let timeout: TimeInterval = 20

    public enum Status: Equatable, Sendable {
        case checking
        /// No trusted `claude` executable was found.
        case noClaude
        /// Freefall's brain is not installed, so there is no command to register.
        case noBrain
        case notConnected
        /// Registered with this Freefall's command.
        case connected
        /// A server named freefall is there, but it runs another command
        /// (an older install, a moved folder).
        case connectedElsewhere
        case timedOut
        /// `claude mcp add` or `remove` failed; a short reason for the row.
        case failed(String)
    }

    /// The command line Claude Code should start: this install's
    /// `python -m freefall.cli mcp`, as the app runs its other tools.
    public static func serverCommand(_ tool: BrainLaunch.Command) -> [String] {
        [tool.executable] + tool.arguments
    }

    public static var getArguments: [String] { ["mcp", "get", serverName] }

    /// User scope, so it works in every folder Claude Code opens.
    public static func addArguments(server: [String]) -> [String] {
        ["mcp", "add", "--scope", "user", serverName, "--"] + server
    }

    public static var removeArguments: [String] { ["mcp", "remove", "--scope", "user", serverName] }

    /// `claude mcp get freefall` -> a status. Only the Command and Args lines
    /// are read; nothing of the output is kept.
    public static func classify(exitCode: Int32, output: String, server: [String]) -> Status {
        guard exitCode == 0 else { return .notConnected }
        var command: String?
        var args: String?
        for raw in output.split(whereSeparator: \.isNewline) {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("Command:") {
                command = line.dropFirst("Command:".count).trimmingCharacters(in: .whitespaces)
            } else if line.hasPrefix("Args:") {
                args = line.dropFirst("Args:".count).trimmingCharacters(in: .whitespaces)
            }
        }
        guard let command, let first = server.first else { return .connectedElsewhere }
        let same = command == first && (args ?? "") == server.dropFirst().joined(separator: " ")
        return same ? .connected : .connectedElsewhere
    }

    /// The first trusted `claude` executable.
    public static func find(env: [String: String], home: String, nvmBins: [String] = [],
                            isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) }) -> String? {
        AgentAccounts.find(.claude, path: env["PATH"], home: home, nvmBins: nvmBins, isTrusted: isTrusted)
    }

    /// What a `claude mcp` command gets: no keys, trusted PATH folders, and
    /// CLAUDE_CONFIG_DIR when the user set one.
    public static func environment(_ env: [String: String], claude: String, home: String,
                                   nvmBins: [String] = []) -> [String: String] {
        var child = ChatGPTPlan.childEnvironment(env, codex: claude, home: home, nvmBins: nvmBins)
        for k in AgentAccounts.configVariables { if let v = env[k] { child[k] = v } }
        return child
    }

    /// Runs `claude ARGS`; replaceable in tests.
    public typealias Runner = (_ executable: String, _ arguments: [String], _ environment: [String: String],
                               _ directory: String) -> CLIProbe.Result?

    public static let defaultRunner: Runner = { exe, args, env, dir in
        CLIProbe.run(exe, args, environment: env, directory: dir, timeout: timeout)
    }

    /// Is this Freefall registered in Claude Code?
    public static func status(server: [String]?, env: [String: String], home: String, nvmBins: [String] = [],
                              isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) },
                              run: Runner = defaultRunner) -> Status {
        guard let exe = find(env: env, home: home, nvmBins: nvmBins, isTrusted: isTrusted) else { return .noClaude }
        guard let server else { return .noBrain }
        let child = environment(env, claude: exe, home: home, nvmBins: nvmBins)
        guard let r = run(exe, getArguments, child, home) else { return .timedOut }
        return classify(exitCode: r.exitCode, output: r.output, server: server)
    }

    /// Registers this Freefall, replacing a user-scope server of the same
    /// name that runs another command, then checks again.
    public static func connect(server: [String]?, env: [String: String], home: String, nvmBins: [String] = [],
                               isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) },
                               run: Runner = defaultRunner) -> Status {
        let before = status(server: server, env: env, home: home, nvmBins: nvmBins, isTrusted: isTrusted, run: run)
        guard let server, let exe = find(env: env, home: home, nvmBins: nvmBins, isTrusted: isTrusted) else {
            return before
        }
        switch before {
        case .connected, .timedOut: return before
        default: break
        }
        let child = environment(env, claude: exe, home: home, nvmBins: nvmBins)
        if before == .connectedElsewhere { _ = run(exe, removeArguments, child, home) }
        guard let added = run(exe, addArguments(server: server), child, home) else { return .timedOut }
        guard added.exitCode == 0 else {
            return .failed(before == .connectedElsewhere
                ? "Claude Code already has a freefall server in another scope. Remove it there with: claude mcp remove freefall"
                : "Claude Code could not add the server (exit \(added.exitCode)).")
        }
        return status(server: server, env: env, home: home, nvmBins: nvmBins, isTrusted: isTrusted, run: run)
    }

    /// Removes the user-scope server, then checks again.
    public static func disconnect(server: [String]?, env: [String: String], home: String, nvmBins: [String] = [],
                                  isTrusted: (String) -> Bool = { ChatGPTPlan.trustedExecutable($0) },
                                  run: Runner = defaultRunner) -> Status {
        guard let exe = find(env: env, home: home, nvmBins: nvmBins, isTrusted: isTrusted) else { return .noClaude }
        let child = environment(env, claude: exe, home: home, nvmBins: nvmBins)
        guard let r = run(exe, removeArguments, child, home) else { return .timedOut }
        let after = status(server: server, env: env, home: home, nvmBins: nvmBins, isTrusted: isTrusted, run: run)
        if r.exitCode != 0, after != .notConnected {
            return .failed("Claude Code could not remove it. In Terminal: claude mcp remove freefall")
        }
        return after
    }

    /// The row's one line for a status.
    public static func line(_ status: Status) -> String {
        switch status {
        case .checking: return "Checking Claude Code…"
        case .noClaude: return "Claude Code is not installed on this Mac."
        case .noBrain: return "Freefall's brain is not installed yet, so there is nothing to connect."
        case .notConnected: return "Not connected."
        case .connected: return "Connected. Ask Claude Code to use Freefall in any folder."
        case .connectedElsewhere: return "Claude Code has a freefall server that runs another Freefall. Reconnect to use this one."
        case .timedOut: return "Claude Code did not answer in time."
        case let .failed(reason): return reason
        }
    }
}
