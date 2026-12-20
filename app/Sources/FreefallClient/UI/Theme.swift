import AppKit
import Combine
import SwiftUI

/// Live macOS display accessibility preferences for SwiftUI views to observe.
public final class AccessibilitySettings: ObservableObject {
    public static let shared = AccessibilitySettings()

    @Published public var reduceMotion: Bool
    @Published public var reduceTransparency: Bool
    @Published public var increaseContrast: Bool
    @Published public var differentiateWithoutColor: Bool

    private let notificationCenter: NotificationCenter
    private var observer: NSObjectProtocol?

    public init(notificationCenter: NotificationCenter = NSWorkspace.shared.notificationCenter) {
        self.notificationCenter = notificationCenter
        let ws = NSWorkspace.shared
        self.reduceMotion = ws.accessibilityDisplayShouldReduceMotion
        self.reduceTransparency = ws.accessibilityDisplayShouldReduceTransparency
        self.increaseContrast = ws.accessibilityDisplayShouldIncreaseContrast
        self.differentiateWithoutColor = ws.accessibilityDisplayShouldDifferentiateWithoutColor
        self.observer = notificationCenter.addObserver(
            forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.refresh()
        }
    }

    deinit {
        if let observer {
            notificationCenter.removeObserver(observer)
        }
    }

    public func refresh() {
        let ws = NSWorkspace.shared
        if reduceMotion != ws.accessibilityDisplayShouldReduceMotion {
            reduceMotion = ws.accessibilityDisplayShouldReduceMotion
        }
        if reduceTransparency != ws.accessibilityDisplayShouldReduceTransparency {
            reduceTransparency = ws.accessibilityDisplayShouldReduceTransparency
        }
        if increaseContrast != ws.accessibilityDisplayShouldIncreaseContrast {
            increaseContrast = ws.accessibilityDisplayShouldIncreaseContrast
        }
        if differentiateWithoutColor != ws.accessibilityDisplayShouldDifferentiateWithoutColor {
            differentiateWithoutColor = ws.accessibilityDisplayShouldDifferentiateWithoutColor
        }
    }
}

/// Freefall design tokens. Every colour, font,
/// radius, spring and timing used by the overlay and the app comes from here.
public enum Theme {
    /// Light/dark colour from two hex values (alpha optional).
    static func dynamic(_ light: UInt32, _ dark: UInt32, la: CGFloat = 1, da: CGFloat = 1) -> Color {
        Color(nsColor: NSColor(name: nil) { app in
            let match = app.bestMatch(from: [
                .accessibilityHighContrastDarkAqua,
                .darkAqua,
                .vibrantDark,
                .accessibilityHighContrastAqua,
                .aqua,
            ])
            let isDark = match == .darkAqua || match == .vibrantDark || match == .accessibilityHighContrastDarkAqua
            return isDark ? NSColor(hex: dark, alpha: da) : NSColor(hex: light, alpha: la)
        })
    }

    public enum Palette {
        public static let canopy = dynamic(0xFF6233, 0xFF7246)
        public static let canopyHi = dynamic(0xFF8F61, 0xFF9C73)
        public static let canopyDeep = dynamic(0xE34A1C, 0xF0582B)
        public static let canopySoft = dynamic(0xFF6233, 0xFF7246, la: 0.12, da: 0.16)
        public static let canopyText = dynamic(0xB83A10, 0xFF7246)
        public static let primaryButtonFill = dynamic(0xB8360E, 0xC63A10)
        public static let sky = dynamic(0x5E9BFF, 0x7EAFFF)
        public static let skyText = dynamic(0x1D5FB8, 0x7EAFFF)
        public static let hold = dynamic(0xF2A600, 0xFFBB2E)
        public static let holdDeep = dynamic(0xD48A00, 0xE8A010)
        public static let holdText = dynamic(0x8A5A00, 0xFFBB2E)
        public static let cutaway = dynamic(0xE3365A, 0xFF5577)
        public static let cutawayText = dynamic(0xC2264A, 0xFF5577)
        public static let landed = dynamic(0x1FA971, 0x38C98B)
        public static let landedText = dynamic(0x117A54, 0x38C98B)
        public static let ink = dynamic(0x15171C, 0xF3F4F7)
        public static let ink2 = dynamic(0x5A606C, 0xA4A9B5)
        public static let ink3 = dynamic(0x636975, 0x9AA0AC)
        public static let hairline = dynamic(0x15171C, 0xFFFFFF, la: 0.10, da: 0.09)
        public static let hairlineStrong = dynamic(0x15171C, 0xFFFFFF, la: 0.16, da: 0.16)
        public static let surface = dynamic(0xFFFFFF, 0x1D1F26)
        public static let surfaceSunken = dynamic(0xF2F3F5, 0x15171C)
        public static let materialTint = dynamic(0xFFFFFF, 0x1E2028, la: 0.72, da: 0.78)
        public static let stratos = Color(nsColor: NSColor(hex: 0x0E1222))

