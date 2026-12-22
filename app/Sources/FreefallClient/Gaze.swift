import Foundation
import FreefallCore

public enum GazeSource: String, CaseIterable {
    case off, beam, fovea, udp

    public var title: String {
        switch self {
        case .off: return "Off"
        case .beam: return "Beam Eye Tracker"
        case .fovea: return "Fovea Gaze"
        case .udp: return "Local UDP"
        }
    }

    public var setup: String {
        switch self {
        case .off: return ""
        case .beam: return "Open Beam 2.6.12 or later and calibrate it. Run make beam once if the SDK is missing."
        case .fovea: return "Calibrate in Fovea Gaze and turn on Local Gaze Output (UDP). You can leave its halo off."
        case .udp: return "Send [Unix seconds, x, y] in global screen points to 127.0.0.1 on UDP port 8766."
        }
    }

    var waiting: String {
        if self == .fovea {
            return "Waiting for gaze in the shared area. Check Local Gaze Output (UDP) in Fovea Gaze."
        }
        return "Waiting for a reliable gaze point in the shared area"
    }
}

/// Samples arrive over a private pipe from the local tracker, even when
/// the user runs the brain on another computer. Never put them in logs.
struct GazeSample {
    let time: Double
    let x: Double
    let y: Double

    init?(_ line: String) {
        guard let a = try? JSONDecoder().decode([Double].self, from: Data(line.utf8)), a.count == 3 else { return nil }
        (time, x, y) = (a[0], a[1], a[2])
    }

    func pixel(in mapping: Mapping, now: Double, mask: [[Int]]?, radius: Int = 16, stack: () -> [StackedWindow]?) -> [Int]? {
        guard (0...0.35).contains(now - time), let p = mapping.toShot(x, y) else { return nil }
        if let mask {
            // Keep the whole ring inside the exact mask
            // used to encode this frame, including on subsequent idle updates.
            guard mask.contains(where: { r in
                p.x - radius >= r[0] && p.x + radius <= r[0] + r[2] &&
                p.y - radius >= r[1] && p.y + radius <= r[1] + r[3]
            }), stack()?.first(where: { $0.contains(x, y) })?.isTarget == true else { return nil }
        }
        return [p.x, p.y, radius]
    }
}

/// The helper inherits no provider keys and dies on a broken stdout pipe.
final class GazeReader {
    private let process = Process()
    private(set) var sample: GazeSample?
    private(set) var failure: String?

    func start(_ source: GazeSource) {
        guard source != .off else { return }
        let path = Bundle.main.bundlePath.hasSuffix(".app") ? Bundle.main.bundlePath : CommandLine.arguments[0]
        let root = BrainLaunch.rootNextTo(bundlePath: path)
        let local = root + "/.venv/bin/python"
        let python = [BrainProcess.readInstall()?.python, local].compactMap { $0 }
            .first { FileManager.default.isExecutableFile(atPath: $0) }
        guard let python else {
            failure = "Freefall cannot find Python. Run make app in the Freefall folder."
            return
        }
        let pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-I", "-m", "freefall.capture.gaze", source.rawValue]
        process.environment = ProcessInfo.processInfo.environment.filter {
            ["HOME", "USER", "TMPDIR", "LANG", "PATH"].contains($0.key)
        }
        process.standardOutput = pipe
        process.standardInput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        let message = source == .beam
            ? "Beam unavailable. Run make beam in the Freefall folder, then turn gaze sharing off and on."
            : "Local tracker unavailable. Check UDP port 8766, then turn gaze sharing off and on."
        do { try process.run() } catch { failure = message; return }
        Task { @MainActor [weak self] in
            do {
                for try await line in pipe.fileHandleForReading.bytes.lines {
                    guard let self else { return }
                    self.sample = GazeSample(line)
                }
            } catch {}
            self?.sample = nil
            self?.failure = message
        }
    }

    func stop() {
        if process.isRunning { process.terminate() }
    }

    deinit { stop() }
}

extension ClientSession {
    /// Adjust the local preview and the next model image without reconnecting.
    public func setGazeCircle(show: Bool, radius: Int) {
        showGazeCircle = show
        gazeRadius = GazeRing.clamp(radius)
        if !show { gazePreview?.hide() }
        lastGazeSent = -1
    }

    func clearGazeFrame() {
        gazeFrame = nil
        gazePreview?.hide()
    }

    func negotiateGaze(_ c: SessionCreated) {
        guard config.captureEnabled, config.gazeSource != .off, gazeReader == nil else { return }
        guard c.gaze == true else {
            events.gazeStatus("This brain does not support gaze. Update it and reconnect.")
            return
        }
        let reader = GazeReader()
        gazeReader = reader
        reader.start(config.gazeSource)
        // ScreenCaptureKit can stop producing frames on a still screen.
        // Refresh just the hint for the same seq, never the observation clock.
        let timer = Timer(timeInterval: 0.1, repeats: true) { [weak self] _ in
            guard let self, self.connection.isOpen, let f = self.gazeFrame else { return }
            let now = self.clock.now()
            let due = now - self.lastGazeSent >= 0.24
            guard due || self.showGazeCircle else { return }
            let pixel = self.gazePixel(f)
            guard due else { return }
            var meta = f.meta
            meta.gaze = pixel
            self.send(EventType.mediaFrameMeta, meta)
            self.lastGazeSent = now
        }
        RunLoop.main.add(timer, forMode: .common)
        gazeTimer = timer
    }

    func gazePixel(_ frame: CapturedFrame) -> [Int] {
        guard let reader = gazeReader else { return [] }
        let pixel: [Int]?
        if stopped || (config.captureMode == .app && frame.maskRects == nil) {
            pixel = nil
        } else {
            pixel = reader.sample?.pixel(in: frame.mapping, now: Date().timeIntervalSince1970, mask: frame.maskRects, radius: gazeRadius) {
                guard let id = self.capturer?.bound, ProcessIdentity.of(id.pid) == id else { return nil }
                return Executor.windowStack(for: id.pid)
            }
        }
        if showGazeCircle, let pixel {
            gazePreview?.show(pixel, in: frame.mapping)
        } else {
            gazePreview?.hide()
        }
        let status = reader.failure ?? (pixel != nil ? "Sharing gaze on the captured screen" : config.gazeSource.waiting)
        if lastGazeStatus != status {
            lastGazeStatus = status
            events.gazeStatus(status)
        }
        return pixel ?? []
    }
}
