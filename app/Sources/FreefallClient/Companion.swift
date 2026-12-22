import AppKit
import CoreAudio
import Foundation
import FreefallCore
import ServiceManagement

// MARK: - Copy the answer

/// Where Copy writes. The app uses the general pasteboard; tests use a fake.
public protocol PasteboardWriting: AnyObject {
    func write(_ text: String) -> Bool
}

/// The real pasteboard (NSPasteboard.general).
///
/// It writes for Copy, and it can save and restore its contents for the paste
/// path (TextInjection): the user's own clipboard is put back after the text
/// was pasted.
public final class SystemPasteboard: PasteboardWriting, PasteboardAccess {
    private let pasteboard: NSPasteboard

    public init() {
        self.pasteboard = .general
    }

    /// A pasteboard of its own; the tests use a named pasteboard so they never
    /// touch the user's clipboard.
    public init(_ pasteboard: NSPasteboard) {
        self.pasteboard = pasteboard
    }

    public func write(_ text: String) -> Bool {
        pasteboard.clearContents()
        return pasteboard.setString(text, forType: .string)
    }

    public var string: String? {
        pasteboard.string(forType: .string)
    }

    /// Copy every type of every pasteboard item, so a restored clipboard still holds
    /// the user's content with the types the source app wrote it with (a copied image
    /// has to stay a PNG, not become an anonymous blob).
    public func save() -> [Data] {
        var snapshots: [Data] = []
        for item in pasteboard.pasteboardItems ?? [] {
            // Sorted so the snapshot of the same clipboard is stable.
            for type in item.types.sorted(by: { $0.rawValue < $1.rawValue }) {
                guard let data = item.data(forType: type) else { continue }
                snapshots.append(Self.frame(type: type.rawValue, data: data))
            }
            // An empty type marks the end of one pasteboard item, so the item
            // grouping of the original clipboard survives the round trip.
            snapshots.append(Self.frame(type: "", data: Data()))
        }
        return snapshots
    }

    public func set(_ text: String) {
        pasteboard.clearContents()
        pasteboard.setString(text, forType: .string)
    }

    public func restore(_ items: [Data]) {
        pasteboard.clearContents()
        // Nothing was saved: the clipboard was empty, so it is empty again.
        guard !items.isEmpty else { return }
        var objects: [NSPasteboardItem] = []
        var current = NSPasteboardItem()
        var currentTypes = 0
        for snapshot in items {
            guard let (type, data) = Self.unframe(snapshot) else { continue }
            if type.isEmpty {
                if currentTypes > 0 { objects.append(current) }
                current = NSPasteboardItem()
                currentTypes = 0
                continue
            }
            current.setData(data, forType: NSPasteboard.PasteboardType(type))
            currentTypes += 1
        }
        if currentTypes > 0 { objects.append(current) }
        if !objects.isEmpty { pasteboard.writeObjects(objects) }
    }

    /// One snapshot of a pasteboard type and its data.
    ///
    /// The type travels with the data so the restore can write the content back with
    /// the same pasteboard types; a bare `Data` blob would lose, say, the PNG type of
    /// a copied image and the restored clipboard would no longer paste as an image.
    private static func frame(type: String, data: Data) -> Data {
        let typeBytes = Array(type.utf8)
        var bytes: [UInt8] = []
        bytes.append(contentsOf: bigEndian(UInt32(typeBytes.count)))
        bytes.append(contentsOf: typeBytes)
        bytes.append(contentsOf: bigEndian(UInt32(data.count)))
        bytes.append(contentsOf: data)
        return Data(bytes)
    }

    private static func unframe(_ snapshot: Data) -> (type: String, data: Data)? {
        let bytes = [UInt8](snapshot)
        var cursor = 0
        guard let typeLength = readUInt32(bytes, &cursor) else { return nil }
        let typeCount = Int(typeLength)
        guard typeCount <= bytes.count - cursor else { return nil }
        let typeBytes = Array(bytes[cursor..<(cursor + typeCount)])
        cursor += typeCount
        guard let dataLength = readUInt32(bytes, &cursor) else { return nil }
        let dataCount = Int(dataLength)
        guard dataCount <= bytes.count - cursor else { return nil }
        let dataBytes = Array(bytes[cursor..<(cursor + dataCount)])
        return (String(decoding: typeBytes, as: UTF8.self), Data(dataBytes))
    }

