import CoreImage
import Foundation
import FreefallCore
import ScreenCaptureKit

/// A rectangle in the overview and the same area in Quartz global points.
/// A request spanning screens keeps the existing overview crop.
struct DetailRegion {
    let display: DisplayGeometry
    let area: DisplayGeometry
    let width: Int
    let height: Int

    init?(_ command: Command, layout: OverviewLayout) {
        guard case let .inspect(x, y, w, h) = command, x >= 0, y >= 0, w > 0, h > 0,
              x < layout.width, y < layout.height, w <= layout.width - x, h <= layout.height - y else { return nil }
        let box = CGRect(x: x, y: y, width: w, height: h)
        guard let tile = layout.tiles.first(where: { $0.rect.contains(box) }) else { return nil }
        let d = tile.display, r = tile.rect
        let sx = d.widthPt / r.width, sy = d.heightPt / r.height
        display = d
        area = DisplayGeometry(id: d.id, x: d.x + (box.minX - r.minX) * sx, y: d.y + (box.minY - r.minY) * sy,
                               widthPt: box.width * sx, heightPt: box.height * sy, scale: d.scale)
        (width, height) = Mapping.frameSize(widthPt: area.widthPt, heightPt: area.heightPt,
                                            scale: area.scale, maxEdge: 1920)
        guard width >= 8, height >= 8, width > w || height > h else { return nil }
    }
}

extension ScreenCapturer {
    /// Capture only on request, leaving the continuous stream and pointer mapping alone.
    func detail(_ region: DetailRegion, layout: OverviewLayout) async throws -> Data? {
        guard !stopped, options.mode == .screen, options.targetApp == nil,
              options.overview != nil, layout.matches(displays()) else { return nil }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard !stopped, let screen = content.displays.first(where: { $0.displayID == region.display.id })
        else { return nil }
        let filter = Self.displayFilter(screen, content: content, includeOwn: options.includeOwnWindows,
                                        me: ProcessInfo.processInfo.processIdentifier)
        let config = configuration(for: region.area, full: region.display)
        config.showsCursor = false
        config.width = region.width
        config.height = region.height
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        return await withCheckedContinuation { continuation in
            queue.async { [self] in
                continuation.resume(returning: encodeDetail(image, region: region, layout: layout))
            }
        }
    }

    /// Same serial queue, secure-field checks and own-window policy as the overview.
    func encodeDetail(_ image: CGImage, region: DetailRegion, layout: OverviewLayout) -> Data? {
        guard !stopped, options.mode == .screen, options.targetApp == nil, options.overview != nil,
              image.width == region.width, image.height == region.height, layout.matches(displays()),
              let fields = maskFields(.screen(front: Apps.frontmost?.processIdentifier)) else { return nil }
        let clean = Self.redacted(CIImage(cgImage: image), fields: fields, width: image.width,
                                  height: image.height, area: region.area)
        guard let data = Self.jpeg(clean, quality: 0.91, context: ci), data.count <= 3_000_000,
              !stopped else { return nil }
        return data
    }
}
