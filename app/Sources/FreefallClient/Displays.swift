import AppKit
import CoreGraphics
import FreefallCore

public enum Displays {
    /// Active displays in Quartz global points, main display first.
    public static func all() -> [DisplayGeometry] {
        var count: UInt32 = 0
        CGGetActiveDisplayList(0, nil, &count)
        var ids = [CGDirectDisplayID](repeating: 0, count: Int(count))
        CGGetActiveDisplayList(count, &ids, &count)
        let main = CGMainDisplayID()
        return ids.sorted { a, _ in a == main }.map(geometry(for:))
    }

    public static func geometry(for id: CGDirectDisplayID) -> DisplayGeometry {
        let b = CGDisplayBounds(id)
        var scale = 1.0
        if let mode = CGDisplayCopyDisplayMode(id), mode.width > 0 {
            scale = Double(mode.pixelWidth) / Double(mode.width)
        }
        return DisplayGeometry(id: id, x: b.origin.x, y: b.origin.y, widthPt: b.width, heightPt: b.height, scale: scale)
    }

    public static var main: DisplayGeometry { geometry(for: CGMainDisplayID()) }

    public static func containing(_ p: CGPoint) -> DisplayGeometry? { all().first { $0.contains(p.x, p.y) } }

    /// Mapping for a frame of the given display, with the default long-edge cap.
    public static func mapping(for d: DisplayGeometry, maxEdge: Int = 1280) -> Mapping {
        let (w, h) = Mapping.frameSize(widthPt: d.widthPt, heightPt: d.heightPt, scale: d.scale, maxEdge: maxEdge)
        return Mapping(shotW: w, shotH: h, display: d)
    }

    public static func info(_ d: DisplayGeometry) -> DisplayInfo {
        DisplayInfo(id: d.id, widthPt: d.widthPt, heightPt: d.heightPt, scale: d.scale, originX: d.x, originY: d.y)
    }

    /// The NSScreen for a display id.
    public static func screen(for id: CGDirectDisplayID) -> NSScreen? {
        NSScreen.screens.first {
            ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value == id
        }
    }

    /// Quartz global (top-left origin) -> AppKit global (bottom-left of the main screen).
    public static func toAppKit(_ p: CGPoint) -> CGPoint {
        let mainH = CGDisplayBounds(CGMainDisplayID()).height
        return CGPoint(x: p.x, y: mainH - p.y)
    }

    public static var pointer: CGPoint { CGEvent(source: nil)?.location ?? .zero }

    /// A key for a display that survives restarts and reconnections (its id
    /// does not): vendor, model and serial number, or "builtin".
    public static func key(for id: CGDirectDisplayID) -> String {
        CGDisplayIsBuiltin(id) != 0
            ? "builtin"
            : "\(CGDisplayVendorNumber(id))-\(CGDisplayModelNumber(id))-\(CGDisplaySerialNumber(id))"
    }

    /// The connected display a key names, or nil.
    public static func id(forKey key: String) -> CGDirectDisplayID? { all().first { Self.key(for: $0.id) == key }?.id }

    /// The name macOS shows for a display ("Studio Display", "Built-in Retina Display").
    public static func name(for id: CGDirectDisplayID) -> String {
        screen(for: id)?.localizedName ?? (CGDisplayIsBuiltin(id) != 0 ? "Built-in display" : "Display")
    }

    /// The centre of `pid`'s frontmost normal window in Quartz global points,
    /// or nil when it has none on screen. Window bounds only: no pixels, so
    /// it needs no Screen Recording access.
    public static func frontWindowCenter(pid: pid_t) -> CGPoint? {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else { return nil }
        for w in list where (w[kCGWindowOwnerPID as String] as? pid_t) == pid && (w[kCGWindowLayer as String] as? Int) == 0 {
            guard let b = w[kCGWindowBounds as String] as? NSDictionary,
                  let r = CGRect(dictionaryRepresentation: b as CFDictionary), r.width > 1, r.height > 1 else { continue }
            return CGPoint(x: r.midX, y: r.midY)
        }
        return nil
    }
}
