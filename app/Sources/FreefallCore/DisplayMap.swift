import Foundation

/// Settings > Displays (#2620): the screens drawn to scale, and the signal
/// that the front window is on a display the frames do not show. Pure
/// geometry, so it is tested without real screens.
public enum DisplayMap {
    /// Each display's rectangle in a canvas of `size` (top-left origin, like
    /// Quartz), all of them scaled by one factor to fit inside `inset`.
    public static func layout(_ displays: [DisplayGeometry], in size: CGSize, inset: Double = 8) -> [UInt32: CGRect] {
        guard let first = displays.first, size.width > 2 * inset, size.height > 2 * inset else { return [:] }
        var minX = first.x, minY = first.y, maxX = first.x + first.widthPt, maxY = first.y + first.heightPt
        for d in displays.dropFirst() {
            minX = min(minX, d.x); minY = min(minY, d.y)
            maxX = max(maxX, d.x + d.widthPt); maxY = max(maxY, d.y + d.heightPt)
        }
        let w = max(1, maxX - minX), h = max(1, maxY - minY)
        let s = min((size.width - 2 * inset) / w, (size.height - 2 * inset) / h)
        let ox = (size.width - w * s) / 2, oy = (size.height - h * s) / 2
        var out: [UInt32: CGRect] = [:]
        for d in displays {
            // A 2 pt gutter keeps displays that touch visibly apart.
            out[d.id] = CGRect(x: ox + (d.x - minX) * s, y: oy + (d.y - minY) * s,
                               width: d.widthPt * s, height: d.heightPt * s).insetBy(dx: 2, dy: 2)
        }
        return out
    }

    /// Whether a front window centred at `center` (Quartz global points) is on
    /// another display than `captured`. nil when that is not known: one
    /// display, no window, or a centre on no display at all.
    public static func offDisplay(center: (x: Double, y: Double)?, captured: DisplayGeometry,
                                  displays: [DisplayGeometry]) -> Bool? {
        guard displays.count > 1, let c = center else { return nil }
        if captured.contains(c.x, c.y) { return false }
        return displays.contains { $0.id != captured.id && $0.contains(c.x, c.y) } ? true : nil
    }

    /// "1512×982": the size macOS calls "looks like", in points.
    public static func sizeLabel(_ d: DisplayGeometry) -> String {
        "\(Int(d.widthPt.rounded()))×\(Int(d.heightPt.rounded()))"
    }
}
