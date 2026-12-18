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

    public func contains(_ gx: Double, _ gy: Double) -> Bool {
        gx >= x && gx < x + widthPt && gy >= y && gy < y + heightPt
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

    /// Short edge kept for an area more than twice as wide as it is tall (or
    /// the reverse), and the long edge that allowance stops at.
    public static let wideMinShortEdge = 900.0
    public static let wideMaxLongEdge = 3840.0

    /// Size of a frame whose long edge is capped at `maxEdge` pixels.
    ///
    /// An ultrawide display is the exception: capping 5120x1440 at 1280 gives
    /// 1280x360, a quarter of the size, where a vision model reads no UI text
    /// and misses its clicks by hundreds of pixels (measured: 0 of 4 labels
    /// read, 985 px off; at 3200x900, 3 of 4 and 5 px). So an area wider than
    /// 2:1 keeps a short edge of `wideMinShortEdge` pixels when it has them,
    /// up to a long edge of `wideMaxLongEdge`. It is never scaled up.
    public static func frameSize(widthPt: Double, heightPt: Double, scale: Double, maxEdge: Int = 1280) -> (Int, Int) {
        let pw = widthPt * scale, ph = heightPt * scale
        let long = max(pw, ph), short = min(pw, ph)
        var k = long > Double(maxEdge) ? Double(maxEdge) / long : 1.0
        if short > 0, long > 2 * short {
            let wide = min(1.0, wideMinShortEdge / short, wideMaxLongEdge / long)
            k = max(k, wide)
        }
        return (max(1, Int((pw * k).rounded())), max(1, Int((ph * k).rounded())))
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

    public func scaleDelta(_ dx: Double, _ dy: Double) -> (Double, Double) {
        (dx * display.widthPt / Double(shotW), dy * display.heightPt / Double(shotH))
    }
}
