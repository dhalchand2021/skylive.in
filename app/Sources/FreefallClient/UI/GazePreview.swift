import AppKit
import FreefallCore
import SwiftUI

/// The settings sample and the local preview use the same strokes as mark_gaze.
public struct GazeRing: View {
    public static let radii = 8...64
    public static func clamp(_ radius: Int) -> Int { min(radii.upperBound, max(radii.lowerBound, radius)) }

    let radius: Int
    public init(radius: Int) { self.radius = Self.clamp(radius) }

    public var body: some View {
        GeometryReader { geo in
            let scale = geo.size.width / Double(radius * 2)
            let stroke = Double(min(4, radius / 4)) * scale
            ZStack {
                Circle().strokeBorder(.black, lineWidth: stroke + 2 * scale)
                Circle().inset(by: scale).strokeBorder(Color(red: 1, green: 23/255, blue: 200/255), lineWidth: stroke)
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// A dedicated click-through panel so even "Let the model see Freefall"
/// can exclude the preview independently of the buddy and other windows.
final class GazePreview {
    private let panel = NSPanel(contentRect: CGRect(x: 0, y: 0, width: 1, height: 1),
                                styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    private let host = NSHostingView(rootView: GazeRing(radius: 16))
    var windowID: CGWindowID { CGWindowID(panel.windowNumber) }

    init() {
        panel.level = .screenSaver
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        panel.sharingType = .none
        host.sizingOptions = []
        host.isHidden = true
        panel.contentView = host
        // Register this transparent window before ScreenCaptureKit builds its filter.
        panel.orderFrontRegardless()
        OwnWindows.set(panel.windowNumber, ignoresMouseEvents: true)
    }

    static func bounds(_ pixel: [Int], in mapping: Mapping, mainHeight: Double) -> CGRect {
        let center = mapping.toGlobal(Double(pixel[0]), Double(pixel[1]))
        let (x, y) = DisplayGeometry.quartzToAppKit(center.x, center.y, mainHeight: mainHeight)
        let radius = Double(pixel[2]) * mapping.display.widthPt / Double(mapping.shotW)
        return CGRect(x: x - radius, y: y - radius, width: 2 * radius, height: 2 * radius)
    }

    func show(_ pixel: [Int], in mapping: Mapping) {
        if host.rootView.radius != pixel[2] { host.rootView = GazeRing(radius: pixel[2]) }
        var rect = Self.bounds(pixel, in: mapping, mainHeight: CGDisplayBounds(CGMainDisplayID()).height)
        rect.origin = CGPoint(x: rect.minX.rounded(), y: rect.minY.rounded())
        rect.size = CGSize(width: rect.width.rounded(), height: rect.height.rounded())
        if rect != panel.frame { panel.setFrame(rect, display: true) }
        host.isHidden = false
    }

    func hide() { host.isHidden = true }

    func close() {
        OwnWindows.set(panel.windowNumber, ignoresMouseEvents: false)
        panel.close()
    }
}