        /// Parse `#RGB` or `#RRGGBB` (leading `#` optional) into a 24-bit sRGB value.
        public static func parseHex(_ raw: String?) -> UInt32? {
            guard var s = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty else { return nil }
            if s.hasPrefix("#") { s.removeFirst() }
            if s.count == 3 {
                s = s.map { "\($0)\($0)" }.joined()
            }
            guard s.count == 6 else { return nil }
            return UInt32(s, radix: 16)
        }

        /// Resolve a semantic token name or hex string, defaulting to `canopy`.
        public static func color(from raw: String?) -> Color {
            let key = raw?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
            switch key {
            case "", "canopy", "orange": return canopy
            case "sky", "blue": return sky
            case "hold", "amber", "yellow": return hold
            case "cutaway", "red": return cutaway
            case "landed", "green": return landed
            case "ink": return ink
            case "white": return .white
            default:
                if let hex = parseHex(key) {
                    return Color(nsColor: NSColor(hex: hex))
                }
                return canopy
            }
        }
    }

    public enum Gradient {
        public static func colors(for s: BuddyState) -> [Color] {
            switch s {
            case .waiting, .paused: return [Palette.hold.opacity(0.85), Palette.hold, Palette.holdDeep]
            case .error: return [Palette.cutaway.opacity(0.85), Palette.cutaway, Palette.cutaway]
            default: return [Palette.canopyHi, Palette.canopy, Palette.canopyDeep]
            }
        }
        public static func body(for s: BuddyState) -> LinearGradient {
            LinearGradient(colors: colors(for: s), startPoint: .topLeading, endPoint: .bottomTrailing)
        }
        /// Altitude: high (cool) to horizon (warm), for onboarding art.
        public static let altitude = LinearGradient(
            colors: [Color(nsColor: NSColor(hex: 0x8DB3EC)), Color(nsColor: NSColor(hex: 0xC9D3EA)), Color(nsColor: NSColor(hex: 0xF6C9A8)), Color(nsColor: NSColor(hex: 0xF4A27C))],
            startPoint: .top, endPoint: .bottom)
    }

    public enum Typography {
        public static let display = Font.system(size: 26, weight: .semibold)
        public static let title = Font.system(size: 15, weight: .semibold)
        public static let headline = Font.system(size: 13, weight: .semibold)
        public static let body = Font.system(size: 13)
        public static let bubble = Font.system(size: 13.5, weight: .medium)
        public static let label = Font.system(size: 12, weight: .semibold)
        public static let callout = Font.system(size: 12)
        public static let caption = Font.system(size: 11, weight: .medium)
        public static let mono = Font.system(size: 11, design: .monospaced)
        public static let monoStrong = Font.system(size: 11, weight: .semibold, design: .monospaced)
    }

    public enum Radius {
        public static let bubble: CGFloat = 14, popover: CGFloat = 14, window: CGFloat = 12, card: CGFloat = 10
        public static let track: CGFloat = 9, field: CGFloat = 8, button: CGFloat = 7, segment: CGFloat = 7
        public static let row: CGFloat = 7, keycap: CGFloat = 8, dockBar: CGFloat = 28
    }

    public enum Space {
        public static let s4: CGFloat = 4, s6: CGFloat = 6, s8: CGFloat = 8, s12: CGFloat = 12
        public static let s16: CGFloat = 16, s20: CGFloat = 20, s24: CGFloat = 24, s32: CGFloat = 32
        public static let popoverPadding: CGFloat = 14
    }

