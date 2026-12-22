import CoreGraphics
import Foundation

/// A display in Quartz global points: origin at the main display's top-left,
/// Y down, secondary displays offset by their bounds origin (can be negative).
public struct DisplayGeometry: Equatable, Sendable, Codable {
    public var id: UInt32
    public var x: Double
    public var y: Double
    public var widthPt: Double
    public var heightPt: Double
    public var scale: Double

    public init(id: UInt32, x: Double, y: Double, widthPt: Double, heightPt: Double, scale: Double) {
        self.id = id
        self.x = x
        self.y = y
        self.widthPt = widthPt
        self.heightPt = heightPt
        self.scale = scale
    }

    public var bounds: CGRect { CGRect(x: x, y: y, width: widthPt, height: heightPt) }

    public func contains(_ gx: Double, _ gy: Double) -> Bool {
        gx >= x && gx < x + widthPt && gy >= y && gy < y + heightPt
    }

    /// Intersect `rect` (Quartz global points) with this display, producing a
    /// display-like geometry for a cropped frame. Nil when smaller than `minSize`.
    public func cropped(to rect: CGRect, minSize: Double = 4) -> DisplayGeometry? {
        let clipped = bounds.intersection(rect.standardized)
        guard !clipped.isNull, clipped.width >= minSize, clipped.height >= minSize else { return nil }
        return DisplayGeometry(id: id, x: clipped.minX, y: clipped.minY, widthPt: clipped.width, heightPt: clipped.height, scale: scale)
    }

    /// Convert a Quartz global point (top-left origin) to AppKit screen
    /// coordinates (bottom-left origin of the main display).
    public static func quartzToAppKit(_ gx: Double, _ gy: Double, mainHeight: Double) -> (Double, Double) {
        (gx, mainHeight - gy)
    }
}

/// Screenshot pixels <-> Quartz global points. Pure math; mirrors `act/mapping.py`.
/// Retina is handled by mapping to points, never backing pixels.
public struct Mapping: Equatable, Sendable {
    public var shotW: Int
    public var shotH: Int
    public var display: DisplayGeometry

    public init(shotW: Int, shotH: Int, display: DisplayGeometry) {
        self.shotW = max(1, shotW)
        self.shotH = max(1, shotH)
        self.display = display
    }

    /// Size of a frame whose long edge is capped at `maxEdge` pixels.
    public static func frameSize(widthPt: Double, heightPt: Double, scale: Double, maxEdge: Int = 1280) -> (Int, Int) {
        let pw = widthPt * scale, ph = heightPt * scale
        let long = max(pw, ph)
        let k = long > Double(maxEdge) ? Double(maxEdge) / long : 1.0
        return (max(1, Int((pw * k).rounded())), max(1, Int((ph * k).rounded())))
    }

    /// Mapping for a cropped region (Quartz global points) on `display`.
    public static func forRegion(_ region: CGRect, on display: DisplayGeometry, maxEdge: Int = 1280, minSize: Double = 4) -> Mapping? {
        guard let crop = display.cropped(to: region, minSize: minSize) else { return nil }
        let (w, h) = frameSize(widthPt: crop.widthPt, heightPt: crop.heightPt, scale: crop.scale, maxEdge: maxEdge)
        return Mapping(shotW: w, shotH: h, display: crop)
    }

    public func toGlobal(_ x: Double, _ y: Double) -> (x: Double, y: Double) {
        let cx = min(max(x, 0), Double(shotW - 1))
        let cy = min(max(y, 0), Double(shotH - 1))
        let gx = display.x + (cx + 0.5) * display.widthPt / Double(shotW)
        let gy = display.y + (cy + 0.5) * display.heightPt / Double(shotH)
        return ((gx * 10).rounded() / 10, (gy * 10).rounded() / 10)
    }

    /// Global point -> screenshot pixel, or nil if not on this display.
    public func toShot(_ gx: Double, _ gy: Double) -> (x: Int, y: Int)? {
        let lx = gx - display.x, ly = gy - display.y
        guard lx >= 0, lx < display.widthPt, ly >= 0, ly < display.heightPt else { return nil }
        return (Int(lx * Double(shotW) / display.widthPt), Int(ly * Double(shotH) / display.heightPt))
    }

    /// Global point -> continuous screenshot pixel coordinates (top-left origin),
    /// without clamping to bounds (for strokes and paths drawn onto a crop).
    public func toShotFloat(_ gx: Double, _ gy: Double) -> (x: Double, y: Double) {
        ((gx - display.x) * Double(shotW) / display.widthPt, (gy - display.y) * Double(shotH) / display.heightPt)
    }

    /// Global rectangle (Quartz points) -> pixel rectangle clipped to this frame
    /// (top-left origin). Nil when the intersection is empty.
    public func pixelRect(for globalRect: CGRect) -> CGRect? {
        let clipped = display.bounds.intersection(globalRect.standardized)
        guard !clipped.isNull, clipped.width > 0, clipped.height > 0 else { return nil }
        let sx = Double(shotW) / display.widthPt
        let sy = Double(shotH) / display.heightPt
        let x0 = max(0, min(shotW, Int(((clipped.minX - display.x) * sx).rounded(.down))))
        let y0 = max(0, min(shotH, Int(((clipped.minY - display.y) * sy).rounded(.down))))
        let x1 = max(x0, min(shotW, Int(((clipped.maxX - display.x) * sx).rounded(.up))))
        let y1 = max(y0, min(shotH, Int(((clipped.maxY - display.y) * sy).rounded(.up))))
        guard x1 > x0, y1 > y0 else { return nil }
        return CGRect(x: x0, y: y0, width: x1 - x0, height: y1 - y0)
    }

    public func scaleDelta(_ dx: Double, _ dy: Double) -> (Double, Double) {
        (dx * display.widthPt / Double(shotW), dy * display.heightPt / Double(shotH))
    }
}
