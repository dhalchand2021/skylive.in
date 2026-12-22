import Foundation
import Testing

@testable import FreefallClient

/// Loopback brain sockets bypass system proxies (matching `BrainProcess.probe`
/// and Python `ws_proxy`), remote sockets keep them, and closing or failing a
/// connection invalidates its `URLSession` so neither leaks.
@Suite struct BrainConnectionTests {
    @Test(arguments: [
        "ws://127.0.0.1:8765/v1/session",
        "ws://localhost:8765/v1/session",
        "ws://localhost.:8765/v1/session",
        "ws://[::1]:8765/v1/session",
        "ws://127.0.0.2:8765/v1/session",
    ])
    func loopbackSocketsBypassSystemProxy(_ raw: String) throws {
        let url = try #require(URL(string: raw))
        let config = BrainConnection.sessionConfiguration(for: url)
        let proxy = try #require(config.connectionProxyDictionary)
        #expect(proxy.isEmpty, "loopback \(raw) must set an empty proxy dictionary")
    }

    @Test(arguments: [
        "wss://brain.example.com/v1/session",
        "wss://127.example.com/v1/session",
    ])
    func remoteSocketsKeepSystemProxy(_ raw: String) throws {
        let url = try #require(URL(string: raw))
        let config = BrainConnection.sessionConfiguration(for: url)
        #expect(config.connectionProxyDictionary == nil, "remote \(raw) keeps default system proxy")
    }

    @Test func closeWithoutConnectDoesNotCreateASession() throws {
        let conn = BrainConnection(url: try #require(URL(string: "ws://127.0.0.1:1/v1/session")))
        conn.close()
        #expect(conn.session == nil && conn.task == nil && !conn.isOpen)
    }

    @Test func explicitCloseInvalidatesSessionBreaksRetainCycleAndDoesNotFireOnClose() async throws {
        let lock = NSLock()
        var closeReasons: [String] = []
        weak var weakConn: BrainConnection?
        do {
            let conn = BrainConnection(url: try #require(URL(string: "ws://127.0.0.1:1/v1/session")))
            conn.onClose = { reason in lock.withLock { closeReasons.append(reason) } }
            weakConn = conn
            conn.connect()
            #expect(conn.session != nil && conn.task != nil)
            conn.close()
            #expect(conn.session == nil && conn.task == nil && !conn.isOpen)
        }
        // URLSession releases its delegate asynchronously once invalidateAndCancel finishes.
        for _ in 0..<200 where weakConn != nil {
            try await Task.sleep(for: .milliseconds(10))
        }
        // Let any main-queue callback settle before checking for spurious onClose.
        try await Task.sleep(for: .milliseconds(50))
        #expect(weakConn == nil, "URLSession delegate retain cycle must be broken on close()")
        #expect(lock.withLock { closeReasons.isEmpty }, "explicit close() must not fire onClose")
    }

    @Test func failedConnectionInvalidatesSessionAndReleasesBrainConnection() async throws {
        let lock = NSLock()
        var closeReasons: [String] = []
        weak var weakConn: BrainConnection?
        do {
            let conn = BrainConnection(url: try #require(URL(string: "ws://127.0.0.1:1/v1/session")))
            conn.onClose = { reason in lock.withLock { closeReasons.append(reason) } }
            weakConn = conn
            conn.connect()
            for _ in 0..<300 where lock.withLock({ closeReasons.isEmpty }) {
                try await Task.sleep(for: .milliseconds(10))
            }
            #expect(lock.withLock { closeReasons.count == 1 })
            #expect(conn.session == nil && conn.task == nil && !conn.isOpen)
        }
        for _ in 0..<200 where weakConn != nil {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(weakConn == nil, "URLSession delegate retain cycle must be broken on closed(_:)")
    }
}
