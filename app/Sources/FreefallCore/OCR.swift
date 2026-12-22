import CoreGraphics
import Foundation

/// One line of local screen text recognised by the OS's OCR engine (Vision on
/// macOS): its text and box `[x, y, w, h]` in pixels of the captured frame
/// (origin top-left). The engine is on this computer; no image or text leaves
/// it for OCR.
public struct OCRLine: Equatable, Sendable {
    public var text: String
    public var rect: [Int]
    public init(text: String, rect: [Int]) {
        self.text = text
        self.rect = rect
    }
}

/// The OCR element table: pure rules shared by the app and its tests.
/// Every row is screen text (role "text", source "ocr"), untrusted, never an
/// app control. Whitespace collapses, text caps at 200 characters, and a line
/// whose centre is outside the frame or whose global box overlaps a password
/// field frame is dropped. Rows are numbered in reading order, at most 150.
public enum OCRTable {
    public static let maxText = 200
    public static let maxElements = 150

    static func overlaps(_ a: CGRect, _ b: CGRect) -> Bool {
        a.minX < b.maxX && b.minX < a.maxX && a.minY < b.maxY && b.minY < a.maxY
    }

    /// The frame-pixel box mapped to global points (edges kept, no centre shift).
    public static func globalRect(_ rect: [Int], mapping: Mapping) -> CGRect {
        let sx = mapping.display.widthPt / Double(mapping.shotW)
        let sy = mapping.display.heightPt / Double(mapping.shotH)
        return CGRect(x: mapping.display.x + Double(rect[0]) * sx, y: mapping.display.y + Double(rect[1]) * sy,
                      width: Double(rect[2]) * sx, height: Double(rect[3]) * sy)
    }

    /// `secure(at)` returns the password-field frames (global points) of the
    /// app under that global point, or of the bound app in Private mode.
    public static func rows(_ lines: [OCRLine], frame: [Int], mapping: Mapping, secureAt: (CGPoint) -> [CGRect])
        -> (rows: [AXElementInfo], truncated: Bool)
    {
        let fw = frame.first ?? 0, fh = frame.last ?? 0
        guard fw > 0, fh > 0, frame.count == 2 else { return ([], false) }
        var found: [(String, [Int], CGRect)] = []
        for line in lines {
            let text = line.text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            let capped = String(text.prefix(maxText))
            if capped.isEmpty || line.rect.count != 4 { continue }
            let x = line.rect[0], y = line.rect[1], w = line.rect[2], h = line.rect[3]
            if w <= 0 || h <= 0 { continue }
            let cx = x + w / 2, cy = y + h / 2
            if cx < 0 || cy < 0 || cx >= fw || cy >= fh { continue }
            let g = globalRect(line.rect, mapping: mapping)
            let centre = CGPoint(x: g.midX, y: g.midY)
            if secureAt(centre).contains(where: { overlaps(g, $0) }) { continue }
            found.append((capped, line.rect, g))
        }
        // Reading order: on the same text line (within 8 px), left to right.
        found.sort { a, b in
            let ka = (a.1[1] / 8, a.1[0], a.1[1])
            let kb = (b.1[1] / 8, b.1[0], b.1[1])
            return ka < kb
        }
        let truncated = found.count > maxElements
        let rows = found.prefix(maxElements).enumerated().map { pair -> AXElementInfo in
            let (i, item) = pair
            let (text, rect, _) = item
            return AXElementInfo(role: "text", title: text, x: rect[0], y: rect[1], w: rect[2], h: rect[3],
                                 n: i + 1, source: "ocr")
        }
        return (rows, truncated)
    }

    /// Snapshot global frame for one OCR row.
    public static func snapshot(_ info: AXElementInfo, mapping: Mapping) -> ElementSnapshot {
        let g = globalRect([info.x, info.y, info.w, info.h], mapping: mapping)
        return ElementSnapshot(role: info.role, name: info.title ?? "", frame: [g.minX, g.minY, g.width, g.height],
                               enabled: true, pid: 0)
    }
}
