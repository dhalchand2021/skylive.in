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
    private let lock = NSLock()
    var task: URLSessionWebSocketTask?
    var session: URLSession?
    private var _isOpen = false
    public var isOpen: Bool { lock.withLock { _isOpen } }
    public private(set) var sentFrames = 0
    public private(set) var sentEvents = 0

    public init(url: URL) { self.url = url }

    /// Ephemeral session configuration. Loopback brain sockets bypass system
    /// proxies (matching `BrainProcess.probe` and Python `ws_proxy`); remote
    /// sockets keep the system proxy.
    static func sessionConfiguration(for url: URL) -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        if let host = url.host {
            let trimmed = host.hasSuffix(".") ? String(host.dropLast()) : host
            if Disclosure.isLoopback(host: trimmed) {
                config.connectionProxyDictionary = [:]
            }
        }
        return config
    }

    public func connect() {
        let (oldTask, oldSession, newTask) = lock.withLock { () -> (URLSessionWebSocketTask?, URLSession?, URLSessionWebSocketTask) in
            let oldTask = task
            let oldSession = session
            _isOpen = false
            let s = URLSession(configuration: Self.sessionConfiguration(for: url), delegate: self, delegateQueue: nil)
            let t = s.webSocketTask(with: url)
            t.maximumMessageSize = 16 << 20
            session = s
            task = t
            return (oldTask, oldSession, t)
        }
        oldTask?.cancel(with: .normalClosure, reason: nil)
        oldSession?.invalidateAndCancel()
        newTask.resume()
        receive(on: newTask)
    }

    public func close() {
        let (t, s) = lock.withLock { () -> (URLSessionWebSocketTask?, URLSession?) in
            let t = task
            let s = session
            task = nil
            session = nil
            _isOpen = false
            return (t, s)
        }
        t?.cancel(with: .normalClosure, reason: nil)
        s?.invalidateAndCancel()
    }

    /// Tests read outgoing events here (no socket needed).
    var sentTap: ((Envelope) -> Void)?

    public func send(_ env: Envelope) {
        guard let text = try? env.encoded() else { return }
        sentEvents += 1
        sentTap?(env)
        guard let t = lock.withLock({ task }) else { return }
        t.send(.string(text)) { [weak self] err in
            if let err { self?.closed("send failed: \(err.localizedDescription)", for: t) }
        }
    }

    public func send(media: MediaFrame) {
        sentFrames += 1
        guard let t = lock.withLock({ task }) else { return }
        t.send(.data(media.encoded())) { [weak self] err in
            if let err { self?.closed("send failed: \(err.localizedDescription)", for: t) }
        }
    }

    func receive(on t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let e):
                self.closed(e.localizedDescription, for: t)
            case .success(let msg):
                if case .string(let s) = msg, let env = try? Envelope.decode(s) {
                    DispatchQueue.main.async { self.onEvent?(env) }
                } else if case .data(let d) = msg, let m = try? MediaFrame.decode(d) {
                    DispatchQueue.main.async { self.onMedia?(m) }
                }
                if self.lock.withLock({ self.task === t }) { self.receive(on: t) }
            }
        }
    }

    func closed(_ why: String, for activeTask: URLSessionWebSocketTask? = nil) {
        let (fire, s) = lock.withLock { () -> (Bool, URLSession?) in
            if let activeTask, task !== activeTask { return (false, nil) }
            guard _isOpen || task != nil else { return (false, nil) }
            _isOpen = false
            task = nil
            let old = session
            session = nil
            return (true, old)
        }
        guard fire else { return }
        s?.invalidateAndCancel()
        DispatchQueue.main.async { self.onClose?(why) }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        let opened = lock.withLock { () -> Bool in
            guard task === webSocketTask else { return false }
            _isOpen = true
            return true
        }
        guard opened else { return }
        DispatchQueue.main.async { self.onOpen?() }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                           didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?)
    {
        let r = reason.map { String(decoding: $0, as: UTF8.self) } ?? ""
        closed("closed (\(closeCode.rawValue))\(r.isEmpty ? "" : ": " + r)", for: webSocketTask)
    }
}
