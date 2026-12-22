import AppKit
import AVFoundation
@testable import FreefallClient
import FreefallCore
import SwiftUI
import Testing
@testable import FreefallApp

@MainActor
@Test func privacyPaneRefreshesPermissionsWhenFreefallBecomesActive() async {
    var reads = 0
    var allowed = false
    var micStatus = AVAuthorizationStatus.notDetermined
    var permission: InputReadiness.Microphone = .notAsked
    var prompts = 0
    let mic = MicrophonePermission(readStatus: { micStatus }, request: { prompts += 1; return true })
    let section = PrivacyPermissionsSection(read: {
        reads += 1
        return InputReadiness.Permissions(screenRecording: allowed, accessibility: allowed, microphone: permission)
    }, mic: mic)
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 700, height: 520),
                          styleMask: [.borderless], backing: .buffered, defer: false)
    window.contentView = NSHostingView(rootView: Form { section })
    window.contentView?.layoutSubtreeIfNeeded()
    await Task.yield()

    #expect(reads > 0)
    #expect(mic.status == .notDetermined)
    for status in [AVAuthorizationStatus.authorized, .denied] {
        let before = reads
        allowed = status == .authorized
        permission = allowed ? .allowed : .denied
        micStatus = status
        NotificationCenter.default.post(name: NSApplication.didBecomeActiveNotification, object: NSApp)
        await Task.yield()
        #expect(reads > before)
        #expect(mic.status == status)
    }
    #expect(prompts == 0)
}
