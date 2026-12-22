import CoreGraphics
import Foundation
import ImageIO
import Testing
@testable import FreefallCore

/// Unit tests for screen-area cropping, redaction blur, pen markup,
/// coordinate mapping (Retina and non-Retina) and Private mode rules on
/// synthetic images. Offline, pure CoreGraphics + ImageIO.
@Suite struct RegionSelectionTests {
    // MARK: - Synthetic image helpers

    /// Create an sRGB RGBA CGImage filled with a pixel callback (top-down y: 0 = top).
    static func makeImage(width: Int, height: Int, pixel: (_ x: Int, _ y: Int) -> (UInt8, UInt8, UInt8)) throws -> CGImage {
        var bytes = [UInt8](repeating: 255, count: width * height * 4)
        for y in 0..<height {
            let row = y * width * 4
            for x in 0..<width {
                let (r, g, b) = pixel(x, y)
                let o = row + x * 4
                bytes[o] = r
                bytes[o + 1] = g
                bytes[o + 2] = b
                bytes[o + 3] = 255
            }
        }
        let space = try #require(CGColorSpace(name: CGColorSpace.sRGB))
        let cg: CGImage? = bytes.withUnsafeMutableBytes { buf in
            guard let base = buf.baseAddress,
                  let ctx = CGContext(data: base, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: width * 4, space: space,
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
            return ctx.makeImage()
        }
        return try #require(cg)
    }

    /// Decode JPEG bytes back into top-down RGBA pixel bytes.
    static func decodeJPEG(_ data: Data) throws -> (width: Int, height: Int, pixels: [UInt8]) {
        let src = try #require(CGImageSourceCreateWithData(data as CFData, nil))
        let cg = try #require(CGImageSourceCreateImageAtIndex(src, 0, nil))
        let w = cg.width, h = cg.height
        let space = try #require(CGColorSpace(name: CGColorSpace.sRGB))
        var pixels = [UInt8](repeating: 0, count: w * h * 4)
        let ok: Bool = pixels.withUnsafeMutableBytes { buf in
            guard let base = buf.baseAddress,
                  let ctx = CGContext(data: base, width: w, height: h, bitsPerComponent: 8,
                                      bytesPerRow: w * 4, space: space,
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        #expect(ok)
        return (w, h, pixels)
    }

    static func rgb(_ img: (width: Int, height: Int, pixels: [UInt8]), x: Int, y: Int) -> (Int, Int, Int) {
        let o = (y * img.width + x) * 4
        return (Int(img.pixels[o]), Int(img.pixels[o + 1]), Int(img.pixels[o + 2]))
    }

    // MARK: - Crop, pen marks, blur unreadability on pixel values

    @Test func cropExcludesOutsidePixelsAndPreservesTopBottomOrientation() throws {
        // 800x600 display (scale 1). Paint outside the selection bright blue,
        // top half of selection green, bottom half yellow.
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 800, heightPt: 600, scale: 1)
        let sel = CGRect(x: 200, y: 100, width: 200, height: 160)
        let full = try Self.makeImage(width: 800, height: 600) { x, y in
            if x >= 200 && x < 400 && y >= 100 && y < 260 {
                return y < 180 ? (40, 210, 40) : (230, 210, 30)
            }
            return (20, 60, 240)  // blue outside selection
        }

        let rendered = try RegionCrop.render(image: full, display: display, selection: sel)
        #expect(rendered.width == 200 && rendered.height == 160)
        #expect(rendered.display.x == 200 && rendered.display.y == 100)
        #expect(rendered.display.widthPt == 200 && rendered.display.heightPt == 160)

        let decoded = try Self.decodeJPEG(rendered.jpeg)
        #expect(decoded.width == 200 && decoded.height == 160)
        // Top of crop is green, bottom is yellow (proves Y is not flipped).
        let top = Self.rgb(decoded, x: 100, y: 20)
        #expect(top.1 > 180 && top.0 < 80 && top.2 < 80, "expected green at top, got \(top)")
        let bottom = Self.rgb(decoded, x: 100, y: 140)
        #expect(bottom.0 > 190 && bottom.1 > 180 && bottom.2 < 80, "expected yellow at bottom, got \(bottom)")
        // Zero blue pixels from outside the crop leaked in.
        for y in stride(from: 0, to: decoded.height, by: 8) {
            for x in stride(from: 0, to: decoded.width, by: 8) {
                let p = Self.rgb(decoded, x: x, y: y)
                #expect(p.2 < 120, "outside blue pixel leaked at \(x),\(y): \(p)")
            }
        }
    }

    @Test func penMarksAreVisibleAndBlurredAreasAreUnreadableOnPixelValues() throws {
        // Retina 2x display: 600x400 pt -> 1200x800 backing px.
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 600, heightPt: 400, scale: 2)
        // Selection: (100, 50, 300, 200) pt -> 600x400 crop px.
        let sel = CGRect(x: 100, y: 50, width: 300, height: 200)
        // Two high-contrast text-like stripe blocks (2px alternating black/white vertical bars):
        //   - Left block (global x 120..220, y 70..130): WILL BE BLURRED.
        //   - Right block (global x 280..380, y 70..130): UNBLURRED control.
        //   - Bottom area (global y 180..220): clean white where a RED pen stroke is drawn.
        let full = try Self.makeImage(width: 1200, height: 800) { px, py in
            let gx = Double(px) / 2.0
            let gy = Double(py) / 2.0
            let inLeftStripes = gx >= 120 && gx < 220 && gy >= 70 && gy < 130
            let inRightStripes = gx >= 280 && gx < 380 && gy >= 70 && gy < 130
            if inLeftStripes || inRightStripes {
                let black = (px / 2) % 2 == 0
                return black ? (0, 0, 0) : (255, 255, 255)
            }
            return (250, 250, 250)
        }

        let blurRect = CGRect(x: 115, y: 65, width: 110, height: 70)
        let penStroke = RegionPenStroke(
            points: [CGPoint(x: 150, y: 200), CGPoint(x: 350, y: 200)],
            lineWidth: 6.0,
            red: 1.0, green: 0.15, blue: 0.10, alpha: 1.0
        )

        let rendered = try RegionCrop.render(
            image: full,
            display: display,
            selection: sel,
            blurRects: [blurRect],
            penStrokes: [penStroke],
            quality: 0.92
        )
        #expect(rendered.width == 600 && rendered.height == 400)
        let decoded = try Self.decodeJPEG(rendered.jpeg)

        // 1. Pen mark: horizontal line at global y=200 -> crop py = (200 - 50) * 2 = 300,
        //    from crop px = (150 - 100) * 2 = 100 to (350 - 100) * 2 = 500.
        for x in stride(from: 120, through: 480, by: 40) {
            let p = Self.rgb(decoded, x: x, y: 300)
            #expect(p.0 > 200 && p.1 < 90 && p.2 < 90, "pen mark not visible at (\(x), 300): \(p)")
        }
        // Background away from the pen mark stays white.
        let bg = Self.rgb(decoded, x: 300, y: 360)
        #expect(bg.0 > 235 && bg.1 > 235 && bg.2 > 235)

        // 2. Blurred region (interior crop px x: 60..220, y: 60..140):
        //    original alternating 0/255 bars have huge contrast (255); after redaction blur
        //    every pixel collapses near the mid-gray mean with tiny adjacent difference.
        var blurMin = 255, blurMax = 0, blurMaxStep = 0
        for y in stride(from: 70, through: 130, by: 4) {
            for x in 70..<210 {
                let a = Self.rgb(decoded, x: x, y: y).0
                let b = Self.rgb(decoded, x: x + 2, y: y).0
                blurMin = min(blurMin, a)
                blurMax = max(blurMax, a)
                blurMaxStep = max(blurMaxStep, abs(a - b))
            }
        }
        #expect(blurMax - blurMin < 35, "blurred area still has high contrast: min=\(blurMin), max=\(blurMax)")
        #expect(blurMaxStep < 15, "blurred area still has sharp edges: maxStep=\(blurMaxStep)")

        // 3. Unblurred control region (crop px x: 380..540, y: 60..140) stays sharp!
        var sharpMin = 255, sharpMax = 0, sharpMaxStep = 0
        for y in stride(from: 70, through: 130, by: 10) {
            for x in 380..<530 {
                let a = Self.rgb(decoded, x: x, y: y).0
                let b = Self.rgb(decoded, x: x + 2, y: y).0
                sharpMin = min(sharpMin, a)
                sharpMax = max(sharpMax, a)
                sharpMaxStep = max(sharpMaxStep, abs(a - b))
            }
        }
        #expect(sharpMax - sharpMin > 200, "unblurred control should stay high contrast")
        #expect(sharpMaxStep > 180, "unblurred control should stay sharp")
    }

    // MARK: - Coordinate mapping (Retina, non-Retina, downscaled, secondary display)

    @Test func coordinatesMapBackToRealScreenAcrossRetinaNonRetinaAndSecondaryDisplays() throws {
        struct Case {
            let name: String
            let display: DisplayGeometry
            let selection: CGRect
            let targetGlobal: CGPoint
        }
        let cases: [Case] = [
            Case(
                name: "non-Retina 1x",
                display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1920, heightPt: 1080, scale: 1),
                selection: CGRect(x: 300, y: 200, width: 400, height: 300),
                targetGlobal: CGPoint(x: 520, y: 340)
            ),
            Case(
                name: "Retina 2x",
                display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2),
                selection: CGRect(x: 900, y: 500, width: 320, height: 220),
                targetGlobal: CGPoint(x: 1085, y: 612)
            ),
            Case(
                name: "Retina 2x downscaled over maxEdge",
                display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2),
                selection: CGRect(x: 100, y: 80, width: 1000, height: 600),
                targetGlobal: CGPoint(x: 740, y: 410)
            ),
            Case(
                name: "Secondary display with negative origin",
                display: DisplayGeometry(id: 2, x: -1920, y: -200, widthPt: 1920, heightPt: 1080, scale: 2),
                selection: CGRect(x: -1500, y: -120, width: 400, height: 260),
                targetGlobal: CGPoint(x: -1280, y: 10)
            ),
        ]

        for c in cases {
            let imgW = Int(c.display.widthPt * c.display.scale)
            // Keep synthetic backing image small enough to stay instant while matching aspect/scale.
            let sampleW = min(imgW, 1200)
            let sampleH = max(1, Int((Double(sampleW) * c.display.heightPt / c.display.widthPt).rounded()))
            let full = try Self.makeImage(width: sampleW, height: sampleH) { _, _ in (220, 220, 220) }
            let rendered = try RegionCrop.render(image: full, display: c.display, selection: c.selection, maxEdge: 1280)
            let mapping = rendered.mapping

            // Convert the known real-screen target into crop pixels (what the model sees).
            let shot = try #require(mapping.toShot(Double(c.targetGlobal.x), Double(c.targetGlobal.y)), "\(c.name)")

            // 1. Point command maps back to the real screen.
            let pointGlobal = mapping.toGlobal(Double(shot.x), Double(shot.y))
            let tx = Double(c.targetGlobal.x), ty = Double(c.targetGlobal.y)
            #expect(abs(pointGlobal.x - tx) <= 1.0, "\(c.name) point x: \(pointGlobal.x) vs \(tx)")
            #expect(abs(pointGlobal.y - ty) <= 1.0, "\(c.name) point y: \(pointGlobal.y) vs \(ty)")

            // 2. Circle draw command lands centered on the target with scaled radius.
            let circleRadiusPx = 20
            let circleSpec = DrawSpec(shape: .circle, nums: [shot.x, shot.y, circleRadiusPx])
            let placed = try #require(DrawGeometry.place(circleSpec, mapping: mapping), "\(c.name)")
            #expect(abs(Double(placed.rect.midX) - tx) <= 1.0, "\(c.name) circle midX")
            #expect(abs(Double(placed.rect.midY) - ty) <= 1.0, "\(c.name) circle midY")
            let expectedRadiusPt = Double(circleRadiusPx) * mapping.display.widthPt / Double(mapping.shotW)
            #expect(abs(Double(placed.rect.width) - 2 * expectedRadiusPt) < 0.2, "\(c.name) circle radius")

            // 3. Click in Background mode plans an OS click at the exact global point.
            var held = HeldState()
            let events = try EventPlanner.plan(.click(x: shot.x, y: shot.y, button: .left, count: 1), mapping: mapping, held: &held)
            let downEvent = events.first { $0.kind == .mouseDown }
            let down = try #require(downEvent)
            #expect(abs((down.x ?? 0) - tx) <= 1.0, "\(c.name) click x")
            #expect(abs((down.y ?? 0) - ty) <= 1.0, "\(c.name) click y")
        }
    }

    // MARK: - Drag-select, click-a-window, and Private mode enforcement

    @Test func dragSelectAndClickAWindowWorkOnActiveDisplay() throws {
        let display = DisplayGeometry(id: 2, x: -1440, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        let frontWin = RegionWindow(id: 10, pid: 100, owner: "Notes", title: "Meeting",
                                    frame: CGRect(x: -1200, y: 100, width: 500, height: 400))
        let backWin = RegionWindow(id: 11, pid: 200, owner: "Safari", title: "Docs",
                                   frame: CGRect(x: -1300, y: 50, width: 900, height: 700))
        let windows = [frontWin, backWin]

        // Click on overlapping point selects the frontmost window.
        let clicked = try RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: -1000, y: 200),
            end: CGPoint(x: -998, y: 201),
            windows: windows,
            on: display
        ).get()
        #expect(clicked.bounds == frontWin.frame)

        // Click on area covered only by backWin selects backWin.
        let clickedBack = try RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: -500, y: 600),
            end: CGPoint(x: -500, y: 600),
            windows: windows,
            on: display
        ).get()
        #expect(clickedBack.bounds == backWin.frame)

        // Drag-select (including reversed bottom-right -> top-left drag) selects exact rect.
        let dragged = try RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: -600, y: 400),
            end: CGPoint(x: -900, y: 150),
            windows: windows,
            on: display
        ).get()
        #expect(dragged.bounds == CGRect(x: -900, y: 150, width: 300, height: 250))

        // Tiny drag on empty desktop is refused.
        let emptyClick = RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: -10, y: 10),
            end: CGPoint(x: -10, y: 10),
            windows: windows,
            on: display
        )
        #expect(emptyClick == .failure(.tooSmall))
    }

    @Test func privateModeRefusesSelectionOutsideTargetAppWithPlainMessage() throws {
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        let targetWin = CGRect(x: 900, y: 500, width: 420, height: 340)
        let otherWin = CGRect(x: 100, y: 100, width: 500, height: 400)
        let windows = [
            RegionWindow(id: 1, pid: 500, owner: "FixtureApp", frame: targetWin, isTarget: true),
            RegionWindow(id: 2, pid: 600, owner: "Mail", frame: otherWin, isTarget: false),
        ]

        // 1. Selecting inside the target app succeeds.
        let inside = try RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: 920, y: 520),
            end: CGPoint(x: 1120, y: 620),
            windows: windows,
            on: display,
            privateTargetApp: "FixtureApp",
            targetWindows: [targetWin]
        ).get()
        #expect(inside.bounds == CGRect(x: 920, y: 520, width: 200, height: 100))

        // 2. Clicking the target window succeeds.
        let clickTarget = try RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: 1000, y: 600),
            end: CGPoint(x: 1000, y: 600),
            windows: windows,
            on: display,
            privateTargetApp: "FixtureApp",
            targetWindows: [targetWin]
        ).get()
        #expect(clickTarget.bounds == targetWin)

        // 3. Clicking another app's window is refused with a plain message.
        let clickOther = RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: 200, y: 200),
            end: CGPoint(x: 200, y: 200),
            windows: windows,
            on: display,
            privateTargetApp: "FixtureApp",
            targetWindows: [targetWin]
        )
        #expect(clickOther == .failure(.outsideTargetApp("FixtureApp")))
        if case .failure(let err) = clickOther {
            #expect(err.message.contains("FixtureApp") && err.message.contains("Private mode"))
        }

        // 4. Dragging partially outside the target app is refused (never widens Private mode).
        let partial = RegionSelectionLogic.resolvePointerGesture(
            start: CGPoint(x: 850, y: 520),
            end: CGPoint(x: 1050, y: 620),
            windows: windows,
            on: display,
            privateTargetApp: "FixtureApp",
            targetWindows: [targetWin]
        )
        #expect(partial == .failure(.outsideTargetApp("FixtureApp")))

        // 5. Render itself enforces Private mode even if called directly.
        let full = try Self.makeImage(width: 288, height: 180) { _, _ in (200, 200, 200) }
        #expect(throws: RegionSelectionError.outsideTargetApp("FixtureApp")) {
            _ = try RegionCrop.render(
                image: full,
                display: display,
                selection: otherWin,
                privateTargetApp: "FixtureApp",
                targetWindows: [targetWin]
            )
        }
    }

    @Test func toolbarStaysInsideDisplayBounds() {
        let displaySize = CGSize(width: 1200, height: 800)
        let barSize = CGSize(width: 460, height: 42)
        // Normal selection near top -> toolbar sits below it.
        let below = RegionSelectionLogic.toolbarOrigin(
            for: CGRect(x: 300, y: 100, width: 300, height: 200),
            toolbarSize: barSize,
            in: displaySize
        )
        #expect(below.y == 310)
        #expect(below.x >= 12 && below.x + barSize.width <= displaySize.width - 12)
        // Selection near bottom -> toolbar flips above it.
        let above = RegionSelectionLogic.toolbarOrigin(
            for: CGRect(x: 300, y: 650, width: 300, height: 130),
            toolbarSize: barSize,
            in: displaySize
        )
        #expect(above.y + barSize.height <= 650)
        // Full-screen selection -> toolbar sits inside near bottom edge.
        let inside = RegionSelectionLogic.toolbarOrigin(
            for: CGRect(x: 0, y: 0, width: 1200, height: 800),
            toolbarSize: barSize,
            in: displaySize
        )
        #expect(inside.y >= 12 && inside.y + barSize.height <= displaySize.height - 12)
    }
}