    public enum Motion {
        public static var reduce: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
        static func spring(_ r: Double, _ d: Double) -> Animation {
            reduce ? .easeOut(duration: 0.2) : .spring(response: r, dampingFraction: d)
        }
        public static var snappy: Animation { spring(0.28, 0.82) }
        public static var buddy: Animation { spring(0.42, 0.72) }
        public static var soft: Animation { spring(0.55, 0.90) }
        public static var pop: Animation { spring(0.32, 0.60) }
    }

    public enum Duration {
        public static let micro = 0.12, fast = 0.18, base = 0.24, slow = 0.40
    }

    public enum Buddy {
        public static let size: CGFloat = 28
        public static let tip = CGPoint(x: 3, y: 3)
        public static let tipToCenter = CGSize(width: 13, height: 13)
        public static let restOffset = CGSize(width: 24, height: 20)
        public static let breathPeriod: Double = 3.6
        public static func flightDuration(_ d: CGFloat, speed: Double = 0) -> Double {
            let s = min(max(speed, 0), 1)
            let lo: Double, hi: Double, rate: Double
            if s <= 0.5 {
                let k = s / 0.5
                lo = 0.55 + (0.24 - 0.55) * k
                hi = 1.20 + (0.52 - 1.20) * k
                rate = 900 + (1800 - 900) * k
            } else {
                let k = (s - 0.5) / 0.5
                lo = 0.24 + (0.12 - 0.24) * k
                hi = 0.52 + (0.26 - 0.52) * k
                rate = 1800 + (3200 - 1800) * k
            }
            return min(max(Double(d) / rate, lo), hi)
        }
        public static func arcLift(_ d: CGFloat) -> CGFloat { min(d * 0.22, 110) }
        public static let trailSamples = 12
        public static let trailStep: Double = 0.022
        public static let maxTilt: Double = 40
        public static let pillGap: CGFloat = 22
    }

    public enum Accessibility {
        public static var increaseContrast: Bool { NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast }
        public static var reduceTransparency: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency }
    }
}

/// What the Drop shows. One mapping from protocol labels, in one place.
public enum BuddyState: String, CaseIterable, Sendable {
    case idle, listening, thinking, working, waiting, paused, error, done

    public init(label: String) {
        switch label {
        case "Listening": self = .listening
        case "Thinking": self = .thinking
        case "Working": self = .working
        case "Paused": self = .paused
        case "Waiting for you": self = .waiting
        default: self = .idle
        }
    }

    public var word: String {
        switch self {
        case .idle: return ""
        case .listening: return "Listening"
        case .thinking: return "Thinking"
        case .working: return "Working"
        case .waiting: return "Waiting for you"
        case .paused: return "Paused"
        case .error: return "Error"
        case .done: return "Done"
        }
    }

    public var dot: Color {
        switch self {
        case .waiting, .paused: return Theme.Palette.hold
        case .error: return Theme.Palette.cutaway
        case .done: return Theme.Palette.landed
        default: return Theme.Palette.canopy
        }
    }
}

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
}

/// Material that honours Reduce Transparency and Increase Contrast.
public struct FloatingSurface<S: Shape>: ViewModifier {
    let shape: S
    let material: Material
    public func body(content: Content) -> some View {
        let solid = Theme.Accessibility.reduceTransparency || Theme.Accessibility.increaseContrast
            || ProcessInfo.processInfo.environment["FREEFALL_SOLID"] == "1"
        content
            .background {
                if solid {
                    shape.fill(Theme.Palette.surface)
                } else {
                    shape.fill(material).overlay(shape.fill(Theme.Palette.materialTint))
                }
            }
            .overlay(shape.stroke(Theme.Accessibility.increaseContrast ? Theme.Palette.ink.opacity(0.35) : Theme.Palette.hairline,
                                  lineWidth: Theme.Accessibility.increaseContrast ? 1 : 0.5))
            .shadow(color: .black.opacity(0.16), radius: 9, y: 6)
            .shadow(color: .black.opacity(0.10), radius: 1, y: 1)
    }
}

extension View {
    public func floatingSurface<S: Shape>(_ shape: S, material: Material = .ultraThinMaterial) -> some View {
        modifier(FloatingSurface(shape: shape, material: material))
    }
}
