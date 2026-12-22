import Foundation
import Testing
@testable import FreefallCore
@testable import FreefallApp

@MainActor @Suite struct ModelConnectionTests {
    @Test func separateDraftsAndResults() async throws {
        let llm = try #require(CustomServer(service: .llm, endpoint: "https://first.example/v1", model: "a"))
        let stt = try #require(CustomServer(service: .stt, endpoint: "https://second.example/asr", model: "b"))
        let first = ModelConnectionTest { args in
            #expect(args == ["test-connection", "llm", "--model=a"])
            return BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c", """
                test "$OPENAI_COMPATIBLE_API_KEY" = "sample" &&
                test -z "$REMOTE_STT_API_KEY" &&
                test "$FREEFALL_OPENAI_COMPATIBLE_BASE_URL" = "https://first.example/v1" &&
                echo 'ok 42'
                """])
        }
        let second = ModelConnectionTest { args in
            #expect(args == ["test-connection", "stt", "--model=b"])
            return BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c", """
                test -z "$OPENAI_COMPATIBLE_API_KEY" &&
                test -z "$REMOTE_STT_API_KEY" &&
                test "$FREEFALL_REMOTE_STT_BASE_URL" = "https://second.example/asr" &&
                echo 'http 401'
                """])
        }
        first.start(llm, draft: " sample ", useSavedKey: false)
        second.start(stt, draft: "", useSavedKey: false)
        #expect(first.status == .running && second.status == .running)
        for _ in 0..<200 where first.status == .running || second.status == .running {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(first.status == .success(42))
        #expect(second.status == .failure("HTTP 401 · Check API key or access"))
        first.reset()
        #expect(first.status == .idle)
        #expect(second.status != .idle)
    }

    @Test func editsCancelPendingTest() async throws {
        let model = try #require(CustomServer(service: .llm, endpoint: "https://first.example", model: "a"))
        let test = ModelConnectionTest { _ in
            Issue.record("A cancelled test should not start a request")
            throw BrainLaunch.LaunchError.notInstalled
        }
        test.start(model, draft: "", useSavedKey: false)
        test.reset()
        await Task.yield()
        #expect(test.status == .idle)
    }

    @Test func rejectsUnexpectedOutput() {
        #expect(ModelConnectionTest.Status.parse("ok 325\n") == .success(325))
        #expect(ModelConnectionTest.Status.parse("ok -5") == .failure("Could not run test"))
        #expect(ModelConnectionTest.Status.parse("http 400 private details") == .failure("Could not run test"))
        #expect(ModelConnectionTest.Status.parse("invalid") == .failure("Unexpected API response"))
    }
}

extension ModelConnectionTests {
    /// Wait for the helper itself to report its PID, so cancellation cannot
    /// pass by cancelling only the Task that starts it.
    private func started(_ file: URL) async throws -> pid_t {
        for _ in 0..<300 {
            if let text = try? String(contentsOf: file, encoding: .utf8),
               let pid = pid_t(text.trimmingCharacters(in: .whitespacesAndNewlines)), pid > 0 {
                return pid
            }
            try await Task.sleep(for: .milliseconds(10))
        }
        Issue.record("The helper never reported its PID")
        throw CocoaError(.fileReadUnknown)
    }

    private func expectExit(_ pid: pid_t) async throws {
        for _ in 0..<300 {
            if kill(pid, 0) != 0 && errno == ESRCH { return }
            try await Task.sleep(for: .milliseconds(10))
        }
        Issue.record("The connection helper is still running")
    }

    @Test func cancelAfterLaunchStopsHelperAndDoesNotOverwriteRetry() async throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        let model = try #require(CustomServer(service: .llm, endpoint: "https://planner.example/v1", model: "a"))
        let childFile = file.appendingPathExtension("child")
        defer { try? FileManager.default.removeItem(at: childFile) }
        var retry = false
        let test = ModelConnectionTest { _ in
            let script = retry ? "echo 'ok 8'" : """
                trap '' TERM
                /bin/sleep 30 &
                echo $! > "$2"
                echo $$ > "$1"
                wait
                """
            return BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c", script, "probe", file.path, childFile.path])
        }
        defer { test.reset() }
        test.start(model, draft: "", useSavedKey: false)
        let pid = try await started(file)
        let child = try await started(childFile)
        #expect(test.status == .running && kill(pid, 0) == 0 && kill(child, 0) == 0)
        test.reset()
        #expect(test.status == .idle)
        retry = true
        test.start(model, draft: "", useSavedKey: false)
        try await expectExit(pid)
        try await expectExit(child)
        for _ in 0..<200 where test.status == .running {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(test.status == .success(8))
    }

    @Test func timeoutIncludesHelperStartupAndExit() async throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        let model = try #require(CustomServer(service: .stt, endpoint: "https://speech.example/v1", model: "b"))
        let test = ModelConnectionTest(timeout: 1) { _ in
            // No HTTP request. Even a helper that prints success and then hangs must time out.
            let script = "echo $$ > \"$1\"; echo 'ok 1'; exec /bin/sleep 30"
            return BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c", script, "probe", file.path])
        }
        defer { test.reset() }
        test.start(model, draft: "", useSavedKey: false)
        let pid = try await started(file)
        try await expectExit(pid)
        for _ in 0..<200 where test.status == .running {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(test.status == .parse("timeout"))
    }
}
