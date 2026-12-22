// Cases for the Swift rules of .semgrep/freefall.yml, read by `semgrep --test`.
//
// Never compiled and never run: no package lists this file. The comment above
// each line names the rule that must report it (ruleid) or must leave it
// alone (ok).

import AppKit
import Foundation
import Network

// ---------------------------------------------------------------- 7a. OS input outside EventPoster and AX
func osInput(event: CGEvent, element: AXUIElement, app: AXUIElement, pid: pid_t) {
    // ruleid: freefall-app-os-input
    event.post(tap: .cghidEventTap)
    // ruleid: freefall-app-os-input
    event.postToPid(pid)
    // ruleid: freefall-app-os-input
    CGWarpMouseCursorPosition(CGPoint(x: 10, y: 20))
    // ruleid: freefall-app-os-input
    _ = AXUIElementPerformAction(element, kAXPressAction as CFString)
    // ruleid: freefall-app-os-input
    _ = AXUIElementSetAttributeValue(element, kAXValueAttribute as CFString, "text" as CFString)
    // ok: freefall-app-os-input
    _ = AXUIElementSetAttributeValue(app, manualAccessibility, kCFBooleanTrue)
    // ok: freefall-app-os-input
    let made = CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true)
    // ok: freefall-app-os-input
    var value: CFTypeRef?
    // ok: freefall-app-os-input
    _ = AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &value)
}

// ---------------------------------------------------------------- 7b. a new network client
func network(url: URL) async throws {
    // ruleid: freefall-app-network
    let session = URLSession(configuration: .ephemeral)
    // ruleid: freefall-app-network
    let (data, _) = try await URLSession.shared.data(from: url)
    // ruleid: freefall-app-network
    var request = URLRequest(url: url)
    // ruleid: freefall-app-network
    let connection = NWConnection(host: "example.com", port: 443, using: .tls)
    // ruleid: freefall-app-network
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    // ok: freefall-app-network
    let local = try Data(contentsOf: URL(fileURLWithPath: "/tmp/state.json"))
    // ok: freefall-app-network
    let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
}

// ---------------------------------------------------------------- 7c. a new process
func process(line: String, url: URL) throws {
    // ruleid: freefall-app-process
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/bin/sh")
    p.arguments = ["-c", line]
    try p.run()
    // ruleid: freefall-app-process
    let script = NSAppleScript(source: line)
    // ruleid: freefall-app-process
    NSWorkspace.shared.open(url)
    // ruleid: freefall-app-process
    NSWorkspace.shared.openApplication(at: url, configuration: .init()) { _, _ in }
    // ok: freefall-app-process
    let me = ProcessInfo.processInfo.processIdentifier
    // ok: freefall-app-process
    let running = NSWorkspace.shared.runningApplications
}
