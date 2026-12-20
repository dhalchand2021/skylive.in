import Testing
@testable import FreefallCore

@Suite struct ConnectionCopyTests {
    private static let forbidden = ["brain", "session", "ws://", "wss://", "_API_KEY", "chmod"]

    private func assertClean(_ msg: (title: String, detail: String, action: ConnectionCopy.ActionHint)) {
        for bad in Self.forbidden {
            #expect(!msg.title.localizedCaseInsensitiveContains(bad), "title leaked \(bad): \(msg.title)")
            #expect(!msg.detail.localizedCaseInsensitiveContains(bad), "detail leaked \(bad): \(msg.detail)")
        }
    }

    @Test func mapsInputMonitoringPermissionError() {
        let msg = ConnectionCopy.plain(rawError: "Drive requires Input Monitoring")
        #expect(msg.action == .openInputMonitoring)
        #expect(msg.title.contains("Input Monitoring"))
        assertClean(msg)
    }

    @Test func mapsConnectionDroppedVariants() {
        for raw in [
            "closed (1006)",
            "send failed: Broken pipe",
            "ping failed: timed out",
            "Could not connect to the server.",
        ] {
            let msg = ConnectionCopy.plain(rawError: raw)
            #expect(msg.title == "Connection dropped")
            #expect(msg.detail == "Freefall lost its local connection.")
            #expect(msg.action == .retry)
            assertClean(msg)
        }
    }

    @Test func mapsPortBusyError() {
        for raw in [
            "Port 8765 is taken by another program.",
            "OSError: [Errno 48] Address already in use",
            "error: port 8765 is already in use",
        ] {
            let msg = ConnectionCopy.plain(rawError: raw)
            #expect(msg.title == "Local port is busy")
            #expect(msg.detail == "Another app is using Freefall's local port.")
            #expect(msg.action == .openSettings)
            assertClean(msg)
        }
    }

    @Test func mapsInvalidURL() {
        let msg = ConnectionCopy.plain(rawError: "Invalid URL ws://bad:port/v1/session")
        #expect(msg.title == "Invalid service address")
        #expect(msg.detail == "Check the local service address in Settings.")
        #expect(msg.action == .openSettings)
        assertClean(msg)
    }

    @Test func mapsMissingKey() {
        for raw in [
            "Missing key OPENROUTER_API_KEY",
            "API key invalid or expired",
            "HTTP 401 Unauthorized",
        ] {
            let msg = ConnectionCopy.plain(rawError: raw)
            #expect(msg.title == "API key needed")
            #expect(msg.action == .openModels)
            assertClean(msg)
        }
    }

    @Test func mapsMissingCLI() {
        for raw in [
            "OpenCode CLI is not installed yet. Install it or pick another model in Settings.",
            "Gemini CLI (gemini) isn't installed. Install it, then try signing in again.",
            "opencode: command not found",
        ] {
            let msg = ConnectionCopy.plain(rawError: raw)
            #expect(msg.title == "CLI not installed")
            #expect(msg.action == .openModels)
            assertClean(msg)
        }
    }

    @Test func mapsUnknownErrorToFallbackWithoutJargon() {
        let msg = ConnectionCopy.plain(rawError: "brain session crashed on ws://127.0.0.1:8765 chmod 700 unexpected failure")
        #expect(msg.title == "Freefall couldn't connect")
        #expect(msg.detail == "Try connecting again, or view technical details.")
        #expect(msg.action == .retry)
        assertClean(msg)
    }
}
