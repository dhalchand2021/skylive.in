import Darwin
import Foundation
import FreefallCore

/// Starts the local brain when nothing listens on the brain port, and stops it
/// when the app quits. Keys come in as environment variables for the child
/// only (never arguments, files, logs or the WebSocket), and are read from the
/// Keychain only when this class starts or checks its own brain: a brain
/// someone else runs never gets them. Output goes to
/// ~/Library/Logs/Freefall/brain.log. The child exits when the app goes away
/// (its stdin closes), so a crash never leaves a brain with stale keys behind.
public final class BrainProcess {
    public enum Outcome: Equatable {
        case alreadyRunning  // someone else's brain answered; we use it as is
        case started
        case failed(String)  // plain words for the UI
    }

    private let stateLock = NSLock()
    private var _process: Process?
    private var _spec: String?
    private var _keysPrint: Int?
    private var _stdinPipe: Pipe?
    public var process: Process? { stateLock.withLock { _process } }
    public var spec: String? { stateLock.withLock { _spec } }
    var keysPrint: Int? { stateLock.withLock { _keysPrint } }
    public var startTimeout: TimeInterval = 25
    /// Overrides for tests; the app uses the defaults.
    public var install: BrainLaunch.Install? = BrainProcess.readInstall()
    public var bundlePath = Bundle.main.bundlePath
    public var logURL = BrainProcess.defaultLogURL
    public var baseEnvironment = ProcessInfo.processInfo.environment
    let queue = DispatchQueue(label: "ai.freefall.brain")

    public static var defaultLogURL: URL {
        let dir = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Logs/Freefall")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("brain.log")
    }

