import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// One selectable window on the frozen display, in Quartz global points.
public struct RegionWindow: Equatable, Sendable {
    public var id: UInt32
    public var pid: Int32
    public var owner: String?
    public var title: String?
    public var frame: CGRect
    /// True in full-screen mode, or when owned by the bound target app in Private mode.
    public var isTarget: Bool

    public init(id: UInt32, pid: Int32, owner: String? = nil, title: String? = nil, frame: CGRect, isTarget: Bool = true) {
        self.id = id
        self.pid = pid
        self.owner = owner
        self.title = title
        self.frame = frame
        self.isTarget = isTarget
    }

    public var displayName: String {
        if let owner, !owner.isEmpty {
            if let title, !title.isEmpty, title != owner { return "\(owner) — \(title)" }
            return owner
        }
        return title ?? "Window"
    }
}

/// One freehand pen stroke drawn by the user over the selected area (Quartz global points).
public struct RegionPenStroke: Equatable, Sendable {
    public var points: [CGPoint]
    /// Width in points (scaled to crop pixels when burned into the image).
    public var lineWidth: Double
    /// sRGB color components 0...1 (default vivid red-orange that stands out to vision models).
    public var red: Double
    public var green: Double
    public var blue: Double
    public var alpha: Double

    public init(points: [CGPoint], lineWidth: Double = 4.0, red: Double = 1.0, green: Double = 0.23, blue: Double = 0.19,
                alpha: Double = 1.0) {
        self.points = points
        self.lineWidth = lineWidth
        self.red = red
        self.green = green
        self.blue = blue
        self.alpha = alpha
    }
}

public enum RegionSelectionError: Error, Equatable, Sendable {
    case tooSmall
    case outsideTargetApp(String)
    case noTargetWindow(String)
    case secureHold(String)
    case encodingFailed

    /// Plain-English message shown in the overlay when a selection is refused.
    public var message: String {
        switch self {
        case .tooSmall:
            return "Drag a larger area or click a window to select it."
        case .outsideTargetApp(let app):
            return "Private mode shares \(app) only. Select an area inside \(app)."
        case .noTargetWindow(let app):
            return "Private mode shares \(app) only. Show \(app) on this display first."
        case .secureHold(let reason):
            return reason
        case .encodingFailed:
            return "Could not prepare the selected area."
        }
    }
}

/// Pure geometry and privacy rules for selecting a screen area (drag or click-a-window).
/// Unit-tested in FreefallCoreTests without showing any window.
public enum RegionSelectionLogic {
    public static let minSelectionPt: Double = 8
    public static let clickThresholdPt: Double = 6

    /// True when every point of `rect` lies inside the union of `rects` (within
    /// `tolerance` pt on edges). Exact via coordinate compression over unique
    /// rectangle edges, so multi-window target apps work without false positives.
    public static func isCovered(_ rect: CGRect, by rects: [CGRect], tolerance: Double = 1.0) -> Bool {
        let r = rect.standardized
        guard !r.isNull, r.width > 0, r.height > 0, !rects.isEmpty else { return false }
        let expanded = rects.compactMap { w -> CGRect? in
            let s = w.standardized
            guard !s.isNull, s.width > 0, s.height > 0 else { return nil }
            let clipped = s.insetBy(dx: -tolerance, dy: -tolerance).intersection(r)
            return clipped.isNull || clipped.width <= 0 || clipped.height <= 0 ? nil : clipped
        }
        guard !expanded.isEmpty else { return false }
        var xs = [Double(r.minX), Double(r.maxX)]
        var ys = [Double(r.minY), Double(r.maxY)]
        for w in expanded {
            xs.append(Double(w.minX))
            xs.append(Double(w.maxX))
            ys.append(Double(w.minY))
            ys.append(Double(w.maxY))
        }
        xs = uniqueSorted(xs)
        ys = uniqueSorted(ys)
        guard xs.count >= 2, ys.count >= 2 else { return false }
        for i in 0..<(xs.count - 1) {
            let mx = (xs[i] + xs[i + 1]) * 0.5
            for j in 0..<(ys.count - 1) {
                let my = (ys[j] + ys[j + 1]) * 0.5
                let p = CGPoint(x: mx, y: my)
                if !expanded.contains(where: { $0.contains(p) }) { return false }
            }
        }
        return true
    }

