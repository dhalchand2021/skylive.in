import AppKit
import FreefallClient
import FreefallCore
import ScreenCaptureKit
import os
import SwiftUI

/// Private mode's "Pick an app by one of its windows…": the system picker
/// (the one video calls use), asked only which window the user means. The
/// filter it returns is read for the window's owning app and then dropped;
/// capture still builds its own filter from the stored app, as it does for
/// the app list.
@MainActor
final class WindowPicker: NSObject, ObservableObject, SCContentSharingPickerObserver {
    /// Why the last pick could not be used, for the alert.
    @Published var note: String?
    private var onPick: ((String) -> Void)?

    /// The popover's picker. The popover closes when the system picker opens,
    /// so this one outlives it: the pick still lands, and a pick that cannot
    /// be used is told when the popover opens again (`note`).
    static let popover = WindowPicker()

    /// `log show --predicate 'subsystem == "ai.freefall.app" && category == "picker"'`.
    /// Process ids and outcomes only, never an app's name.
    nonisolated static let log = Logger(subsystem: "ai.freefall.app", category: "picker")

    /// From the menu-bar popover. A menu-bar app is not the active app while
    /// its popover is open, and the menu item's action runs while the menu is
    /// still tracking: the system picker asked for there did not take a pick.
    /// So the popover is closed first (`close`), Freefall is made the active
    /// app as it is behind a Settings window, and the picker is shown once
    /// the menu and the popover are gone.
    func presentFromPopover(close: () -> Void, onPick: @escaping (String) -> Void) {
        note = nil
        Self.log.notice("popover: Pick an app by one of its windows chosen; closing the popover first")
        close()
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.popoverSettle) {
            NSApp.activate(ignoringOtherApps: true)
            self.present(onPick: onPick)
        }
    }

    /// The popover's closing animation, with room to spare.
    static let popoverSettle: TimeInterval = 0.35

    /// The picker exists from macOS 14, but its filter only says which window
    /// was picked from macOS 15.2 (`includedWindows`). Older systems keep the list.
    static var isAvailable: Bool {
        if #available(macOS 15.2, *) { return true }
        return false
    }

    /// Shows the picker. `onPick` gets the value to store for the picked
    /// window's app. Cancelling calls nothing.
    func present(onPick: @escaping (String) -> Void) {
        self.onPick = onPick
        let picker = SCContentSharingPicker.shared
        var config = SCContentSharingPickerConfiguration()
        config.allowedPickerModes = [.singleWindow, .singleApplication]
        config.excludedBundleIDs = [Bundle.main.bundleIdentifier].compactMap { $0 }
        config.allowsChangingSelectedContent = false
        picker.defaultConfiguration = config
        picker.remove(self)
        picker.add(self)
        picker.isActive = true
        Self.log.notice("present: app active \(NSApp.isActive), key window \(NSApp.keyWindow != nil)")
        picker.present()
    }

    private func finish(_ picked: PrivateAppPick.Picked?, failure: String? = nil) {
        let picker = SCContentSharingPicker.shared
        picker.remove(self)
        picker.isActive = false
        let done = onPick
        onPick = nil
        if let failure {
            Self.log.notice("finish: failed: \(failure, privacy: .public)")
            note = failure
            return
        }
        guard var picked else {  // cancelled
            Self.log.notice("finish: cancelled")
            return
        }
        // The names the app list shows come from the running app.
        if let running = NSRunningApplication(processIdentifier: picked.pid) {
            picked.name = running.localizedName ?? picked.name
            picked.bundleID = running.bundleIdentifier ?? picked.bundleID
        }
        let own = ProcessInfo.processInfo.processIdentifier
        if let value = PrivateAppPick.stored(picked, ownPID: own, resolve: { Apps.find($0)?.processIdentifier }) {
            Self.log.notice("finish: pid \(picked.pid) stored, handler \(done != nil)")
            done?(value)
        } else {
            Self.log.notice("finish: pid \(picked.pid) cannot be shared (own pid \(own))")
            note = "Pick a window from another app, or choose the app from the list."
        }
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter, for stream: SCStream?) {
        var picked: PrivateAppPick.Picked?
        if #available(macOS 15.2, *),
           let app = filter.includedWindows.first?.owningApplication ?? filter.includedApplications.first {
            picked = .init(pid: app.processID, name: app.applicationName, bundleID: app.bundleIdentifier)
        }
        let failure = picked == nil ? "Freefall could not tell which window that was. Choose the app from the list." : nil
        Self.log.notice("didUpdate: pid \(picked?.pid ?? -1)")
        Task { @MainActor in self.finish(picked, failure: failure) }
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        Self.log.notice("didCancel")
        Task { @MainActor in self.finish(nil) }
    }

    nonisolated func contentSharingPickerStartDidFailWithError(_ error: Error) {
        let why = error.localizedDescription
        Self.log.notice("startDidFail: \(why, privacy: .public)")
        Task { @MainActor in self.finish(nil, failure: "The window picker could not open: \(why)") }
    }
}

/// "Pick an app by one of its windows…" next to Private mode's app list.
/// Picking a window shares the app it belongs to; cancelling changes nothing.
/// Callers set the button style and the VoiceOver label (`label`, `hint`).
struct PickWindowButton: View {
    @ObservedObject var state: AppState
    @StateObject private var picker = WindowPicker()

    static let title = "Pick an app by one of its windows…"
    static let label = "Pick an app by one of its windows, to share in Private mode"
    static let hint = "Opens the system window picker. Click any window: Freefall shares the app it belongs to, with its other windows on that screen."

    var body: some View {
        Button(Self.title) {
            picker.present { state.sharePickedApp($0) }
        }
        .alert("Freefall can't share that window", isPresented: Binding(get: { picker.note != nil }, set: { if !$0 { picker.note = nil } })) {
            Button("OK") { picker.note = nil }
        } message: {
            Text(picker.note ?? "")
        }
    }
}
