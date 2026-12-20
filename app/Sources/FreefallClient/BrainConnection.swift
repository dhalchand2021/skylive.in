import Foundation
import FreefallCore
import os

/// One WebSocket to the brain (`/v1/session`). Text frames are JSON
/// envelopes, binary frames are media. Callbacks arrive on the main queue.
public final class BrainConnection: NSObject, URLSessionWebSocketDelegate {
    private static let logger = Logger(subsystem: "ai.freefall", category: "BrainConnection")
    public let url: URL
    public var onEvent: ((Envelope) -> Void)?
    public var onMedia: ((MediaFrame) -> Void)?
    public var onOpen: (() -> Void)?
    public var onClose: ((String) -> Void)?
    public var onLog: ((String) -> Void)?
    var task: URLSessionWebSocketTask?
    private var session: URLSession?
    private var pingTimer: Timer?
    private let lock = NSLock()
    private var _isOpen = false
    private var _closed = false
    private var consecutivePingFailures = 0
    private var _sentFrames = 0
    private var _sentEvents = 0
    public var isOpen: Bool { lock.withLock { _isOpen } }
    public var sentFrames: Int { lock.withLock { _sentFrames } }
    public var sentEvents: Int { lock.withLock { _sentEvents } }

    public init(url: URL) { self.url = url }

    deinit {
        session?.invalidateAndCancel()
    }

    private func logError(_ message: String) {
        Self.logger.error("\(message, privacy: .public)")
        guard let onLog else { return }
        DispatchQueue.main.async { onLog(message) }
    }

    public func connect() {
        let t: URLSessionWebSocketTask? = lock.withLock {
            guard !_closed, task == nil else { return nil }
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = .greatestFiniteMagnitude
            cfg.timeoutIntervalForResource = .greatestFiniteMagnitude
            cfg.waitsForConnectivity = false
            let s = session ?? URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
            session = s
            let created = s.webSocketTask(with: url)
            created.maximumMessageSize = 16 << 20
            task = created
            return created
        }
        guard let t else { return }
        t.resume()
        receive()
    }

    public func close() {
        let (t, s): (URLSessionWebSocketTask?, URLSession?) = lock.withLock {
            _closed = true
            _isOpen = false
            let oldTask = task
            let oldSession = session
            task = nil
            session = nil
            return (oldTask, oldSession)
        }
        onEvent = nil
        onMedia = nil
        onOpen = nil
        onClose = nil
        onLog = nil
        stopPingTimer()
        t?.cancel(with: .normalClosure, reason: nil)
        s?.invalidateAndCancel()
    }

    public func send(_ env: Envelope) {
        let text: String
        do {
            text = try env.encoded()
        } catch {
            logError("encode envelope failed (\(env.type)): \(error.localizedDescription)")
            return
        }
        let t: URLSessionWebSocketTask? = lock.withLock {
            guard !_closed, let task else { return nil }
            _sentEvents += 1
            return task
        }
        guard let t else { return }
        t.send(.string(text)) { [weak self] err in
            if let err {
                self?.logError("send failed (\(env.type)): \(err.localizedDescription)")
                self?.closed("send failed: \(err.localizedDescription)")
            }
        }
    }

    public func send(media: MediaFrame) {
        let t: URLSessionWebSocketTask? = lock.withLock {
            guard !_closed, let task else { return nil }
            _sentFrames += 1
            return task
        }
        guard let t else { return }
        t.send(.data(media.encoded())) { [weak self] err in
            if let err {
                self?.logError("send media failed: \(err.localizedDescription)")
                self?.closed("send failed: \(err.localizedDescription)")
            }
        }
    }

    func receive() {
        let t = lock.withLock { _closed ? nil : task }
        t?.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case .failure(let e):
                self.closed(e.localizedDescription)
            case .success(let msg):
                self.lock.withLock { self.consecutivePingFailures = 0 }
                switch msg {
                case .string(let s):
                    do {
                        let env = try Envelope.decode(s)
                        DispatchQueue.main.async { self.onEvent?(env) }
                    } catch {
                        self.logError("decode envelope failed: \(error.localizedDescription)")
                    }
                case .data(let d):
                    do {
                        let m = try MediaFrame.decode(d)
                        DispatchQueue.main.async { self.onMedia?(m) }
                    } catch {
                        self.logError("decode media frame failed: \(error.localizedDescription)")
                    }
                @unknown default:
                    self.logError("received unknown websocket message kind")
                }
                self.receive()
            }
        }
    }

    private func sendPing() {
        let t = lock.withLock { (_closed || !_isOpen) ? nil : task }
        t?.sendPing { [weak self] err in
            guard let self else { return }
            if let err {
                let failures: Int = self.lock.withLock {
                    self.consecutivePingFailures += 1
                    return self.consecutivePingFailures
                }
                if failures >= 2 {
                    self.closed("ping failed: \(err.localizedDescription)")
                }
            } else {
                self.lock.withLock { self.consecutivePingFailures = 0 }
            }
        }
    }

    private func stopPingTimer() {
        if Thread.isMainThread {
            pingTimer?.invalidate()
            pingTimer = nil
        } else {
            DispatchQueue.main.async { [weak self] in
                self?.pingTimer?.invalidate()
                self?.pingTimer = nil
            }
        }
    }

    func closed(_ why: String) {
        let s: URLSession? = lock.withLock {
            guard !_closed, (_isOpen || task != nil) else { return nil }
            _closed = true
            _isOpen = false
            task = nil
            let oldSession = session
            session = nil
            return oldSession
        }
        guard let s else { return }
        stopPingTimer()
        s.invalidateAndCancel()
        DispatchQueue.main.async { self.onClose?(why) }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        let shouldNotify = lock.withLock { () -> Bool in
            guard !_closed else { return false }
            _isOpen = true
            return true
        }
        guard shouldNotify else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self, self.isOpen else { return }
            self.pingTimer?.invalidate()
            self.pingTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
                self?.sendPing()
            }
            self.onOpen?()
        }
    }

    public func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                           didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?)
    {
        let r = reason.map { String(decoding: $0, as: UTF8.self) } ?? ""
        closed("closed (\(closeCode.rawValue))\(r.isEmpty ? "" : ": " + r)")
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        closed(error?.localizedDescription ?? "connection closed")
    }
}