    private static func uniqueSorted(_ vals: [Double]) -> [Double] {
        let sorted = vals.sorted()
        var out: [Double] = []
        for v in sorted {
            if let last = out.last, abs(v - last) < 1e-6 { continue }
            out.append(v)
        }
        return out
    }

    /// Topmost window containing `point` (front-to-back order).
    public static func windowAt(_ point: CGPoint, in windows: [RegionWindow]) -> RegionWindow? {
        windows.first { $0.frame.contains(point) }
    }

    /// Validate a candidate selection rectangle (Quartz global points) on `display`.
    /// In Private mode (`privateTargetApp != nil`), any area extending outside
    /// `targetWindows` is refused with a plain message — never widening Private mode.
    public static func validateSelection(_ rect: CGRect, on display: DisplayGeometry,
                                         privateTargetApp: String? = nil,
                                         targetWindows: [CGRect] = []) -> Result<DisplayGeometry, RegionSelectionError> {
        guard let crop = display.cropped(to: rect, minSize: minSelectionPt) else {
            return .failure(.tooSmall)
        }
        if let app = privateTargetApp {
            let clippedTargets = targetWindows.compactMap { w -> CGRect? in
                let i = display.bounds.intersection(w.standardized)
                return i.isNull || i.width <= 0 || i.height <= 0 ? nil : i
            }
            guard !clippedTargets.isEmpty else { return .failure(.noTargetWindow(app)) }
            guard isCovered(crop.bounds, by: clippedTargets) else {
                return .failure(.outsideTargetApp(app))
            }
        }
        return .success(crop)
    }

    /// Resolve a pointer press-to-release gesture in Quartz global points:
    /// short press (< `dragThreshold` pt) selects the topmost window under the
    /// pointer; drag selects the dragged rectangle.
    public static func resolvePointerGesture(start: CGPoint, end: CGPoint, windows: [RegionWindow],
                                             on display: DisplayGeometry,
                                             privateTargetApp: String? = nil,
                                             targetWindows: [CGRect] = [],
                                             dragThreshold: Double = clickThresholdPt) -> Result<DisplayGeometry, RegionSelectionError> {
        let dist = hypot(Double(end.x - start.x), Double(end.y - start.y))
        if dist < dragThreshold {
            guard let win = windowAt(end, in: windows) else {
                if let app = privateTargetApp { return .failure(.outsideTargetApp(app)) }
                return .failure(.tooSmall)
            }
            if let app = privateTargetApp, !win.isTarget {
                return .failure(.outsideTargetApp(app))
            }
            return validateSelection(win.frame, on: display, privateTargetApp: privateTargetApp, targetWindows: targetWindows)
        }
        let rect = CGRect(x: min(start.x, end.x), y: min(start.y, end.y),
                          width: abs(end.x - start.x), height: abs(end.y - start.y))
        return validateSelection(rect, on: display, privateTargetApp: privateTargetApp, targetWindows: targetWindows)
    }

    /// Position the markup toolbar in display-local coordinates (top-left origin):
    /// centred below the selection, else above it, else inside near its bottom edge,
    /// always clamped inside the display with `margin`.
    public static func toolbarOrigin(for selectionLocal: CGRect, toolbarSize: CGSize, in displaySize: CGSize,
                                     gap: Double = 10, margin: Double = 12) -> CGPoint {
        let idealX = selectionLocal.midX - toolbarSize.width / 2
        let x = min(max(margin, idealX), max(margin, displaySize.width - toolbarSize.width - margin))
        let belowY = selectionLocal.maxY + gap
        let aboveY = selectionLocal.minY - gap - toolbarSize.height
        let y: Double
        if belowY + toolbarSize.height <= displaySize.height - margin {
            y = belowY
        } else if aboveY >= margin {
            y = aboveY
        } else {
            y = min(max(margin, selectionLocal.maxY - toolbarSize.height - margin),
                    max(margin, displaySize.height - toolbarSize.height - margin))
        }
        return CGPoint(x: x.rounded(), y: y.rounded())
    }
}

