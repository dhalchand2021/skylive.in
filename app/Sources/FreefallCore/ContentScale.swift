// Ported from PauliBot (https://github.com/cybopal/PauliBot), Copyright 2026 CyboPal,
// licensed under the Apache License 2.0. Adapted for Freefall: pure geometry in
// Foundation only, Freefall's public API and error style.

import Foundation

// Detects an app's own UI zoom from Accessibility geometry.
//
// Chromium/Electron shells (Feishu/Lark, Slack, VS Code...) let the user zoom
// the interface (110%, 125%, ...). The web content then reports Accessibility
// frames shrunk towards the global screen origin (0, 0) while windows, native
// views and the traffic lights keep their real coordinates. The inverse
// transform is a plain multiplication: reported * k = real (k = 1.1 at 110%,
// 0.8 when zoomed out to 80%).
//
// Measured on Feishu at 110%: the window is (0, 30) 3440x1328 while the
// content root group reports (0, 27) 3127x1207. Without rescaling, clicks miss
// by a median of 42 pt horizontally and 74 pt vertically (up to 179 pt).
//
// The scale is a property of a subtree, inferred purely from geometry: no
// app-name special cases, and no scaling at all when the evidence is weak.
// Two proofs exist:
//   - the window's content root against the window frame, and
//   - an embedded web area against its native host view.
//
// A real native child never extends outside its host, so a child that sticks
// out and lines up with the host once scaled is zoomed content, not a native
// subview. Pure geometry only: no Accessibility calls live here.

/// A rectangle in Quartz global points (origin at the main display's
/// top-left, Y down), expressed with plain doubles.
///
/// FreefallCore deliberately avoids `CGRect`: CoreGraphics and AppKit stay
/// out of the core so it can be unit tested and shared with the client.
/// Only double arithmetic is needed to undo an app's UI zoom.
public struct ScaleRect: Equatable, Sendable {
    /// Left edge, in global points.
    public var x: Double
    /// Top edge, in global points.
    public var y: Double
    /// Width, in points.
    public var w: Double
    /// Height, in points.
    public var h: Double

    public init(x: Double, y: Double, w: Double, h: Double) {
        self.x = x
        self.y = y
        self.w = w
        self.h = h
    }

    /// Right edge (`x + w`).
    public var right: Double { x + w }

    /// Bottom edge (`y + h`).
    public var bottom: Double { y + h }

    /// True when the rectangle encloses no area.
    ///
    /// Accessibility hands out zero-sized frames for empty groups, and even
    /// negative sizes for collapsed windows; neither can be scaled into
    /// anything meaningful.
    public var isEmpty: Bool { w <= 0 || h <= 0 }

    /// True when every component is finite.
    ///
    /// A frame carrying NaN or infinity comes from a broken calculation in
    /// the app, and must never enter the geometry below: one NaN would make
    /// every comparison false and silently prove any scale.
    public var isFiniteRect: Bool { x.isFinite && y.isFinite && w.isFinite && h.isFinite }

    /// Scales the rectangle around the screen origin (0, 0) by `k`.
    ///
    /// Both the origin and the size are multiplied, not just the size: an app
    /// that zooms its content shrinks every reported coordinate towards the
    /// screen origin, so undoing the zoom is one multiplication of all four
    /// components. A rect anchored at (100, 100) therefore moves to
    /// (100 * k, 100 * k), not to (100, 100).
    public func scaled(_ k: Double) -> ScaleRect {
        ScaleRect(x: x * k, y: y * k, w: w * k, h: h * k)
    }
}

/// Proves, from geometry alone, that an app reports its content zoomed.
///
/// Every proof is a comparison of two frames: the reported (zoomed) one and
/// the real one. The scale factor `k` is always derived from widths
/// (`k = real width / reported width`) and is then confirmed against the
/// remaining edges, so a single coincidence cannot fake a scale.
public enum ContentScale {
    /// Allowed scale factor range (`reported * k = real`).
    ///
    /// Below 0.4 the "zoom" would be a wildly different coordinate system;
    /// above 2.5 the mismatch is more likely a broken frame than a zoom.
    public static let minK: Double = 0.4
    /// Allowed scale factor range (`reported * k = real`).
    public static let maxK: Double = 2.5
    /// Minimum deviation from 1 (measured as `reported / real`) when the
    /// "sticks out" evidence is present. Small deviations are rounding noise.
    public static let minDeviation: Double = 0.02
    /// Minimum deviation from 1 when there is no "sticks out" evidence (the
    /// window sits flush with the screen origin), because then the geometry
    /// could just as well be a coincidence.
    public static let weakDeviation: Double = 0.05
    /// Maximum vertical offset below the window top for a content root.
    /// Allows for a native title bar or toolbar above the zoomed content.
    public static let titleBarAllowance: Double = 64.0
    /// Minimum overhang (pt) to count as sticking out; reported coordinates
    /// round within 1 pt, so anything smaller is noise.
    public static let outside: Double = 1.5
    /// Minimum overlap area (pt^2) for a sibling native view in the empty
    /// gutters to count as real content. Keeps the 16x16 = 256 pt^2 traffic
    /// lights from looking like a side panel.
    public static let minGutterOverlap: Double = 400.0

