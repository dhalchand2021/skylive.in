import Foundation
import Testing
@testable import FreefallCore

/// "Use Freefall from Claude Code" with a fake runner: no real claude is run
/// and nothing touches Claude Code's settings.
@Suite struct ClaudeCodeLinkTests {
    let home = "/tmp/ff-claude-home"
    var claude: String { home + "/.local/bin/claude" }
    let server = ["/opt/ff/venv/bin/python", "-m", "freefall.cli", "mcp"]
    var trusted: (String) -> Bool { { [claude] in $0 == claude } }
    let env = ["PATH": "/usr/bin", "HOME": "/tmp/ff-claude-home", "ANTHROPIC_API_KEY": "sk-secret",
               "CLAUDE_CONFIG_DIR": "/tmp/cc"]

    func getOutput(_ command: String, _ args: String) -> String {
        "freefall:\n  Scope: User config\n  Status: ✓ Connected\n  Type: stdio\n  Command: \(command)\n  Args: \(args)\n"
    }

    /// Records every call; answers `mcp get` from `registered`.
    final class Fake: @unchecked Sendable {
        var calls: [[String]] = []
        var envs: [[String: String]] = []
        var registered: (String, String)?
        var addExit: Int32 = 0
        var getTimesOut = false

        func run(_ exe: String, _ args: [String], _ env: [String: String], _ dir: String) -> CLIProbe.Result? {
            calls.append(args)
            envs.append(env)
            switch Array(args.prefix(2)) {
            case ["mcp", "get"]:
                if getTimesOut { return nil }
                guard let r = registered else {
                    return .init(exitCode: 1, output: "No MCP server named \"freefall\". Configured servers: a, b")
                }
                return .init(exitCode: 0, output: "freefall:\n  Command: \(r.0)\n  Args: \(r.1)\n")
            case ["mcp", "add"]:
                if addExit == 0 {
                    let sep = args.firstIndex(of: "--")!
                    registered = (args[sep + 1], args[(sep + 2)...].joined(separator: " "))
                }
                return .init(exitCode: addExit, output: "")
            case ["mcp", "remove"]:
                registered = nil
                return .init(exitCode: 0, output: "")
            default:
                return .init(exitCode: 2, output: "")
            }
        }
    }

    @Test func commandLines() {
        #expect(ClaudeCodeLink.serverCommand(.init(executable: "/py", arguments: ["-m", "freefall.cli", "mcp"]))
            == ["/py", "-m", "freefall.cli", "mcp"])
        #expect(ClaudeCodeLink.addArguments(server: server)
            == ["mcp", "add", "--scope", "user", "freefall", "--"] + server)
        #expect(ClaudeCodeLink.removeArguments == ["mcp", "remove", "--scope", "user", "freefall"])
        #expect(ClaudeCodeLink.getArguments == ["mcp", "get", "freefall"])
    }

    @Test func classifyReadsOnlyCommandAndArgs() {
        let c = ClaudeCodeLink.classify
        #expect(c(0, getOutput(server[0], "-m freefall.cli mcp"), server) == .connected)
        #expect(c(0, getOutput("/old/venv/bin/python", "-m freefall.cli mcp"), server) == .connectedElsewhere)
        #expect(c(0, getOutput(server[0], "mcp"), server) == .connectedElsewhere)
        #expect(c(0, "freefall:\n  Type: http\n  URL: http://127.0.0.1:8766/mcp\n", server) == .connectedElsewhere)
        #expect(c(1, "No MCP server named \"freefall\".", server) == .notConnected)
        // A path with spaces stays whole.
        let spaced = ["/Users/a b/venv/bin/python", "-m", "freefall.cli", "mcp"]
        #expect(c(0, getOutput(spaced[0], "-m freefall.cli mcp"), spaced) == .connected)
    }

    @Test func noClaudeAndNoBrain() {
        let f = Fake()
        #expect(ClaudeCodeLink.status(server: server, env: env, home: home, isTrusted: { _ in false }, run: f.run)
            == .noClaude)
        #expect(ClaudeCodeLink.status(server: nil, env: env, home: home, isTrusted: trusted, run: f.run) == .noBrain)
        #expect(ClaudeCodeLink.connect(server: nil, env: env, home: home, isTrusted: trusted, run: f.run) == .noBrain)
        #expect(f.calls.isEmpty)
    }

    @Test func connectAddsAtUserScopeWithoutKeys() {
        let f = Fake()
        #expect(ClaudeCodeLink.status(server: server, env: env, home: home, isTrusted: trusted, run: f.run)
            == .notConnected)
        #expect(ClaudeCodeLink.connect(server: server, env: env, home: home, isTrusted: trusted, run: f.run)
            == .connected)
        #expect(f.calls.contains(ClaudeCodeLink.addArguments(server: server)))
        #expect(!f.calls.contains(ClaudeCodeLink.removeArguments))
        for e in f.envs {
            #expect(e["ANTHROPIC_API_KEY"] == nil)
            #expect(e["CLAUDE_CONFIG_DIR"] == "/tmp/cc")
        }
    }

    @Test func connectWhenAlreadyConnectedDoesNothing() {
        let f = Fake()
        f.registered = (server[0], "-m freefall.cli mcp")
        #expect(ClaudeCodeLink.connect(server: server, env: env, home: home, isTrusted: trusted, run: f.run)
            == .connected)
        #expect(f.calls == [ClaudeCodeLink.getArguments])
    }

    @Test func reconnectReplacesAnotherFreefall() {
        let f = Fake()
        f.registered = ("/old/python", "-m freefall.cli mcp")
        #expect(ClaudeCodeLink.connect(server: server, env: env, home: home, isTrusted: trusted, run: f.run)
            == .connected)
        let remove = f.calls.firstIndex(of: ClaudeCodeLink.removeArguments)
        let add = f.calls.firstIndex(of: ClaudeCodeLink.addArguments(server: server))
        #expect(remove != nil && add != nil && remove! < add!)
    }

    @Test func failuresAndTimeouts() {
        let f = Fake()
        f.addExit = 1
        guard case .failed = ClaudeCodeLink.connect(server: server, env: env, home: home, isTrusted: trusted,
                                                    run: f.run) else { Issue.record("expected failed"); return }
        let t = Fake()
        t.getTimesOut = true
        #expect(ClaudeCodeLink.connect(server: server, env: env, home: home, isTrusted: trusted, run: t.run)
            == .timedOut)
        #expect(!t.calls.contains(ClaudeCodeLink.addArguments(server: server)))
    }

    @Test func disconnectRemoves() {
        let f = Fake()
        f.registered = (server[0], "-m freefall.cli mcp")
        #expect(ClaudeCodeLink.disconnect(server: server, env: env, home: home, isTrusted: trusted, run: f.run)
            == .notConnected)
        #expect(f.registered == nil)
    }

    @Test func everyStatusHasALine() {
        let all: [ClaudeCodeLink.Status] = [.checking, .noClaude, .noBrain, .notConnected, .connected,
                                            .connectedElsewhere, .timedOut, .failed("x")]
        for s in all { #expect(!ClaudeCodeLink.line(s).isEmpty) }
    }
}