/// Crops a frozen display image to the user's selection, applies redaction blur
/// boxes directly to pixel values, burns pen marks on top, and encodes to JPEG.
/// Pure CoreGraphics + ImageIO so unit tests verify pixel values offline.
public enum RegionCrop {
    public struct Rendered: Equatable, Sendable {
        public var jpeg: Data
        public var width: Int
        public var height: Int
        /// The exact global-point geometry covered by the cropped pixels.
        public var display: DisplayGeometry

        public init(jpeg: Data, width: Int, height: Int, display: DisplayGeometry) {
            self.jpeg = jpeg
            self.width = width
            self.height = height
            self.display = display
        }

        public var mapping: Mapping { Mapping(shotW: width, shotH: height, display: display) }

        public func requestRegion(frameSeq: UInt32? = nil) -> RequestRegion {
            RequestRegion(x: display.x, y: display.y, width: display.widthPt, height: display.heightPt,
                          display: display.id, scale: display.scale, jpeg: jpeg.base64EncodedString(),
                          frameSeq: frameSeq)
        }
    }

    /// Crop `image` (representing `display`) to `selection` (Quartz global points),
    /// apply `blurRects` (Quartz global points) so blurred regions are unreadable,
    /// burn `penStrokes` on top, and JPEG-encode.
    ///
    /// In Private mode (`privateTargetApp != nil`), refuses selections outside
    /// `targetWindows` before cropping or encoding.
    public static func render(image: CGImage, display: DisplayGeometry, selection: CGRect,
                              blurRects: [CGRect] = [], penStrokes: [RegionPenStroke] = [],
                              privateTargetApp: String? = nil, targetWindows: [CGRect] = [],
                              maxEdge: Int = 1280, quality: Double = 0.78) throws -> Rendered {
        let validated: DisplayGeometry
        switch RegionSelectionLogic.validateSelection(selection, on: display,
                                                      privateTargetApp: privateTargetApp,
                                                      targetWindows: targetWindows) {
        case .success(let d): validated = d
        case .failure(let err): throw err
        }

        let srcW = image.width, srcH = image.height
        guard srcW > 0, srcH > 0, display.widthPt > 0, display.heightPt > 0 else {
            throw RegionSelectionError.encodingFailed
        }
        let sx = Double(srcW) / display.widthPt
        let sy = Double(srcH) / display.heightPt
        let px0 = max(0, min(srcW - 1, Int(((validated.x - display.x) * sx).rounded(.down))))
        let py0 = max(0, min(srcH - 1, Int(((validated.y - display.y) * sy).rounded(.down))))
        let px1 = max(px0 + 1, min(srcW, Int(((validated.x + validated.widthPt - display.x) * sx).rounded(.up))))
        let py1 = max(py0 + 1, min(srcH, Int(((validated.y + validated.heightPt - display.y) * sy).rounded(.up))))
        let cropRectPx = CGRect(x: px0, y: py0, width: px1 - px0, height: py1 - py0)
        guard let croppedCG = image.cropping(to: cropRectPx) else {
            throw RegionSelectionError.encodingFailed
        }

        // Exact global-point geometry matching the cropped pixel boundaries (zero rounding drift).
        let actualDisplay = DisplayGeometry(
            id: display.id,
            x: display.x + Double(px0) / sx,
            y: display.y + Double(py0) / sy,
            widthPt: Double(px1 - px0) / sx,
            heightPt: Double(py1 - py0) / sy,
            scale: display.scale
        )
        let (outW, outH) = Mapping.frameSize(widthPt: actualDisplay.widthPt, heightPt: actualDisplay.heightPt,
                                             scale: actualDisplay.scale, maxEdge: maxEdge)
        let cropMapping = Mapping(shotW: outW, shotH: outH, display: actualDisplay)

        guard let space = CGColorSpace(name: CGColorSpace.sRGB) else {
            throw RegionSelectionError.encodingFailed
        }
        let bytesPerRow = outW * 4
        let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue
        var pixels = [UInt8](repeating: 0, count: outH * bytesPerRow)

        // 1. Draw the cropped image into the output RGBA buffer.
        let drewBase: Bool = pixels.withUnsafeMutableBytes { buf in
            guard let base = buf.baseAddress,
                  let ctx = CGContext(data: base, width: outW, height: outH, bitsPerComponent: 8,
                                      bytesPerRow: bytesPerRow, space: space, bitmapInfo: bitmapInfo) else {
                return false
            }
            ctx.interpolationQuality = .high
            ctx.draw(croppedCG, in: CGRect(x: 0, y: 0, width: outW, height: outH))
            return true
        }
        guard drewBase else { throw RegionSelectionError.encodingFailed }

        // 2. Apply local redaction blur strictly inside each blur box before encoding.
        for rect in blurRects {
            guard let pxRect = cropMapping.pixelRect(for: rect) else { continue }
            let bx0 = Int(pxRect.minX), by0 = Int(pxRect.minY)
            let bx1 = Int(pxRect.maxX), by1 = Int(pxRect.maxY)
            if bx1 - bx0 >= 2 && by1 - by0 >= 2 {
                applyRedactionBlur(pixels: &pixels, width: outW, height: outH, x0: bx0, y0: by0, x1: bx1, y1: by1)
            }
        }

        // 3. Burn pen marks on top of the crop so the model sees them clearly.
        let finalCG: CGImage? = pixels.withUnsafeMutableBytes { buf in
            guard let base = buf.baseAddress,
                  let ctx = CGContext(data: base, width: outW, height: outH, bitsPerComponent: 8,
                                      bytesPerRow: bytesPerRow, space: space, bitmapInfo: bitmapInfo) else {
                return nil
            }
            if !penStrokes.isEmpty {
                ctx.saveGState()
                ctx.translateBy(x: 0, y: CGFloat(outH))
                ctx.scaleBy(x: 1, y: -1)
                ctx.setLineCap(.round)
                ctx.setLineJoin(.round)
                let scalePxPerPt = Double(outW) / max(1, actualDisplay.widthPt)
                for stroke in penStrokes where !stroke.points.isEmpty {
                    let mapped = stroke.points.map { p -> CGPoint in
                        let s = cropMapping.toShotFloat(Double(p.x), Double(p.y))
                        return CGPoint(x: s.x, y: s.y)
                    }
                    let lw = max(2.5, stroke.lineWidth * scalePxPerPt)
                    let color = CGColor(colorSpace: space, components: [stroke.red, stroke.green, stroke.blue, stroke.alpha])
                        ?? CGColor(red: 1, green: 0.23, blue: 0.19, alpha: 1)
                    if mapped.count == 1 {
                        ctx.setFillColor(color)
                        let r = lw * 0.5
                        ctx.fillEllipse(in: CGRect(x: mapped[0].x - r, y: mapped[0].y - r, width: lw, height: lw))
                    } else {
                        ctx.setStrokeColor(color)
                        ctx.setLineWidth(lw)
                        ctx.beginPath()
                        ctx.move(to: mapped[0])
                        for p in mapped.dropFirst() { ctx.addLine(to: p) }
                        ctx.strokePath()
                    }
                }
                ctx.restoreGState()
            }
            return ctx.makeImage()
        }

        guard let outImage = finalCG, let jpeg = encodeJPEG(outImage, quality: quality) else {
            throw RegionSelectionError.encodingFailed
        }
        return Rendered(jpeg: jpeg, width: outW, height: outH, display: actualDisplay)
    }

