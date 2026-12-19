import Foundation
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

    @Test func coreMLCannotBeInstalledOrRemovedByTheApp() {
        let m = SpeechModels()
        m.tool = { _ in
            Issue.record("Core ML files are managed outside the app")
            throw CocoaError(.fileReadNoSuchFile)
        }
        m.install("parakeet:coreml") { Issue.record("Unexpected selection") }
        m.remove("parakeet:coreml")
        #expect(m.working == nil)
    }

    @Test func coreMLIsSelectableWithoutTheDownloadableModelsRuntime() async throws {
        let m = try models("""
        echo needs-runtime
        echo "parakeet:v3 missing"
        echo "parakeet:coreml ready"
        """)
        m.refresh()
        await wait(m) { m.state("parakeet:coreml") == .ready }
        #expect(m.needsRuntime)
        #expect(m.flow.choices(selected: "") == [.coreML])
        #expect(m.flow.installed.isEmpty)
    }

    @Test func aStatusRefreshDropsCoreMLWhenTheBrainOmitsIt() async throws {
        var ready = SpeechInstall()
        ready.status(line: "parakeet:coreml ready")
        let m = SpeechModels(preview: ready)
        m.tool = try models(#"echo "parakeet:v3 ready""#).tool
        m.refresh()
        await wait(m) { m.state("parakeet:v3") == .ready }
        #expect(m.state("parakeet:v3") == .ready)
        #expect(!m.flow.choices(selected: "").contains(.coreML))
        #expect(m.flow.choices(selected: "parakeet:coreml").contains(.coreML))
    }

    @Test func checkingCoreMLKeepsModelActionsBusyUntilStatusFinishes() async throws {
        let m = try models("""
        case "$2" in
          status) echo "parakeet:v3 ready"; sleep 0.1; echo "parakeet:coreml ready";;
          remove) echo missing;;
        esac
        """)
        m.refresh()
        #expect(m.busy)
        var removed = false
        m.remove("parakeet:v3") { removed = true }
        await wait(m) { !m.busy }
        #expect(!removed)
        #expect(m.state("parakeet:v3") == .ready)
        m.remove("parakeet:v3") { removed = true }
        await wait(m) { !m.busy }
        #expect(removed)
        #expect(m.state("parakeet:v3") == .missing)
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
