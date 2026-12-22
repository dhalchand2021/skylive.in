import Foundation
import FreefallCore

/// One WebSocket to the brain (`/v1/session`). Text frames are JSON
/// envelopes, binary frames are media. Callbacks arrive on the main queue.
public final class BrainConnection: NSObject, URLSessionWebSocketDelegate {
    public let url: URL
    public var onEvent: ((Envelope) -> Void)?
    public var onMedia: ((MediaFrame) -> Void)?
    public var onOpen: (() -> Void)?
    public var onClose: ((String) -> Void)?
    var task: URLSessionWebSocketTask?
    lazy var session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
    public private(set) var isOpen = false
    public private(set) var sentFrames = 0
    public private(set) var sentEvents = 0
    /// How often to ping an idle connection; a dead one is then noticed even
    /// when no message is waiting for a reply. 0 turns the heartbeat off.
    public var heartbeatInterval: TimeInterval = 30
    /// How long a ping waits for its pong before the connection is declared
    /// dead.
    public var heartbeatTimeout: TimeInterval = 30
    private var heartbeatWork: DispatchWorkItem?
    private var pongTimeout: DispatchWorkItem?

    public init(url: URL) { self.url = url }

    public func connect() {
        let t = session.webSocketTask(with: url)
        t.maximumMessageSize = 16 << 20
        task = t
        t.resume()
        receive()
    }

    public func close() {
        stopHeartbeat()
        task?.cancel(with: .normalClosure, reason: nil)
        isOpen = false
    }

    // MARK: - Heartbeat

    /// The connection can be half-open: the network is gone but no socket
    /// error has arrived, so an idle session would wait forever. A ping every
    /// `heartbeatInterval` and a pong within `heartbeatTimeout` notices that
    /// and closes the connection, which makes the app reconnect.
    private func startHeartbeat() {
        stopHeartbeat()
        guard isOpen, heartbeatInterval > 0 else { return }
        queueHeartbeat()
    }

    private func queueHeartbeat() {
        let work = DispatchWorkItem { [weak self] in self?.sendHeartbeat() }
        heartbeatWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + heartbeatInterval, execute: work)
    }

    private func sendHeartbeat() {
        guard isOpen, let task else { return }
        let timeout = DispatchWorkItem { [weak self] in
            self?.closed("the brain stopped answering (heartbeat timed out)")
        }
        pongTimeout = timeout
        DispatchQueue.main.asyncAfter(deadline: .now() + heartbeatTimeout, execute: timeout)
        task.sendPing { [weak self] error in
            DispatchQueue.main.async {
                guard let self else { return }
                self.pongTimeout?.cancel()
                self.pongTimeout = nil
                if let error {
                    self.closed("heartbeat failed: \(error.localizedDescription)")
                    return
                }
                guard self.isOpen else { return }  // a pong that arrives after close
                self.queueHeartbeat()
            }
        }
    }

    private func stopHeartbeat() {
        heartbeatWork?.cancel()
        heartbeatWork = nil
        pongTimeout?.cancel()
        pongTimeout = nil
    }

    /// Tests read outgoing events here (no socket needed).
    var sentTap: ((Envelope) -> Void)?

    public func send(_ env: Envelope) {
        guard let text = try? env.encoded() else { return }
        sentEvents += 1
        sentTap?(env)
        task?.send(.string(text)) { [weak self] err in
            if let err { self?.closed("send failed: \(err.localizedDescription)") }
        }
    }

    public func send(media: MediaFrame) {
        sentFrames += 1
        task?.send(.data(media.encoded())) { [weak self] err in
            if let err { self?.closed("send failed: \(err.localizedDescription)") }
        }
    }

    func receive() {
        task?.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let e):
                self.closed(e.localizedDescription)
            case .success(let msg):
                if case .string(let s) = msg, let env = try? Envelope.decode(s) {
                    DispatchQueue.main.async { self.onEvent?(env) }
                } else if case .data(let d) = msg, let m = try? MediaFrame.decode(d) {
                    DispatchQueue.main.async { self.onMedia?(m) }
                }
                self.receive()
            }
        }
    }

    func closed(_ why: String) {
        guard isOpen || task != nil else { return }
        isOpen = false
        task = nil
        DispatchQueue.main.async { [weak self] in
            self?.stopHeartbeat()
            self?.onClose?(why)
        }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        isOpen = true
        DispatchQueue.main.async { [weak self] in
            self?.startHeartbeat()
            self?.onOpen?()
        }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                           didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?)
    {
        let r = reason.map { String(decoding: $0, as: UTF8.self) } ?? ""
        closed("closed (\(closeCode.rawValue))\(r.isEmpty ? "" : ": " + r)")
    }
}
