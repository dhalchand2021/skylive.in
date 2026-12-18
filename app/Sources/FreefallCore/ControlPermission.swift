import Foundation

/// The macOS permission that lets Freefall press and type in other apps.
/// macOS 27.3 moved it from Accessibility to "System & App Protection
/// Override" (support.apple.com/149699), and the Accessibility link opens
/// that page. Freefall names the page the user lands on, and says that it can
/// be limited to chosen apps (public #1508).
public enum ControlPermission {
    public static let overrideName = "System & App Protection Override"

    static func movesToOverride(_ v: OperatingSystemVersion) -> Bool {
        v.majorVersion > 27 || (v.majorVersion == 27 && v.minorVersion >= 3)
    }

    /// The name System Settings shows for it on macOS `v`.
    public static func name(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String {
        movesToOverride(v) ? overrideName : "Accessibility"
    }

    /// Lines under the permission row, nil where the old name still holds.
    public static func note(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String? {
        guard movesToOverride(v) else { return nil }
        return "On this macOS, Accessibility for apps like Freefall is called \(overrideName). "
            + "You can choose only the apps Freefall may control (Ask First or At Any Time) "
            + "instead of Bypass System Protections. "
            + (missingNote(v) ?? "")
    }

    /// On 27.3+ the page does not let any app add itself: only apps Apple has
    /// given an accessibility designation to are listed, so a copy of Freefall
    /// without one cannot appear in it (public #1508).
    public static func missingNote(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String? {
        guard movesToOverride(v) else { return nil }
        return "Freefall cannot add itself to this page. It lists only apps with Apple's accessibility "
            + "designation, which Apple grants on request, so until Apple lists Freefall it will not appear here."
    }
}