    /// ~/Library/Application Support/Freefall/brain.json, written by `make app`.
    public static var installURL: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Freefall/brain.json")
    }

    public static func readInstall() -> BrainLaunch.Install? {
        guard let d = try? Data(contentsOf: installURL) else { return nil }
        return try? JSONDecoder().decode(BrainLaunch.Install.self, from: d)
    }

    static var uvCandidates: [String] {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return [home + "/.local/bin/uv", "/opt/homebrew/bin/uv", "/usr/local/bin/uv", home + "/.cargo/bin/uv"]
    }

    public init() {}

    public var running: Bool { stateLock.withLock { _process?.isRunning == true } }

    /// True when something accepts TCP connections on host:port (IPv4 or IPv6).
    public static func listening(host: String, port: Int) -> Bool {
        let cleaned = (host.hasPrefix("[") && host.hasSuffix("]")) ? String(host.dropFirst().dropLast()) : host
        var hints = addrinfo()
        hints.ai_socktype = SOCK_STREAM
        hints.ai_family = AF_UNSPEC
        var res: UnsafeMutablePointer<addrinfo>?
        guard getaddrinfo(cleaned, String(port), &hints, &res) == 0, let head = res else {
            return false
        }
        defer { freeaddrinfo(head) }
        var cur: UnsafeMutablePointer<addrinfo>? = head
        while let info = cur {
            let fd = socket(info.pointee.ai_family, info.pointee.ai_socktype, info.pointee.ai_protocol)
            if fd >= 0 {
                let connected = connect(fd, info.pointee.ai_addr, info.pointee.ai_addrlen) == 0
                close(fd)
                if connected { return true }
            }
            cur = info.pointee.ai_next
        }
        return false
    }

    static func combinedSpec(provider: String, decider: String?, grounder: String?) -> String {
        let d = decider ?? ""
        let g = grounder ?? ""
        if d.isEmpty && g.isEmpty { return provider }
        return [provider, d, g].joined(separator: "|")
    }

    /// Make sure a brain answers at `brainURL`. Starts one with `providerSpec`
    /// when the URL is local and nothing listens; restarts our own child when
    /// the spec or a key changed. `keys` (the Keychain read) is called only for
    /// a brain this object starts or already owns. Calls `done` on the main queue.
    public func ensure(brainURL: String, providerSpec: String,
                       deciderSpec: String? = nil, grounderSpec: String? = nil,
                       keys: @escaping () -> [String: String],
                       done: @escaping (Outcome) -> Void) {
        guard let ep = BrainLaunch.localEndpoint(brainURL) else {
            DispatchQueue.main.async { done(.alreadyRunning) }  // remote brain: not ours to start
            return
        }
        let targetSpec = Self.combinedSpec(provider: providerSpec, decider: deciderSpec, grounder: grounderSpec)
        queue.async { [self] in
            var current: [String: String]?
            if running {
                let k = keys()
                current = k
                let (currentSpec, currentKeysPrint) = stateLock.withLock { (_spec, _keysPrint) }
                if currentSpec != targetSpec || currentKeysPrint != BrainLaunch.fingerprint(k) { stopNow() }
            }
            if Self.listening(host: ep.host, port: ep.port) {
                let mine = running
                DispatchQueue.main.async { done(mine ? .started : .alreadyRunning) }
                return
            }
            let outcome = start(host: ep.host, port: ep.port, providerSpec: providerSpec,
                                deciderSpec: deciderSpec, grounderSpec: grounderSpec,
                                keys: current ?? keys())
            DispatchQueue.main.async { done(outcome) }
        }
    }

    static let maxLogBytes: UInt64 = 2 * 1024 * 1024

    /// Append to the owner-only log (0600), truncating only if it exceeds `maxBytes`.
    static func openLogHandle(at log: URL, maxBytes: UInt64 = maxLogBytes) -> FileHandle? {
        let fm = FileManager.default
        try? fm.createDirectory(at: log.deletingLastPathComponent(), withIntermediateDirectories: true)
        let shouldTruncate: Bool
        if fm.fileExists(atPath: log.path),
           let attrs = try? fm.attributesOfItem(atPath: log.path),
           let size = attrs[.size] as? UInt64 {
            shouldTruncate = size > maxBytes
        } else {
            shouldTruncate = !fm.fileExists(atPath: log.path)
        }
        if shouldTruncate {
            fm.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        } else {
            try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: log.path)
        }
        guard let h = try? FileHandle(forWritingTo: log) else { return nil }
        _ = try? h.seekToEnd()
        return h
    }

    func start(host: String, port: Int, providerSpec: String,
               deciderSpec: String? = nil, grounderSpec: String? = nil,
               keys: [String: String]) -> Outcome {
        let cmd: BrainLaunch.Command
        do {
            cmd = try BrainLaunch.command(
                install: install ?? Self.readInstall(), bundlePath: bundlePath, uvCandidates: Self.uvCandidates,
                host: host, port: port, providerSpec: providerSpec,
                deciderSpec: deciderSpec, grounderSpec: grounderSpec,
                exists: { FileManager.default.fileExists(atPath: $0) })
        } catch {
            return .failed(BrainLaunch.notInstalledMessage)
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: cmd.executable)
        p.arguments = cmd.arguments
        p.environment = BrainLaunch.childEnvironment(base: baseEnvironment, keys: keys)
        let logHandle = Self.openLogHandle(at: logURL)
        if let logHandle {
            p.standardOutput = logHandle
            p.standardError = logHandle
        }
        defer { try? logHandle?.close() }
        let pipe = Pipe()  // we keep the write end; it closes when this app exits
        p.standardInput = pipe
        do {
            try p.run()
        } catch {
            return .failed("Could not start the local service (\(cmd.executable)): \(error.localizedDescription)")
        }
        stateLock.withLock {
            _process = p
            _spec = Self.combinedSpec(provider: providerSpec, decider: deciderSpec, grounder: grounderSpec)
            _keysPrint = BrainLaunch.fingerprint(keys)
            _stdinPipe = pipe
        }
        let deadline = Date().addingTimeInterval(startTimeout)
        while Date() < deadline {
            if Self.listening(host: host, port: port) { return .started }
            if !p.isRunning { break }
            Thread.sleep(forTimeInterval: 0.2)
        }
        let tail = BrainLaunch.redact(logTail(), secrets: Array(keys.values))
        stopNow()
        return .failed(BrainLaunch.explain(logTail: tail, port: port))
    }

    /// The app went away without quitting cleanly (tests only): close the
    /// brain's stdin as a crash would, and forget the child.
    func simulateAppExit() {
        let pipe: Pipe? = stateLock.withLock {
            let old = _stdinPipe
            _stdinPipe = nil
            return old
        }
        try? pipe?.fileHandleForWriting.close()
    }

    func logTail(bytes: Int = 4000) -> String {
        guard let d = try? Data(contentsOf: logURL) else { return "" }
        return String(decoding: d.suffix(bytes), as: UTF8.self)
    }

    func stopNow() {
        let (p, pipe): (Process?, Pipe?) = stateLock.withLock { (_process, _stdinPipe) }
        guard let p else { return }
        if p.isRunning {
            p.terminate()
            let deadline = Date().addingTimeInterval(3)
            while p.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if p.isRunning {
                kill(p.processIdentifier, SIGKILL)
                let killDeadline = Date().addingTimeInterval(1)
                while p.isRunning, Date() < killDeadline { Thread.sleep(forTimeInterval: 0.05) }
            }
        }
        try? pipe?.fileHandleForWriting.close()
        stateLock.withLock {
            if _stdinPipe === pipe { _stdinPipe = nil }
            if _process === p {
                _process = nil
                _spec = nil
                _keysPrint = nil
            }
        }
    }

    /// Stop the brain we started (no-op for a brain someone else runs).
    public func stop() { queue.sync { stopNow() } }
}