    /// Irreversible local redaction blur on `[x0, x1) x [y0, y1)` in top-down RGBA pixels:
    /// coarse block averaging followed by 3-pass separable box blur strictly clamped to the box,
    /// destroying text glyphs and fine contrast without leaking pixels outside the box.
    public static func applyRedactionBlur(pixels: inout [UInt8], width: Int, height: Int,
                                          x0: Int, y0: Int, x1: Int, y1: Int) {
        let cx0 = max(0, min(width, x0)), cx1 = max(cx0, min(width, x1))
        let cy0 = max(0, min(height, y0)), cy1 = max(cy0, min(height, y1))
        let bw = cx1 - cx0, bh = cy1 - cy0
        guard bw >= 2, bh >= 2 else { return }

        // Pass 1: coarse block average (destroys fine glyphs and high-frequency stripes).
        let block = max(14, min(28, min(bw, bh) / 3))
        var by = cy0
        while by < cy1 {
            let byEnd = min(cy1, by + block)
            var bx = cx0
            while bx < cx1 {
                let bxEnd = min(cx1, bx + block)
                var sr = 0, sg = 0, sb = 0, count = 0
                for y in by..<byEnd {
                    let row = y * width * 4
                    for x in bx..<bxEnd {
                        let o = row + x * 4
                        sr += Int(pixels[o])
                        sg += Int(pixels[o + 1])
                        sb += Int(pixels[o + 2])
                        count += 1
                    }
                }
                if count > 0 {
                    let ar = UInt8(sr / count), ag = UInt8(sg / count), ab = UInt8(sb / count)
                    for y in by..<byEnd {
                        let row = y * width * 4
                        for x in bx..<bxEnd {
                            let o = row + x * 4
                            pixels[o] = ar
                            pixels[o + 1] = ag
                            pixels[o + 2] = ab
                            pixels[o + 3] = 255
                        }
                    }
                }
                bx = bxEnd
            }
            by = byEnd
        }

        // Pass 2: 3-pass separable box blur strictly inside [cx0, cx1) x [cy0, cy1).
        let radius = max(10, min(24, block))
        var patch = [UInt8](repeating: 255, count: bw * bh * 4)
        var temp = [UInt8](repeating: 255, count: bw * bh * 4)
        for y in 0..<bh {
            let srcOff = ((cy0 + y) * width + cx0) * 4
            let dstOff = y * bw * 4
            patch[dstOff..<(dstOff + bw * 4)] = pixels[srcOff..<(srcOff + bw * 4)]
        }

        for _ in 0..<3 {
            // Horizontal pass: patch -> temp
            for y in 0..<bh {
                let row = y * bw * 4
                var sr = 0, sg = 0, sb = 0
                let span = 2 * radius + 1
                for k in -radius...radius {
                    let sx = max(0, min(bw - 1, k))
                    let o = row + sx * 4
                    sr += Int(patch[o]); sg += Int(patch[o + 1]); sb += Int(patch[o + 2])
                }
                for x in 0..<bw {
                    let o = row + x * 4
                    temp[o] = UInt8(sr / span)
                    temp[o + 1] = UInt8(sg / span)
                    temp[o + 2] = UInt8(sb / span)
                    temp[o + 3] = 255
                    let outX = max(0, min(bw - 1, x - radius))
                    let inX = max(0, min(bw - 1, x + radius + 1))
                    let oo = row + outX * 4
                    let io = row + inX * 4
                    sr += Int(patch[io]) - Int(patch[oo])
                    sg += Int(patch[io + 1]) - Int(patch[oo + 1])
                    sb += Int(patch[io + 2]) - Int(patch[oo + 2])
                }
            }
            // Vertical pass: temp -> patch
            for x in 0..<bw {
                var sr = 0, sg = 0, sb = 0
                let span = 2 * radius + 1
                for k in -radius...radius {
                    let sy = max(0, min(bh - 1, k))
                    let o = (sy * bw + x) * 4
                    sr += Int(temp[o]); sg += Int(temp[o + 1]); sb += Int(temp[o + 2])
                }
                for y in 0..<bh {
                    let o = (y * bw + x) * 4
                    patch[o] = UInt8(sr / span)
                    patch[o + 1] = UInt8(sg / span)
                    patch[o + 2] = UInt8(sb / span)
                    patch[o + 3] = 255
                    let outY = max(0, min(bh - 1, y - radius))
                    let inY = max(0, min(bh - 1, y + radius + 1))
                    let oo = (outY * bw + x) * 4
                    let io = (inY * bw + x) * 4
                    sr += Int(temp[io]) - Int(temp[oo])
                    sg += Int(temp[io + 1]) - Int(temp[oo + 1])
                    sb += Int(temp[io + 2]) - Int(temp[oo + 2])
                }
            }
        }

        for y in 0..<bh {
            let dstOff = ((cy0 + y) * width + cx0) * 4
            let srcOff = y * bw * 4
            pixels[dstOff..<(dstOff + bw * 4)] = patch[srcOff..<(srcOff + bw * 4)]
        }
    }

    public static func encodeJPEG(_ cg: CGImage, quality: Double = 0.78) -> Data? {
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(dest, cg, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        return CGImageDestinationFinalize(dest) ? data as Data : nil
    }
}
