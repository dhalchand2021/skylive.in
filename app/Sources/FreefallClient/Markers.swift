import AppKit
import CoreGraphics
import CoreText
import Foundation
import FreefallCore
import ImageIO

/// Optional numbered Set-of-Mark markers on the copy of the screenshot sent
/// to the model: a red badge with the element's table number at the box's
/// top-left corner, clamped inside the image. Drawn on the decoded frame
/// and encoded again; the user's screen is never touched.
public enum Markers {
    public static func draw(jpeg: Data, width: Int, height: Int, marks: [(Int, CGRect)]) -> Data? {
        guard !marks.isEmpty, width > 0, height > 0,
              let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
              let space = CGColorSpace(name: CGColorSpace.sRGB),
              let ctx = CGContext(data: nil, width: image.width, height: image.height, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: space,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return nil }
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        let side = CGFloat(max(16, min(36, Int((Double(min(image.width, image.height)) * 0.03).rounded()))))
        let font = CTFontCreateWithName("Helvetica-Bold" as CFString, side * 0.55, nil)
        for (n, rect) in marks {
            guard n >= 1, n <= 999 else { continue }
            let left = CGFloat(max(0, min(image.width - Int(side), Int(rect.minX))))
            // The box is in frame pixels (origin top-left); CoreGraphics draws
            // with its origin bottom-left.
            let top = CGFloat(max(0, min(image.height - Int(side), Int(rect.minY))))
            let cx = left + side / 2, cy = CGFloat(image.height) - (top + side / 2)
            let r = side / 2
            ctx.setFillColor(CGColor(red: 0.86, green: 0.08, blue: 0.08, alpha: 1))
            ctx.fillEllipse(in: CGRect(x: cx - r, y: cy - r, width: r * 2, height: r * 2))
            let text = NSAttributedString(string: String(n), attributes: [
                NSAttributedString.Key(rawValue: kCTFontAttributeName as String): font,
                NSAttributedString.Key(rawValue: kCTForegroundColorAttributeName as String):
                    CGColor(red: 1, green: 1, blue: 1, alpha: 1),
            ])
            let line = CTLineCreateWithAttributedString(text as CFAttributedString)
            var ascent: CGFloat = 0, descent: CGFloat = 0, leading: CGFloat = 0
            let tw = CGFloat(CTLineGetTypographicBounds(line, &ascent, &descent, &leading))
            ctx.textPosition = CGPoint(x: cx - tw / 2, y: cy - (ascent - descent) / 2)
            CTLineDraw(line, ctx)
        }
        guard let out = ctx.makeImage() else { return nil }
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, "public.jpeg" as CFString, 1, nil)
        else { return nil }
        CGImageDestinationAddImage(dest, out, [kCGImageDestinationLossyCompressionQuality: 0.7] as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { return nil }
        return data as Data
    }
}
