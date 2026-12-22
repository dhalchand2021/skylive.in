import Foundation
import FreefallClient
import FreefallCore

/// Each editor gets an independent one-shot helper. Testing a draft never
/// saves it, starts a session or changes the running brain.
@MainActor final class ModelConnectionTest: ObservableObject {
    enum Status: Equatable {
        case idle, running, success(Int), failure(String)

        static func parse(_ line: String) -> Self {
            let words = line.split(whereSeparator: \.isWhitespace)
            let value = words.count == 2 ? Int(words[1]) : nil
            switch words.first {
            case "ok":
                if let ms = value, ms >= 0 { return .success(ms) }
            case "http":
                if let code = value, (300...599).contains(code) {
                    let hint: String
                    switch code {
                    case 300...399: hint = "Use the final URL"
                    case 401, 403: hint = "Check API key or access"
                    case 404: hint = "Check endpoint or model"
                    case 400, 422: hint = "Check model or API format"
                    case 429: hint = "Rate limit reached"
                    case 500...599: hint = "Server error"
                    default: hint = "Request refused"
                    }
                    return .failure("HTTP \(code) · \(hint)")
                }
            case "timeout": return .failure("Timed out after 30 seconds")
            case "tls": return .failure("Could not verify server certificate")
            case "connect": return .failure("Cannot reach server")
            case "invalid": return .failure("Unexpected API response")
            default: break
            }
            return .failure("Could not run test")
        }
    }

    @Published private(set) var status = Status.idle
    private let tool: ([String]) throws -> BrainLaunch.Command
    private let timeout: TimeInterval
    private var helper: Progress?
    private var launch: Task<Void, Never>?

    init(timeout: TimeInterval = 30, tool: @escaping ([String]) throws -> BrainLaunch.Command = BrainProcess.tool) {
        self.timeout = timeout
        self.tool = tool
    }

    func reset() {
        launch?.cancel()
        launch = nil
        helper?.cancel()
        helper = nil
        status = .idle
    }

    func start(_ server: CustomServer, draft: String, useSavedKey: Bool) {
        reset()
        status = .running
        launch = Task { [weak self] in
            var token = draft.trimmingCharacters(in: .whitespacesAndNewlines)
            if token.isEmpty, useSavedKey {
                let saved = await Task.detached { KeychainStore.read(account: server.account) }.value
                guard !Task.isCancelled else { return }
                guard let saved else {
                    self?.status = .failure("Keychain access failed")
                    return
                }
                token = saved
            }
            guard !Task.isCancelled else { return }
            self?.run(server, token: token)
        }
    }

    private func run(_ server: CustomServer, token: String) {
        do {
            let cmd = try tool(["test-connection", server.service.rawValue.lowercased(), "--model=" + server.model])
            let keys = token.isEmpty ? [:] : [server.service.key: token]
            let env = BrainLaunch.childEnvironment(base: ProcessInfo.processInfo.environment,
                                                   keys: keys, settings: server.environment)
            let run = Progress(totalUnitCount: 1)
            helper = run
            // Bound Python startup, imports, the request and shutdown together.
            // CLIProbe also stops descendants when uv launches the interpreter.
            DispatchQueue.global(qos: .userInitiated).async { [weak self, timeout] in
                var started = false
                let result = CLIProbe.run(cmd.executable, cmd.arguments, environment: env,
                                          directory: NSHomeDirectory(), timeout: timeout, limit: 256,
                                          includeStderr: false, cancellation: run,
                                          onStart: { _ in started = true })
                guard !run.isCancelled else { return }
                DispatchQueue.main.async { [weak self, started] in
                    guard let self, self.helper === run else { return }
                    self.helper = nil
                    if let result {
                        self.status = .parse(result.exitCode == 0 ? result.output : "")
                    } else {
                        self.status = started ? .parse("timeout") : .failure("Could not start test")
                    }
                }
            }
        } catch {
            status = .failure("Could not start test")
        }
    }
}
