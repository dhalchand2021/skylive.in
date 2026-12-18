import AudioToolbox
import CoreAudio
import Foundation

/// All calls and notifications run on the main queue, never on the microphone tap.
protocol OutputVolume {
    var defaultOutput: AudioDeviceID? { get }
    func isMuted(_ device: AudioDeviceID) -> Bool?
    func volume(_ device: AudioDeviceID) -> Float?
    func setVolume(_ value: Float, on device: AudioDeviceID) -> Bool
    func observeRoute(_ changed: @escaping () -> Void) -> (() -> Void)?
}

final class OutputDucking {
    private let output: OutputVolume
    private struct Adjustment {
        let device: AudioDeviceID
        let original: Float
        let target: Float
        let applied: Float?
        let cancel: () -> Void
    }
    private var active: Adjustment?

    init(_ output: OutputVolume = SystemOutput()) { self.output = output }

    func begin(limit: Int?) {
        guard active == nil, let limit, (1...99).contains(limit),
              let device = output.defaultOutput, output.isMuted(device) == false,
              let original = output.volume(device), original <= 1 else { return }
        let target = Float(limit) / 100
        guard original > target, let cancel = output.observeRoute({ [weak self] in
            guard let self, let current = self.active, current.device != self.output.defaultOutput else { return }
            self.end()
        }) else { return }
        guard output.defaultOutput == device, output.setVolume(target, on: device) else {
            cancel()
            return
        }
        // A device may round to a hardware step, or still report the old value.
        let readback = output.volume(device)
        active = Adjustment(device: device, original: original, target: target,
                            applied: readback == original ? nil : readback, cancel: cancel)
    }

    func end() {
        guard let current = active else { return }
        active = nil
        current.cancel()
        // Restore only our own change, even when a different device is now
        // the default. Never write mute, including when the user muted mid-talk.
        guard let volume = output.volume(current.device) else { return }
        if let applied = current.applied {
            guard volume == applied else { return }
        } else {
            // Core Audio writes can be asynchronous. A very short press can
            // finish before the first write lands. Queue the restore after it.
            // Allow a single rounding step on a 100-level output.
            guard volume == current.original || abs(volume - current.target) < 0.01 else { return }
        }
        _ = output.setVolume(current.original, on: current.device)
    }

    deinit { end() }
}

private struct SystemOutput: OutputVolume {
    private let system = AudioObjectID(kAudioObjectSystemObject)
    private var route: AudioObjectPropertyAddress {
        .init(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
              mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    }
    private func control(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        .init(mSelector: selector, mScope: kAudioDevicePropertyScopeOutput, mElement: kAudioObjectPropertyElementMain)
    }

    private func read<T: Numeric & BitwiseCopyable>(_ id: AudioObjectID, _ property: AudioObjectPropertyAddress) -> T? {
        var address = property
        var value: T = 0
        var size = UInt32(MemoryLayout<T>.size)
        guard AudioObjectGetPropertyData(id, &address, 0, nil, &size, &value) == noErr,
              size == MemoryLayout<T>.size else { return nil }
        return value
    }

    var defaultOutput: AudioDeviceID? {
        guard let device: AudioDeviceID = read(system, route), device != kAudioObjectUnknown else { return nil }
        return device
    }

    func isMuted(_ device: AudioDeviceID) -> Bool? {
        let muted: UInt32? = read(device, control(kAudioDevicePropertyMute))
        return muted.map { $0 != 0 }
    }

    func volume(_ device: AudioDeviceID) -> Float? {
        read(device, control(kAudioHardwareServiceDeviceProperty_VirtualMainVolume))
    }

    func setVolume(_ value: Float, on device: AudioDeviceID) -> Bool {
        var address = control(kAudioHardwareServiceDeviceProperty_VirtualMainVolume)
        var writable = DarwinBoolean(false)
        guard AudioObjectIsPropertySettable(device, &address, &writable) == noErr, writable.boolValue else { return false }
        var scalar = value
        return AudioObjectSetPropertyData(device, &address, 0, nil, UInt32(MemoryLayout<Float>.size), &scalar) == noErr
    }

    func observeRoute(_ changed: @escaping () -> Void) -> (() -> Void)? {
        var address = route
        let listener: AudioObjectPropertyListenerBlock = { _, _ in changed() }
        guard AudioObjectAddPropertyListenerBlock(system, &address, .main, listener) == noErr else { return nil }
        return { AudioObjectRemovePropertyListenerBlock(system, &address, .main, listener) }
    }
}
