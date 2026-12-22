import Foundation
import Testing
@testable import FreefallCore

/// Settings > Displays and the off-display signal (#2620), without real screens.
@Suite struct DisplayMapTests {
    // A laptop with a larger display to its left, slightly higher.
    let laptop = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2)
    let studio = DisplayGeometry(id: 2, x: -2560, y: -300, widthPt: 2560, heightPt: 1440, scale: 2)

    @Test func drawsEveryDisplayToOneScaleInsideTheCanvas() throws {
        let rects = DisplayMap.layout([laptop, studio], in: CGSize(width: 400, height: 160))
        let a = try #require(rects[1]), b = try #require(rects[2])
        #expect(b.maxX <= a.minX)  // the studio display is drawn to the left
        #expect(b.minY < a.minY)  // and higher, as arranged
        let canvas = CGRect(x: 0, y: 0, width: 400, height: 160)
        #expect(canvas.contains(a) && canvas.contains(b))
        // One scale for both: their drawn widths keep the real ratio.
        #expect(abs((b.width + 4) / (a.width + 4) - 2560.0 / 1512.0) < 0.01)
        #expect(DisplayMap.layout([], in: CGSize(width: 400, height: 160)).isEmpty)
        #expect(DisplayMap.layout([laptop], in: CGSize(width: 10, height: 10)).isEmpty)
    }

    @Test func saysWhenTheFrontWindowIsOnAnotherDisplay() {
        let both = [laptop, studio]
        #expect(DisplayMap.offDisplay(center: (-1000, 200), captured: laptop, displays: both) == true)
        #expect(DisplayMap.offDisplay(center: (700, 500), captured: laptop, displays: both) == false)
        #expect(DisplayMap.offDisplay(center: (5000, 5000), captured: laptop, displays: both) == nil)  // on no display
        #expect(DisplayMap.offDisplay(center: nil, captured: laptop, displays: both) == nil)
        #expect(DisplayMap.offDisplay(center: (-1000, 200), captured: laptop, displays: [laptop]) == nil)
        #expect(DisplayMap.sizeLabel(laptop) == "1512×982")
    }
}
