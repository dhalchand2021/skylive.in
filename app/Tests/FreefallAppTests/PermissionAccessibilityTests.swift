import AppKit
import SwiftUI
import Testing

@testable import FreefallApp
import FreefallCore

@MainActor
@Test func settingsPermissionButtonsNameTheirActionAndState() {
    // Enable accessibility only in these synthetic rows, without opening Settings.
    func rows(_ control: String, allowed: Bool, request: Bool) -> some View {
        VStack {
            SettingsView.permissionRow("Screen Recording", allowed) {}
            SettingsView.permissionRow(control, !allowed) {}
            SettingsView.permissionRow("Microphone", allowed, request: request) {}
        }
        .environment(\.accessibilityEnabled, true)
        .frame(width: 540, height: 200)
    }
    let before = ControlPermission.name(.init(majorVersion: 27, minorVersion: 2, patchVersion: 0))
    let after = ControlPermission.name(.init(majorVersion: 27, minorVersion: 3, patchVersion: 0))
    let host = NSHostingView(rootView: rows(before, allowed: false, request: true))
    host.frame = CGRect(x: 0, y: 0, width: 540, height: 200)

    func buttons() -> [String: String] {
        host.layoutSubtreeIfNeeded()
        var found = [String: String]()
        func visit(_ node: AnyObject) {
            if node.accessibilityRole?() == .button {
                let value: String = node.accessibilityValue?() ?? ""
                found[node.accessibilityLabel?() ?? ""] = value
            }
            for child in node.accessibilityChildren?() ?? [] { visit(child as AnyObject) }
        }
        visit(host)
        return found
    }
    #expect(buttons() == ["Open System Settings for Screen Recording": "Not enabled",
                          "Open System Settings for \(before)": "Allowed",
                          "Allow Microphone": "Not enabled"])

    host.rootView = rows(after, allowed: true, request: false)
    #expect(buttons() == ["Open System Settings for Screen Recording": "Allowed",
                          "Open System Settings for \(after)": "Not enabled",
                          "Open System Settings for Microphone": "Allowed"])
}
