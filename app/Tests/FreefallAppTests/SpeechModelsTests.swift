import AppKit
import SwiftUI
import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// The installer onboarding and Settings share, driven by a fake
/// `speech-model` tool that prints fixed lines. No brain, no model, no download.
@MainActor
@Suite(.serialized) struct SpeechModelsTests {
    let dir: URL

    init() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("ffspeech-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    /// A tool that answers `speech-model status|install <id>` with `script`.
    func models(_ script: String) throws -> SpeechModels {
        let tool = dir.appendingPathComponent("tool").path
        try ("#!/bin/sh\n" + script + "\n").write(toFile: tool, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool)
        let m = SpeechModels()
        m.tool = { (tool, $0) }
        return m
    }

    func wait(_ m: SpeechModels, until done: @escaping () -> Bool) async {
        for _ in 0..<500 where !done() { try? await Task.sleep(nanoseconds: 20_000_000) }
    }

    @Test func revisitingVoiceKeepsOneCancellableDownload() async throws {
        var flow = SpeechInstall()
        flow.status(line: "whisper:small ready")
        flow.status(line: "whisper:turbo missing")
        let installer = SpeechModels(preview: flow)
        let tool = try models(#"echo "progress 0.25"; exec sleep 30"#).tool
        var calls: [[String]] = []
        installer.tool = { args in
            calls.append(args)
            return try tool(args)
        }
        let suite = "ai.freefall.voice-progress.\(UUID().uuidString)"
        let store = try #require(UserDefaults(suiteName: suite))
        defer { store.removePersistentDomain(forName: suite) }
        store.set("Demo", forKey: "provider")
        let state = AppState(store: store)
        let id = LocalSpeechModel.defaultID
        var picked = false
        installer.install(id) { picked = true }
        await wait(installer) { installer.state(id) == .downloading(0.25) }
        defer { installer.cancel() }

        // Recreate the section as the sidebar does. Only Cancel is enabled.
        func visit() -> [String] {
            let host = NSHostingView(rootView: Form {
                SpeechRecognitionSection(state: state, models: installer)
            }.environment(\.accessibilityEnabled, true))
            host.frame = CGRect(x: 0, y: 0, width: 560, height: 640)
            host.layoutSubtreeIfNeeded()
            #expect(host.window == nil)
            func enabled(_ node: AnyObject) -> [String] {
                if node.accessibilityRole?() == .button, node.isAccessibilityEnabled?() == true {
                    return [node.accessibilityLabel?() ?? ""]
                }
                return (node.accessibilityChildren?() ?? []).flatMap { enabled($0 as AnyObject) }
            }
            return enabled(host)
        }

        #expect(visit() == ["Cancel"])
        #expect(visit() == ["Cancel"])
        #expect(calls == [["speech-model", "install", id]])
        #expect(installer.state(id) == .downloading(0.25))
        installer.cancel()
        #expect(installer.working == nil && installer.state(id) == .missing)
        #expect(!picked)
    }

    @Test func settingsKeepsTheDownloadWhenLeavingAndReturningToVoice() async throws {
        struct NoInputs: AudioInputListing {
            func inputDevices() -> [AudioInputDevice] { [] }
        }
        final class NoLogin: LoginItemService {
            var state: LoginItemState { .off }
            func register() throws { Issue.record("Unexpected login item change") }
            func unregister() throws { Issue.record("Unexpected login item change") }
        }

        _ = NSApplication.shared
        let id = LocalSpeechModel.defaultID
        var calls: [[String]] = []
        let installer = try models(#"if [ "$2" = "install" ]; then echo "progress 0.25"; exec sleep 30; fi"#)
        let tool = installer.tool
        installer.tool = { args in
            calls.append(args)
            return try tool(args)
        }

        let suite = "ai.freefall.settings-voice.\(UUID().uuidString)"
        let store = try #require(UserDefaults(suiteName: suite))
        defer { store.removePersistentDomain(forName: suite) }
        store.set("Demo", forKey: "provider")
        let state = AppState(store: store, loginItem: LaunchAtLogin(service: NoLogin()), microphones: NoInputs())

        installer.install(id) { Issue.record("Unexpected completed download") }
        defer { installer.cancel() }
        await wait(installer) { installer.state(id) == .downloading(0.25) }
        try #require(installer.state(id) == .downloading(0.25))

        let settings = SettingsView(state: state, pane: .voice, speechModels: installer)
        let host = NSHostingView(rootView: settings.buttonStyle(TrackButtons()))
        host.frame = NSRect(x: 0, y: 0, width: 700, height: 520)
        func all(_ root: NSView) -> [NSView] { [root] + root.subviews.flatMap(all) }

        // Use the enabled button on the same row as the 25% indicator.
        func cancelOnDownloadRow() -> (() -> Void)? {
            host.layoutSubtreeIfNeeded()
            let views = all(host).filter { !$0.isHiddenOrHasHiddenAncestor }
            let indicators = views.compactMap { $0 as? NSProgressIndicator }
            guard let progress = indicators.first(where: { $0.doubleValue == 0.25 }) else { return nil }
            let row = progress.convert(progress.bounds, to: host).midY
            let matches = views.compactMap { $0 as? TrackButtons.Action }.filter {
                let bounds = $0.convert($0.bounds, to: host)
                return bounds.minY < row && row < bounds.maxY
            }
            return matches.count == 1 ? matches[0].trigger : nil
        }

        await wait(installer) { cancelOnDownloadRow() != nil }
        try #require(cancelOnDownloadRow() != nil)
        let panes = SettingsView.Pane.allCases
        let sidebar = try #require(all(host).compactMap { $0 as? NSTableView }.first { $0.numberOfRows == panes.count })
        let general = try #require(panes.firstIndex(of: .general))
        let voice = try #require(panes.firstIndex(of: .voice))

        sidebar.selectRowIndexes(IndexSet(integer: general), byExtendingSelection: false)
        await wait(installer) { cancelOnDownloadRow() == nil }
        try #require(sidebar.selectedRow == general)
        try #require(!all(host).contains { ($0 as? NSProgressIndicator)?.doubleValue == 0.25 })

        sidebar.selectRowIndexes(IndexSet(integer: voice), byExtendingSelection: false)
        await wait(installer) { cancelOnDownloadRow() != nil }
        let cancel = try #require(cancelOnDownloadRow())
        #expect(calls == [["speech-model", "install", id]])
        #expect(sidebar.selectedRow == voice)
        #expect(installer.state(id) == .downloading(0.25))
        #expect(host.window == nil)
        cancel()
        await wait(installer) { cancelOnDownloadRow() == nil }
        #expect(installer.working == nil && installer.state(id) == .missing)
        #expect(cancelOnDownloadRow() == nil)
    }

    // Keep SwiftUI's button and expose its action only while enabled, without posting input.
    private struct TrackButtons: PrimitiveButtonStyle {
        final class Action: NSView { var trigger: (() -> Void)? }
        struct Marker: NSViewRepresentable {
            let trigger: () -> Void
            func makeNSView(context: Context) -> Action { Action() }
            func updateNSView(_ view: Action, context: Context) {
                view.trigger = context.environment.isEnabled ? trigger : nil
            }
            static func dismantleNSView(_ view: Action, coordinator: ()) { view.trigger = nil }
        }
        func makeBody(configuration: Configuration) -> some View {
            Button(configuration).buttonStyle(.automatic)
                .background(Marker(trigger: { configuration.trigger() }))
        }
    }

    @Test func installReportsProgressAndHandsBackTheReadyModel() async throws {
        let m = try models("""
        case "$2" in
          status) echo "parakeet:v3 missing"; echo "whisper:small ready";;
          install) echo "progress 0.5"; sleep 0.2; echo "progress 1"; echo ready;;
        esac
        """)
        m.refresh()
        await wait(m) { m.state("whisper:small") == .ready }
        #expect(m.state("parakeet:v3") == .missing)
        var picked: String?
        // The status run may still be finishing: one tool at a time, so retry until it is accepted.
        for _ in 0..<250 where m.working == nil && picked == nil {
            m.install("parakeet:v3") { picked = "parakeet:v3" }
            if m.working == nil { try? await Task.sleep(nanoseconds: 20_000_000) }
        }
        #expect(m.working == "parakeet:v3" || picked == "parakeet:v3")
        await wait(m) { picked != nil }
        #expect(picked == "parakeet:v3")
        #expect(m.state("parakeet:v3") == .ready)
        #expect(m.working == nil)
    }

    @Test func aRejectedHashIsShownAndNothingIsSelected() async throws {
        let m = try models(#"echo "progress 0.9"; echo "error The downloaded file vocab.txt is not the expected one. Try again."; exit 1"#)
        var picked = false
        m.install("whisper:small") { picked = true }
        await wait(m) { m.working == nil }
        #expect(!picked)
        #expect(m.state("whisper:small") == .failed("The downloaded file vocab.txt is not the expected one. Try again."))
    }

    @Test func cancelStopsTheToolAndTheModelIsMissing() async throws {
        let m = try models(#"echo "progress 0.1"; exec sleep 30"#)
        var picked = false
        m.install("whisper:turbo") { picked = true }
        await wait(m) { m.state("whisper:turbo") == .downloading(0.1) }
        m.cancel()
        #expect(m.working == nil)
        #expect(m.state("whisper:turbo") == .missing)
        try? await Task.sleep(nanoseconds: 200_000_000)
        #expect(!picked)
        #expect(m.state("whisper:turbo") == .missing)
    }
}