    private static func bigEndian(_ value: UInt32) -> [UInt8] {
        [UInt8((value >> 24) & 0xff), UInt8((value >> 16) & 0xff), UInt8((value >> 8) & 0xff), UInt8(value & 0xff)]
    }

    private static func readUInt32(_ bytes: [UInt8], _ cursor: inout Int) -> UInt32? {
        guard bytes.count - cursor >= 4 else { return nil }
        let value = (UInt32(bytes[cursor]) << 24) | (UInt32(bytes[cursor + 1]) << 16)
            | (UInt32(bytes[cursor + 2]) << 8) | UInt32(bytes[cursor + 3])
        cursor += 4
        return value
    }
}

public enum AnswerActions {
    /// Copy keeps the answer exactly as said (line breaks included).
    @discardableResult
    public static func copy(_ text: String, to pasteboard: PasteboardWriting) -> Bool {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return false }
        return pasteboard.write(t)
    }
}

// MARK: - Microphone choice

/// Lists audio input devices. Listing never opens a microphone.
public protocol AudioInputListing {
    func inputDevices() -> [AudioInputDevice]
}

public final class CoreAudioInputs: AudioInputListing {
    public init() {}

    public func inputDevices() -> [AudioInputDevice] {
        var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal,
                                              mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size) == noErr else { return [] }
        var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &ids) == noErr else { return [] }
        return ids.compactMap { id in
            guard Self.inputChannels(id) > 0, let uid = Self.string(id, kAudioDevicePropertyDeviceUID),
                  let name = Self.string(id, kAudioObjectPropertyName) else { return nil }
            return AudioInputDevice(id: id, uid: uid, name: name)
        }
    }

    static func string(_ id: AudioDeviceID, _ selector: AudioObjectPropertySelector) -> String? {
        var addr = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var value: Unmanaged<CFString>?
        var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        guard AudioObjectGetPropertyData(id, &addr, 0, nil, &size, &value) == noErr, let v = value else { return nil }
        return v.takeRetainedValue() as String
    }

    static func inputChannels(_ id: AudioDeviceID) -> Int {
        var addr = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreamConfiguration, mScope: kAudioDevicePropertyScopeInput,
                                              mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(id, &addr, 0, nil, &size) == noErr, size > 0 else { return 0 }
        let raw = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { raw.deallocate() }
        guard AudioObjectGetPropertyData(id, &addr, 0, nil, &size, raw) == noErr else { return 0 }
        let list = UnsafeMutableAudioBufferListPointer(raw.assumingMemoryBound(to: AudioBufferList.self))
        return list.reduce(0) { $0 + Int($1.mNumberChannels) }
    }
}

// MARK: - Launch at login

/// The login item switch. The app uses SMAppService.mainApp; tests use a fake.
public protocol LoginItemService: AnyObject {
    var state: LoginItemState { get }
    func register() throws
    func unregister() throws
}

public enum LoginItemState: Equatable { case off, on, needsApproval, unavailable }

public final class MainAppLoginItem: LoginItemService {
    public init() {}
    public var state: LoginItemState {
        switch SMAppService.mainApp.status {
        case .enabled: return .on
        case .requiresApproval: return .needsApproval
        case .notRegistered: return .off
        case .notFound: return .unavailable
        @unknown default: return .off
        }
    }
    public func register() throws { try SMAppService.mainApp.register() }
    public func unregister() throws { try SMAppService.mainApp.unregister() }
}

/// Launch at login, off by default: nothing is registered until the user
/// turns the Settings toggle on. The service is the source of truth.
public final class LaunchAtLogin {
    let service: LoginItemService
    public private(set) var lastError: String?

    public init(service: LoginItemService = MainAppLoginItem()) { self.service = service }

    public var isOn: Bool { service.state == .on || service.state == .needsApproval }

    /// One plain line for Settings, or nil when there is nothing to say.
    public var note: String? {
        if let lastError { return lastError }
        switch service.state {
        case .needsApproval: return "Approve Freefall in System Settings > General > Login Items."
        case .unavailable: return "Available once Freefall runs as an app from its bundle."
        default: return nil
        }
    }

    @discardableResult
    public func set(_ on: Bool) -> Bool {
        lastError = nil
        do {
            if on, !isOn { try service.register() }
            if !on, isOn { try service.unregister() }
            return true
        } catch {
            lastError = on ? "Could not turn on launch at login." : "Could not turn off launch at login."
            return false
        }
    }
}
