import CoreGraphics
import Foundation
import FreefallCore
import ScreenCaptureKit

/// One bounded canvas in Quartz order. Scale logical points uniformly so a
/// Retina display doesn't crowd out its neighbors. Round shared edges once.
struct OverviewLayout {
    typealias Tile = Mapping.Tile
    let area: DisplayGeometry
    var mapping: Mapping {
        var m = Mapping(shotW: width, shotH: height, display: area)
        m.tiles = tiles
        return m
    }

    func matches(_ displays: [DisplayGeometry]) -> Bool {
        tiles.map(\.display).sorted { $0.id < $1.id } == displays.sorted { $0.id < $1.id }
    }

    let width: Int
    let height: Int
    let tiles: [Tile]

    init?(_ displays: [DisplayGeometry], maxEdge: Int = 2560) {
        guard !displays.isEmpty, (1...4096).contains(maxEdge),
              Set(displays.map(\.id)).count == displays.count else { return nil }
        var bounds = CGRect.null
        for d in displays {
            guard d.widthPt > 0, d.heightPt > 0 else { return nil }
            bounds = bounds.union(CGRect(x: d.x, y: d.y, width: d.widthPt, height: d.heightPt))
        }
        area = DisplayGeometry(id: 0, x: bounds.minX, y: bounds.minY,
                               widthPt: bounds.width, heightPt: bounds.height, scale: 1)
        let scale = min(1, Double(maxEdge) / max(bounds.width, bounds.height))
        func x(_ p: Double) -> Double { ((p - bounds.minX) * scale).rounded() }
        func y(_ p: Double) -> Double { ((p - bounds.minY) * scale).rounded() }
        width = Int(x(bounds.maxX))
        height = Int(y(bounds.maxY))
        var result = [Tile]()
        for d in displays {
            let rect = CGRect(x: x(d.x), y: y(d.y), width: x(d.x + d.widthPt) - x(d.x),
                              height: y(d.y + d.heightPt) - y(d.y))
            guard !rect.isEmpty, !result.contains(where: { $0.rect.intersects(rect) }) else { return nil }
            result.append(Tile(display: d, rect: rect))
        }
        tiles = result
    }

    /// Empty space between displays must never resolve to a click.
    func target(at point: CGPoint) -> (id: UInt32, point: CGPoint)? {
        guard let tile = tiles.first(where: { $0.rect.contains(point) }) else { return nil }
        let r = tile.rect
        let mapping = Mapping(shotW: Int(r.width), shotH: Int(r.height), display: tile.display)
        let p = mapping.toGlobal(floor(point.x - r.minX), floor(point.y - r.minY))
        return (tile.display.id, CGPoint(x: p.x, y: p.y))
    }

    func render(_ images: [UInt32: CGImage]) throws -> CGImage {
        guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
            throw DisplayOverview.Failure.render
        }
        context.setFillColor(gray: 0, alpha: 1)
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        for tile in tiles {
            guard let image = images[tile.display.id] else { throw DisplayOverview.Failure.layoutChanged }
            var rect = tile.rect
            rect.origin.y = CGFloat(height) - rect.maxY
            context.draw(image, in: rect)
        }
        guard let result = context.makeImage() else { throw DisplayOverview.Failure.render }
        return result
    }
}

enum DisplayOverview {
    enum Failure: Error { case layoutChanged, render }

    static func capture(_ layout: OverviewLayout, includeOwn: Bool) async throws -> CGImage {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        let images = try await withThrowingTaskGroup(of: (UInt32, CGImage).self) { group in
            for tile in layout.tiles {
                let id = tile.display.id
                guard let display = content.displays.first(where: { $0.displayID == id }) else {
                    throw Failure.layoutChanged
                }
                group.addTask {
                    let filter = ScreenCapturer.displayFilter(display, content: content, includeOwn: includeOwn,
                                                              me: ProcessInfo.processInfo.processIdentifier)
                    let config = SCStreamConfiguration()
                    config.width = Int(tile.rect.width)
                    config.height = Int(tile.rect.height)
                    config.showsCursor = false
                    let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
                    return (id, image)
                }
            }
            var images = [UInt32: CGImage]()
            for try await (id, image) in group { images[id] = image }
            return images
        }
        guard layout.matches(Displays.all()) else {
            throw Failure.layoutChanged
        }
        return try layout.render(images)
    }
}