    /// Alignment tolerance after scaling by `k`: 2.5 + 0.001 * |coordinate|.
    ///
    /// Two errors add up here: the rounding of the reported coordinates (1 pt,
    /// amplified by `k`), and the error of `k` itself, which is derived from a
    /// width and therefore grows with the distance from the origin (~2.4 pt at
    /// x = 739).
    public static func tolerance(at coordinate: Double) -> Double { 2.5 + 0.001 * abs(coordinate) }

    /// Checks whether content root `f` (reported) is a scaled view of window
    /// `w` (real); returns `k` or nil.
    ///
    /// `depth` is the nesting level under the window (direct children = 1).
    /// `siblings` yields the frames of `f`'s siblings and of the window's
    /// direct children; it is called lazily, only when the evidence is weak,
    /// because gathering those frames costs an Accessibility round trip.
    ///
    /// Returns nil whenever the geometry does not prove a scale: an unproven
    /// zoom must leave the coordinates untouched.
    public static func windowRoot(_ f: ScaleRect, window w: ScaleRect, depth: Int = 1,
                                  siblings: () -> [ScaleRect] = { [] }) -> Double? {
        guard usable(f), usable(w), f.w >= 100, f.h >= 100, w.w >= 200, w.h >= 120 else { return nil }
        let k = w.w / f.w
        guard k >= minK, k <= maxK, abs(1 / k - 1) >= minDeviation else { return nil }
        // After scaling, left and bottom edges must match the window, and top
        // must fall within the native title bar allowance.
        let mappedTop = f.y * k
        let mappedBottom = (f.y + f.h) * k
        let windowBottom = w.bottom
        guard abs(f.x * k - w.x) <= tolerance(at: w.x), abs(mappedBottom - windowBottom) <= tolerance(at: windowBottom),
              mappedTop >= w.y - tolerance(at: w.y), mappedTop <= w.y + titleBarAllowance else { return nil }
        // Overhanging the window proves scaled content, since real subviews stay inside.
        if sticksOut(f, of: w) { return k }
        // Without overhang (window flush with the screen origin: fullscreen or
        // maximized, or a small zoom), apply stricter checks.
        guard abs(1 / k - 1) >= weakDeviation, depth <= 2 else { return nil }
        return gutterOccupied(candidate: f, window: w, siblings: siblings()) ? nil : k
    }

    /// Checks whether embedded web area `f` (reported) fills its native host
    /// view `h` (real); returns `k` or nil.
    ///
    /// Example: host (492, 44, 1211, 978), web area (393, 34, 970, 784) gives
    /// k ~= 1.248. Unlike a window content root the host is filled completely,
    /// so there is no title bar allowance here.
    public static func embedded(web f: ScaleRect, host h: ScaleRect) -> Double? {
        guard usable(f), usable(h), f.w > 0, f.h > 0, h.w >= 200, h.h >= 120 else { return nil }
        let k = h.w / f.w
        guard k >= minK, k <= maxK, abs(1 / k - 1) >= minDeviation else { return nil }
        // The web area must overhang its host, and all three other edges must
        // line up once scaled.
        let mappedBottom = (f.y + f.h) * k
        let hostBottom = h.bottom
        guard sticksOut(f, of: h), abs(f.x * k - h.x) <= tolerance(at: h.x), abs(f.y * k - h.y) <= tolerance(at: h.y),
              abs(mappedBottom - hostBottom) <= tolerance(at: hostBottom) else { return nil }
        return k
    }

    /// Returns true if any edge of `f` extends beyond `container` by more
    /// than `outside`.
    ///
    /// A native child view never leaves its host, so an overhang is the
    /// strongest evidence that the frame belongs to zoomed content.
    public static func sticksOut(_ f: ScaleRect, of container: ScaleRect) -> Bool {
        f.x < container.x - outside || f.y < container.y - outside
            || f.right > container.right + outside || f.bottom > container.bottom + outside
    }

    /// Checks whether sibling native views occupy the uncovered right or
    /// bottom strips of the window.
    ///
    /// If they do, `f` is just one pane of the window (a main column beside an
    /// inspector, a bottom panel) rather than a scaled full-window content
    /// root. Ancestors that enclose `f` are ignored: they cover the whole
    /// window and say nothing about the gutters.
    public static func gutterOccupied(candidate f: ScaleRect, window w: ScaleRect, siblings: [ScaleRect]) -> Bool {
        let rightStrip = ScaleRect(x: f.right, y: w.y, w: max(0, w.right - f.right), h: w.h)
        let bottomStrip = ScaleRect(x: w.x, y: f.bottom, w: w.w, h: max(0, w.bottom - f.bottom))
        return siblings.contains { g in
            guard !g.isEmpty, !covers(g, f) else { return false }
            return [rightStrip, bottomStrip].contains { overlapArea(g, $0) >= minGutterOverlap }
        }
    }

    // MARK: - Helpers

    /// A frame is usable when it is finite and encloses some area.
    private static func usable(_ r: ScaleRect) -> Bool { r.isFiniteRect && !r.isEmpty }

    /// Returns true if `a` encloses `b` (within a 1 pt tolerance).
    private static func covers(_ a: ScaleRect, _ b: ScaleRect) -> Bool {
        a.x <= b.x + 1 && a.y <= b.y + 1 && a.right >= b.right - 1 && a.bottom >= b.bottom - 1
    }

    private static func overlapArea(_ a: ScaleRect, _ b: ScaleRect) -> Double {
        let w = min(a.right, b.right) - max(a.x, b.x)
        let h = min(a.bottom, b.bottom) - max(a.y, b.y)
        return w > 0 && h > 0 ? w * h : 0
    }
}
