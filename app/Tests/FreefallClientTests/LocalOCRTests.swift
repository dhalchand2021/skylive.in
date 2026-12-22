import AppKit
import CoreGraphics
import CoreText
import XCTest
@testable import FreefallClient
@testable import FreefallCore

final class LocalOCRTests: XCTestCase {
    /// A synthetic canvas: white background with `text` drawn in large black
    /// Helvetica through CoreText, encoded as JPEG, the same way a captured
    /// frame reaches `LocalOCR`.
    private func canvas(_ label: String, width: Int, height: Int) -> Data? {
        guard let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8,
            samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0
        ), let context = NSGraphicsContext(bitmapImageRep: rep) else { return nil }
        rep.size = NSSize(width: width, height: height)
        NSGraphicsContext.saveGraphicsState()
        let ctx = context.cgContext
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        let font = CTFontCreateWithName("Helvetica-Bold" as CFString, 96, nil)
        let text = NSAttributedString(string: label, attributes: [
            NSAttributedString.Key(rawValue: kCTFontAttributeName as String): font,
            NSAttributedString.Key(rawValue: kCTForegroundColorAttributeName as String):
                CGColor(gray: 0, alpha: 1),
        ])
        let line = CTLineCreateWithAttributedString(text as CFAttributedString)
        ctx.textPosition = CGPoint(x: 40, y: CGFloat(height) / 2 - 40)
        CTLineDraw(line, ctx)
        NSGraphicsContext.restoreGraphicsState()
        return rep.representation(using: .jpeg, properties: [.compressionFactor: 0.7])
    }

    func testVisionReadsSyntheticCanvasAndClicksItsBox() {
        XCTAssertTrue(LocalOCR.available)
        let width = 1280, height = 800
        guard let jpeg = canvas("Send", width: width, height: height) else {
            XCTFail("no synthetic canvas")
            return
        }
        let lines = LocalOCR.recognize(jpeg: jpeg, width: width, height: height)
        XCTAssertTrue(lines.contains { $0.text.lowercased().contains("send") }, "\(lines)")
        // Mixed DPI: 1280x800 pixels are 640x400 points on this 2x display.
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 640, heightPt: 400, scale: 2)
        let mapping = Mapping(shotW: width, shotH: height, display: display)
        let (rows, truncated) = OCRTable.rows(lines, frame: [width, height], mapping: mapping) { _ in [] }
        XCTAssertFalse(rows.isEmpty)
        XCTAssertFalse(truncated)
        guard let row = rows.first(where: { ($0.title ?? "").lowercased().contains("send") }) else {
            XCTFail("no Send row in \(rows)")
            return
        }
        XCTAssertEqual(row.role, "text")
        XCTAssertEqual(row.source, "ocr")
        XCTAssertNil(row.enabled)
        let box = OCRTable.globalRect([row.x, row.y, row.w, row.h], mapping: mapping)
        XCTAssertGreaterThanOrEqual(box.minX, 0)
        XCTAssertGreaterThanOrEqual(box.minY, 0)
        XCTAssertLessThanOrEqual(box.maxX, 640)
        XCTAssertLessThanOrEqual(box.maxY, 400)
        // Clicking the OCR box goes through the same dry-run path as a pixel
        // click: planned events, nothing posted.
        let snapshot = OCRTable.snapshot(row, mapping: mapping)
        let executor = Executor(mode: .dryRun)
        let outcome = executor.executeOcrElement(.pressElement(n: row.n ?? 1), snapshot: snapshot, mapping: mapping)
        XCTAssertTrue(outcome.ok, "\(outcome.error ?? "")")
        XCTAssertEqual(outcome.via, "dry-run")
        XCTAssertFalse(outcome.planned.isEmpty)
        // type #N and focus #N are refused: OCR text is not a field.
        for command in [Command.typeElement(n: 1, text: "hi"), .focusElement(n: 1)] {
            let refused = executor.executeOcrElement(command, snapshot: snapshot, mapping: mapping)
            XCTAssertFalse(refused.ok)
            XCTAssertTrue((refused.error ?? "").contains("OCR text is not a field"))
        }
    }
}
