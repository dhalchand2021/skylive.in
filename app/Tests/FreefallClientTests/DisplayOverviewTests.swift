import CoreGraphics
import Foundation
import FreefallCore
import Testing
@testable import FreefallClient

@Suite struct DisplayOverviewTests {
    private func display(_ id: UInt32, _ x: Double, _ y: Double, portrait: Bool = false) -> DisplayGeometry {
        DisplayGeometry(id: id, x: x, y: y, widthPt: portrait ? 1080 : 1920,
                        heightPt: portrait ? 1920 : 1080, scale: id == 1 ? 2 : 1)
    }

    @Test func sevenDisplaysWithNegativeOriginsAndGaps() throws {
        let displays = desktop
        let layout = try #require(OverviewLayout(displays))
        #expect(layout.width == 2560)
        #expect(layout.height == 781)
        #expect(layout.tiles.count == 7)
        #expect(layout.target(at: .zero) == nil)
        #expect(layout.target(at: CGPoint(x: 2560, y: 300)) == nil)
        for tile in layout.tiles {
            let r = tile.rect
            let hit = try #require(layout.target(at: CGPoint(x: r.midX, y: r.midY)))
            #expect(hit.id == tile.display.id)
            #expect(tile.display.contains(hit.point.x, hit.point.y))
        }
    }

    @Test func invalidLayouts() {
        let main = display(1, 0, 0)
        #expect(OverviewLayout([]) == nil)
        #expect(OverviewLayout([main, main]) == nil)
        #expect(OverviewLayout([main, display(2, 100, 0)]) == nil)
        #expect(OverviewLayout([main], maxEdge: 0) == nil)
    }

    @Test func verticallyStackedImagesAndSeam() throws {
        let layout = try #require(OverviewLayout([display(1, 0, 0), display(2, 0, -1080)], maxEdge: 16))
        let context = try #require(CGContext(data: nil, width: 2, height: 2, bitsPerComponent: 8,
                                            bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0))
        func solid(_ value: CGFloat) throws -> CGImage {
            context.setFillColor(gray: value, alpha: 1)
            context.fill(CGRect(x: 0, y: 0, width: 2, height: 2))
            return try #require(context.makeImage())
        }
        let top = try solid(1), bottom = try solid(0)
        #expect(throws: DisplayOverview.Failure.self) { try layout.render([2: top]) }
        let result = try layout.render([1: bottom, 2: top])
        let data = try #require(result.dataProvider?.data)
        let pixels = try #require(CFDataGetBytePtr(data))
        #expect(pixels[0] == 255)
        #expect(pixels[result.bytesPerRow * 8] == 0)
        #expect(layout.target(at: CGPoint(x: 0, y: 7))?.id == 2)
        #expect(layout.target(at: CGPoint(x: 0, y: 8))?.id == 1)
    }

    private var desktop: [DisplayGeometry] {
        [display(1, 0, 0, portrait: true), display(2, -6000, 0, portrait: true),
         display(3, -4920, 0, portrait: true), display(4, -3840, -240),
         display(5, -3840, 840), display(6, -1920, -240), display(7, -1920, 840)]
    }

    @Test func driveUsesEachTileAndRefusesGaps() throws {
        let layout = try #require(OverviewLayout(desktop))
        let sink = RecordingPoster()
        let drive = Executor(mode: .drive, poster: sink)
        let map = layout.mapping
        for tile in layout.tiles {
            let r = tile.rect
            for p in [CGPoint(x: r.midX, y: r.midY), r.origin, CGPoint(x: r.maxX - 1, y: r.maxY - 1)] {
                let x = Int(p.x), y = Int(p.y)
                let result = drive.execute(.click(x: x, y: y, button: .left, count: 1), mapping: map)
                #expect(result.ok)
                let down = try #require(sink.log.first { $0.0.kind == .mouseDown }?.0)
                let gx = try #require(down.x), gy = try #require(down.y)
                #expect(tile.display.contains(gx, gy))
                #expect(map.toShot(gx, gy)?.x == x && map.toShot(gx, gy)?.y == y)
                sink.clear()
            }
        }
        // A move returned by Gemma for the orange lower-right landscape screen.
        let parsed = CommandParser.parse("move 1821 585", width: map.shotW, height: map.shotH)
        let move = try #require(parsed?.command)
        #expect(drive.execute(move, mapping: map).ok)
        let event = try #require(sink.log.first?.0)
        #expect(event.kind == .mouseMove)
        let x = try #require(event.x), y = try #require(event.y)
        #expect(abs(x + 960) < 3 && abs(y - 1380) < 3)
        sink.clear()
        #expect(!drive.execute(.click(x: 0, y: 0, button: .left, count: 1), mapping: map).ok)
        #expect(!drive.execute(.drag(x1: 200, y1: 300, x2: 0, y2: 0), mapping: map).ok)
        #expect(sink.log.isEmpty)
        #expect(drive.execute(.drag(x1: 200, y1: 300, x2: 2300, y2: 300), mapping: map).ok)
        #expect(sink.log.last?.0.kind == .mouseUp)
        #expect(layout.matches(desktop.reversed()))
        #expect(!layout.matches(Array(desktop.dropLast())))
    }

    @Test func privateCaptureAndExternalBrainsNeverUseOverview() {
        var c = SessionConfig()
        c.mode = .drive
        c.ownerToken = "test"
        #expect(!c.usesOverview)
        c.allDisplays = true
        #expect(c.usesOverview)
        c.captureMode = .app
        #expect(!c.usesOverview)
        c.captureMode = .screen
        c.ownerToken = nil
        #expect(!c.usesOverview)
        c.ownerToken = "test"
        c.captureEnabled = false
        #expect(!c.usesOverview)
    }

    @Test func syntheticOverviewRespectsPasswordHold() throws {
        let layout = try #require(OverviewLayout(desktop))
        var images = [UInt32: CGImage]()
        let colors: [(CGFloat, CGFloat, CGFloat)] = [(1, 0, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                                                    (1, 1, 0), (0, 1, 1), (1, 0.5, 0)]
        for (d, color) in zip(desktop, colors) {
            let ctx = try #require(CGContext(data: nil, width: 10, height: 10, bitsPerComponent: 8,
                                             bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                             bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue))
            ctx.setFillColor(red: color.0, green: color.1, blue: color.2, alpha: 1)
            ctx.fill(CGRect(x: 0, y: 0, width: 10, height: 10))
            images[d.id] = try #require(ctx.makeImage())
        }
        let image = try layout.render(images)
        var options = CaptureOptions()
        options.overview = layout
        var frames = [CapturedFrame]()
        let c = ScreenCapturer(options: options, clock: SessionClock()) { frames.append($0) }
        c.secureFields = { _ in .hold(.noAccess) }
        c.sendOverview(image, layout: layout, captured: 0)
        #expect(frames.isEmpty)
        c.secureFields = { _ in .mask([]) }
        c.sendOverview(image, layout: layout, captured: 0)
        let frame = try #require(frames.first)
        #expect(frame.mapping == layout.mapping)
        #expect(frame.meta.region == [-6000, -240, 7080, 2160])
        #expect(frame.meta.display == 0)
    }
}
