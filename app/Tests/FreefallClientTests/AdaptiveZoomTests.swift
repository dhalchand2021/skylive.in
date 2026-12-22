import CoreImage
import Foundation
import FreefallCore
import Testing
@testable import FreefallClient

@Suite struct AdaptiveZoomTests {
    let screens = [
        DisplayGeometry(id: 1, x: -1920, y: -200, widthPt: 1920, heightPt: 1080, scale: 1),
        DisplayGeometry(id: 2, x: 0, y: 0, widthPt: 1080, heightPt: 1920, scale: 2)
    ]

    @Test func negativeOriginAndRotatedRetina() throws {
        let layout = try #require(OverviewLayout(screens, maxEdge: 1500))
        let region = try #require(DetailRegion(.inspect(x: 10, y: 20, w: 300, h: 200), layout: layout))
        #expect(region.area.x == -1900 && region.area.y == -160)
        #expect(region.width == 600 && region.height == 400)
        let portrait = try #require(DetailRegion(.inspect(x: 960, y: 100, w: 540, h: 960), layout: layout))
        #expect(portrait.area == screens[1])
        #expect(portrait.width == 1080 && portrait.height == 1920)
        #expect(DetailRegion(.inspect(x: 940, y: 200, w: 60, h: 70), layout: layout) == nil)
        #expect(DetailRegion(.inspect(x: 1000, y: 10, w: 80, h: 40), layout: layout) == nil)
        #expect(DetailRegion(.inspect(x: 0, y: 0, w: Int.max, h: 20), layout: layout) == nil)
        #expect(DetailRegion(.click(x: 0, y: 0, button: .left, count: 1), layout: layout) == nil)
    }

    @Test func detailUsesSecureMaskAndRefusesLayoutChanges() throws {
        let layout = try #require(OverviewLayout(screens, maxEdge: 1500))
        let region = try #require(DetailRegion(.inspect(x: 10, y: 20, w: 300, h: 200), layout: layout))
        var options = CaptureOptions()
        options.overview = layout
        let c = ScreenCapturer(options: options, clock: SessionClock()) { _ in Issue.record("unexpected stream frame") }
        c.displays = { screens }
        let white = CIImage(color: .white).cropped(to: CGRect(x: 0, y: 0, width: 600, height: 400))
        let image = try #require(c.ci.createCGImage(white, from: white.extent))
        c.secureFields = { _ in .hold(.noAccess) }
        #expect(c.encodeDetail(image, region: region, layout: layout) == nil)
        c.secureFields = { _ in .mask([CGRect(x: -1900, y: -160, width: 150, height: 400)]) }
        let data = try #require(c.encodeDetail(image, region: region, layout: layout))
        let result = try #require(CIImage(data: data))
        func pixel(_ x: Int) -> UInt8 {
            var rgba = [UInt8](repeating: 0, count: 4)
            c.ci.render(result, toBitmap: &rgba, rowBytes: 4, bounds: CGRect(x: x, y: 200, width: 1, height: 1),
                        format: .RGBA8, colorSpace: CGColorSpaceCreateDeviceRGB())
            return rgba[0]
        }
        #expect(pixel(40) < 10 && pixel(400) > 245)
        c.displays = { [] }
        #expect(c.encodeDetail(image, region: region, layout: layout) == nil)
        c.displays = { screens }
        c.stop()
        #expect(c.encodeDetail(image, region: region, layout: layout) == nil)
    }
}
