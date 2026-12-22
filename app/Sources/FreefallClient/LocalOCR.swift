import AppKit
import CoreGraphics
import Foundation
import FreefallCore
import ImageIO
import Vision

/// Local screen OCR with Apple's Vision framework: the OS's own engine, on
/// this Mac only. No image or text is sent to a cloud OCR service.
///
/// The frame's JPEG (already masked and cropped by the capture) is decoded
/// into a `CGImage`; each recognised text observation becomes one line with
/// its box converted from Vision's normalized bottom-left coordinates into
/// pixels of the captured frame (origin top-left). Rows are left untrusted:
/// `OCRTable` builds the element table with `source: "ocr"` and drops lines
/// over password fields.
public enum LocalOCR {
    public static var available: Bool { true }

    public static func recognize(jpeg: Data, width: Int, height: Int) -> [OCRLine] {
        guard width > 0, height > 0,
              let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
        else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = true
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        do {
            try handler.perform([request])
        } catch {
            return []
        }
        let iw = Double(image.width), ih = Double(image.height)
        guard iw > 0, ih > 0 else { return [] }
        let sx = Double(width) / iw, sy = Double(height) / ih
        var out: [OCRLine] = []
        for observation in request.results ?? [] {
            guard let text = observation.topCandidates(1).first?.string,
                  !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            else { continue }
            let bb = observation.boundingBox  // normalized, origin bottom-left
            let x1 = bb.minX * iw * sx
            let y1 = (1 - bb.maxY) * ih * sy
            let x2 = bb.maxX * iw * sx
            let y2 = (1 - bb.minY) * ih * sy
            let x = max(0, min(width, Int(x1.rounded(.down))))
            let y = max(0, min(height, Int(y1.rounded(.down))))
            let r = max(0, min(width, Int(x2.rounded(.up))))
            let b = max(0, min(height, Int(y2.rounded(.up))))
            guard r > x, b > y else { continue }
            out.append(OCRLine(text: text, rect: [x, y, r - x, b - y]))
        }
        return out
    }
}
