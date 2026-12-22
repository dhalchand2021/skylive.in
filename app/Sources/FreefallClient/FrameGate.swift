import CoreGraphics
import Foundation

/// Cheap change detection for screen frames: a dense 256 x 160 luma sample
/// grid per frame (one point every ~5 px of a 1280 px frame); a frame counts
/// as changed when any point moves by more than `threshold`. Returns the
/// changed region in frame pixels. Pure, unit tested.
///
/// The grid used to be 32 x 20 with four points per cell, which missed small
/// changes such as a few typed characters or a label update. ScreenCaptureKit
/// then stops delivering frames for the idle screen, so the brain planned and
/// verified on a frame from before the action until something else moved.
public struct FrameGate {
    public static let cols = 256, rows = 160
    public var threshold: Int
    public private(set) var last: [UInt8]?

    public init(threshold: Int = 6) { self.threshold = threshold }

    /// Pixel sampled at the center of a grid cell.
    private static func sample(_ cell: Int, size: Int, count: Int) -> Int {
        min(size - 1, (cell * size + size / 2) / count)
    }

    /// Sample a luma grid from 32-bit BGRA (or RGBA) pixels.
    public static func grid(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [UInt8] {
        var out = [UInt8](repeating: 0, count: cols * rows)
        let p = bytes.assumingMemoryBound(to: UInt8.self)
        let xs = (0..<cols).map { sample($0, size: width, count: cols) * 4 }
        for r in 0..<rows {
            let row = p + sample(r, size: height, count: rows) * bytesPerRow
            for c in 0..<cols {
                let o = xs[c]
                out[r * cols + c] = UInt8((Int(row[o]) * 29 + Int(row[o + 1]) * 150 + Int(row[o + 2]) * 77) >> 8)
            }
        }
        return out
    }

    /// Feed a grid; returns nil when unchanged, else the changed rect
    /// `[x, y, w, h]` in a `width` x `height` frame.
    public mutating func feed(_ grid: [UInt8], width: Int, height: Int) -> [Int]? {
        guard let prev = last, prev.count == grid.count else {
            last = grid
            return [0, 0, width, height]
        }
        var minC = Int.max, minR = Int.max, maxC = -1, maxR = -1
        func changed(_ i: Int) -> Bool { abs(Int(grid[i]) - Int(prev[i])) > threshold }
        // Only the first and last changed samples in a row can extend the bounds.
        for start in stride(from: 0, to: grid.count, by: Self.cols) {
            let row = start..<min(start + Self.cols, grid.count)
            guard let left = row.first(where: changed), let right = row.last(where: changed) else { continue }
            let r = start / Self.cols
            minC = min(minC, left - start); maxC = max(maxC, right - start)
            minR = min(minR, r); maxR = r
        }
        guard maxC >= 0 else { return nil }
        // Keep the baseline until a change is reported so successive small
        // updates can accumulate instead of disappearing into heartbeats.
        last = grid
        // On small crops the cell's upper edge can round down to the sampled
        // pixel itself. The right and bottom edges are exclusive.
        let x = minC * width / Self.cols, y = minR * height / Self.rows
        let right = max((maxC + 1) * width / Self.cols, Self.sample(maxC, size: width, count: Self.cols) + 1)
        let bottom = max((maxR + 1) * height / Self.rows, Self.sample(maxR, size: height, count: Self.rows) + 1)
        return [x, y, right - x, bottom - y]
    }

    public mutating func reset() { last = nil }
}
