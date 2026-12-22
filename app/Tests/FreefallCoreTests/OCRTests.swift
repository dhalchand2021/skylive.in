import CoreGraphics
import Foundation
import XCTest
@testable import FreefallCore

final class OCRTests: XCTestCase {
    /// A 2x Retina display: 1280x800 pixels are 640x400 points.
    private func mapping(_ scale: Double = 2, origin: (Double, Double) = (0, 0)) -> Mapping {
        let d = DisplayGeometry(id: 1, x: origin.0, y: origin.1, widthPt: 1280 / scale, heightPt: 800 / scale, scale: scale)
        return Mapping(shotW: 1280, shotH: 800, display: d)
    }

    func testOCRRowsAreUntrustedScreenTextInReadingOrder() {
        let lines = [
            OCRLine(text: "  Save\tnow  ", rect: [300, 120, 80, 20]),
            OCRLine(text: "", rect: [0, 0, 10, 10]),
            OCRLine(text: "Go", rect: [20, 10, 20, 10]),
            OCRLine(text: "Close", rect: [400, 120, 40, 20]),
            OCRLine(text: "Offscreen", rect: [5000, 5000, 10, 10]),
        ]
        let (rows, truncated) = OCRTable.rows(lines, frame: [1280, 800], mapping: mapping()) { _ in [] }
        XCTAssertFalse(truncated)
        XCTAssertEqual(rows.map(\.n), [1, 2, 3])
        XCTAssertEqual(rows.map(\.title), ["Go", "Save now", "Close"])
        XCTAssertEqual(rows.map(\.role), ["text", "text", "text"])
        XCTAssertEqual(rows.map(\.source), ["ocr", "ocr", "ocr"])
        XCTAssertNil(rows[0].enabled, "OCR rows are never app controls")
        XCTAssertEqual(rows[1].x, 300)
        XCTAssertEqual(rows[1].y, 120)
        let data = try! JSONEncoder().encode(rows[1])
        let object = try! JSONSerialization.jsonObject(with: data) as! [String: Any]
        XCTAssertEqual(object["source"] as? String, "ocr")
        XCTAssertEqual(object["title"] as? String, "Save now")
        XCTAssertNil(object["enabled"])
    }

    func testOCRBoxesSkipPasswordFieldsAndMapMixedDPI() {
        // 125% display with a negative origin: the box maps into global
        // points and back through the same mapping.
        let d = DisplayGeometry(id: 2, x: -960, y: 0, widthPt: 1024, heightPt: 640, scale: 1.25)
        let m = Mapping(shotW: 1280, shotH: 800, display: d)
        let lines = [
            OCRLine(text: "Type here", rect: [100, 100, 80, 20]),
            OCRLine(text: "secret", rect: [220, 100, 80, 20]),
        ]
        let field = CGRect(x: d.x + 200 * d.widthPt / 1280, y: d.y + 90 * d.heightPt / 800,
                           width: 120 * d.widthPt / 1280, height: 40 * d.heightPt / 800)
        let (rows, _) = OCRTable.rows(lines, frame: [1280, 800], mapping: m) { centre in
            // Only the app under the second line reports the password field.
            centre.x > d.x + 220 * d.widthPt / 1280 ? [field] : []
        }
        XCTAssertEqual(rows.map(\.title), ["Type here"])
        let g = OCRTable.globalRect([100, 100, 80, 20], mapping: m)
        XCTAssertEqual(g.minX, d.x + 100 * d.widthPt / 1280, accuracy: 1e-9)
        XCTAssertEqual(g.width, 80 * d.widthPt / 1280, accuracy: 1e-9)
        let shot = m.toShot(g.midX, g.midY)
        XCTAssertNotNil(shot)
        XCTAssertEqual(Double(shot!.x), 100 + 40, accuracy: 1.0)
        XCTAssertEqual(Double(shot!.y), 100 + 10, accuracy: 1.0)
    }

    func testOCRCapsTextAndElementCount() {
        let many = (0..<200).map { i in
            OCRLine(text: "word", rect: [(i % 20) * 40, (i / 20) * 40, 20, 12])
        }
        let (rows, truncated) = OCRTable.rows(many, frame: [1280, 800], mapping: mapping(1)) { _ in [] }
        XCTAssertEqual(rows.count, 150)
        XCTAssertTrue(truncated)
        let long = OCRLine(text: String(repeating: "x", count: 300), rect: [10, 10, 40, 16])
        let (one, _) = OCRTable.rows([long], frame: [1280, 800], mapping: mapping(1)) { _ in [] }
        XCTAssertEqual(one[0].title?.count ?? -1, 200)
    }
}
