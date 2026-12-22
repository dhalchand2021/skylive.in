import Foundation
@testable import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

@MainActor
struct LocalProxyTests {
    @Test func acceptsOnlyDecimalPorts() {
        for invalid in ["", " ", "0", "-1", "+80", "65536", "1.0", "host:80", "１２"] {
            #expect(LocalProxyRow.parsePort(invalid) == nil)
        }
        #expect(LocalProxyRow.parsePort("1") == 1)
        #expect(LocalProxyRow.parsePort(" 7897\n") == 7897)
        #expect(LocalProxyRow.parsePort("65535") == 65535)
    }

    @Test func preservesInheritedEnvironmentAndBypasses() {
        let base = ["https_proxy": "http://localhost:8080", "no_proxy": "internal", "NO_PROXY": "example.org"]
        let names = ["HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"]
        for port: UInt16? in [nil, 7897, 8081, nil] {
            let launch = BrainLaunch.withLocalProxy(base, port: port)
            let child = BrainLaunch.childEnvironment(base: launch, keys: [:])
            for name in names {
                if let port, !name.lowercased().hasPrefix("no_") {
                    #expect(child[name] == "http://127.0.0.1:\(port)")
                } else if port == nil {
                    #expect(child[name] == base[name])
                } else {
                    #expect(child[name] == "example.org,internal,localhost,127.0.0.1,::1")
                }
            }
        }
        #expect(BrainLaunch.withLocalProxy(base, port: 0) == base)
        let env = BrainLaunch.withLocalProxy(base, port: 7897)
        for key in ["http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"] {
            #expect(env[key] == "http://127.0.0.1:7897")
        }
        #expect(env["no_proxy"] == env["NO_PROXY"])
        for host in ["internal", "example.org", "localhost", "127.0.0.1", "::1"] {
            #expect(env["NO_PROXY"]?.components(separatedBy: ",").contains(host) == true)
        }
    }

    @Test func savesRestoresAndClearsOnlyWhileIdle() throws {
        let suite = "ai.freefall.proxy.tests." + UUID().uuidString
        let store = try #require(UserDefaults(suiteName: suite))
        defer { store.removePersistentDomain(forName: suite) }
        let state = AppState(store: store)
        state.setLocalProxyPort(7897)
        #expect(AppState(store: store).localProxyPort == 7897)
        state.listening = true
        state.setLocalProxyPort(nil)
        #expect(state.localProxyPort == 7897)
        state.listening = false
        state.status = .connecting
        state.setLocalProxyPort(9000)
        #expect(state.localProxyPort == 7897)
        state.status = .connected
        state.label = .listening
        #expect(!state.menuBarActivity.isActive)
        #expect(state.proxyChangeBlocked?.contains("outside Freefall") == true)
        state.status = .off
        state.autoStartBrain = false
        state.setLocalProxyPort(nil)
        #expect(state.localProxyPort == 7897)
        state.autoStartBrain = true
        state.setLocalProxyPort(nil)
        #expect(store.object(forKey: "localProxyPort") == nil)
        #expect(AppState(store: store).localProxyPort == nil)
    }

    @Test func launchedChildReceivesOverrideAndRestoresOriginal() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let probe = dir.appendingPathComponent("probe")
        let result = dir.appendingPathComponent("result")
        let script = """
        #!/bin/sh
        printf '%s' "$HTTPS_PROXY" > "$PROBE_OUTPUT"
        """
        try script.write(to: probe, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: probe.path)
        let brain = BrainProcess()
        brain.install = BrainLaunch.Install(python: probe.path)
        brain.bundlePath = dir.path
        brain.logURL = dir.appendingPathComponent("brain.log")
        brain.baseEnvironment = ["HTTPS_PROXY": "http://localhost:8080", "PROBE_OUTPUT": result.path]
        for port: UInt16? in [nil, 7897, 8081, nil] {
            // The probe writes its environment and exits without opening a listener.
            _ = brain.start(host: "127.0.0.1", port: 0, providerSpec: "fake:demo",
                            localProxyPort: port, keys: [:])
            let value = try String(contentsOf: result, encoding: .utf8)
            let expected = port.map { "http://127.0.0.1:\($0)" } ?? "http://localhost:8080"
            #expect(value == expected)
            try FileManager.default.removeItem(at: result)
        }
    }
}
