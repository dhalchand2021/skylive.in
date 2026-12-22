import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// Isolated `AppState` harness for region-ask tests: dedicated per-test
/// `UserDefaults` suite, temp `MemoryStore` directory, stubbed permissions and
/// readiness recorder, and pre-seeded Local provider so nothing touches real
/// `$HOME`, `readiness.json`, Keychain, or other parallel test suites.
@MainActor
private final class RegionAskHarness {
    let suite: String
    let memoryDir: URL
    let state: AppState

    init() {
        suite = "ai.freefall.app.region-ask-tests.\(UUID().uuidString)"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        store.set("Local", forKey: "provider")
        store.set("qwen2.5vl:7b", forKey: "model")
        memoryDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("freefall-region-ask-mem-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: memoryDir, withIntermediateDirectories: true)
        let s = AppState(store: store, memory: MemoryStore(directory: memoryDir))
        s.keyIsSaved = { _ in false }
        s.chatgptSignIn = .chatgpt
        s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]
        s.speechModel = ""
        s.captureMode = .screen
        s.voiceOn = true
        s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
        s.recordReadiness = { _ in }
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
        self.state = s
    }

    deinit {
        UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: memoryDir)
    }
}

@MainActor
@Test func askRegionShortcutDefaultsOffAndNotifiesRegistrationOnChange() {
    let h = RegionAskHarness()
    let state = h.state
    #expect(state.companion.askRegion == nil)
    var registrations = 0
    state.shortcutsChanged = { registrations += 1 }
    let chosen = Shortcut("option+cmd+a")!
    state.companion.askRegion = chosen
    #expect(registrations == 1 && state.companion.askRegion == chosen)
    state.companion.askRegion = nil
    #expect(registrations == 2 && state.companion.askRegion == nil)
}

@MainActor
@Test func askRegionWaitsForDisclosureAndStopClearsQueuedRegion() {
    let h = RegionAskHarness()
    let state = h.state
    state.consent = Disclosure.Consent()  // disclosure not accepted yet
    var disclosureShown = 0
    var cancelledSelector = 0
    state.showDisclosure = { disclosureShown += 1 }
    state.cancelRegionSelection = { cancelledSelector += 1 }
    let crop = RegionCrop.Rendered(
        jpeg: Data([0xFF, 0xD8, 0xFF, 0xD9]),
        width: 100,
        height: 80,
        display: DisplayGeometry(id: 1, x: 10, y: 20, widthPt: 100, heightPt: 80, scale: 1)
    )
    state.askRegion("what is this?", crop: crop)
    #expect(disclosureShown == 1 && state.needsDisclosure && state.pendingText.count == 1)
    #expect(state.pendingText.first?.crop == crop)
    #expect(state.status == .off)
    state.stop()
    #expect(state.pendingText.isEmpty)
    #expect(cancelledSelector == 1)
}

@MainActor
@Test func regionThenTypedQueuedWhileConnectingReachBrainInOrder() throws {
    let h = RegionAskHarness()
    let state = h.state
    state.quietSessions = true
    #expect(state.disclosureAccepted)

    let session = ClientSession(config: SessionConfig())
    var sent: [Envelope] = []
    session.connection.sentTap = { sent.append($0) }
    state.session = session
    state.status = .connecting
    state.wire(session)

    let crop = RegionCrop.Rendered(
        jpeg: Data([0xFF, 0xD8, 0xFF, 0xD9]),
        width: 120,
        height: 90,
        display: DisplayGeometry(id: 1, x: 300, y: 180, widthPt: 120, heightPt: 90, scale: 2)
    )
    // Queue a region request first, then a typed request while still connecting.
    state.askRegion("why does this drop here?", crop: crop)
    state.ask("now summarize the page")
    #expect(state.pendingText.count == 2)
    #expect(state.pendingText[0].crop == crop)
    #expect(state.pendingText[1].crop == nil)

    // Session connects: both requests must flush to the brain in exact FIFO order.
    session.events.connected(SessionCreated(
        session: "s-order",
        provider: "ollama:qwen2.5vl:7b",
        decider: "local",
        stt: "off",
        voice_local: true
    ))

    #expect(state.status == .connected && state.pendingText.isEmpty)
    let inputs = sent.filter { $0.type == EventType.inputTextAppend }
    #expect(inputs.count == 2)

    let first = try inputs[0].payload(InputTextAppend.self)
    let second = try inputs[1].payload(InputTextAppend.self)
    #expect(first.text == "why does this drop here?")
    #expect(first.region != nil)
    #expect(first.region?.x == 300 && first.region?.y == 180)
    #expect(second.text == "now summarize the page")
    #expect(second.region == nil)
}

@MainActor
@Test func changingCaptureModeOrPrivateAppDropsQueuedRegionCrops() {
    let h = RegionAskHarness()
    let state = h.state
    state.consent = Disclosure.Consent()
    state.quietSessions = true
    var cancelledSelector = 0
    state.cancelRegionSelection = { cancelledSelector += 1 }
    let crop = RegionCrop.Rendered(
        jpeg: Data([0xFF, 0xD8, 0xFF, 0xD9]),
        width: 100,
        height: 80,
        display: DisplayGeometry(id: 1, x: 10, y: 20, widthPt: 100, heightPt: 80, scale: 1)
    )

    // Queue a crop and a typed request in screen mode, then switch to Private mode.
    state.captureMode = .screen
    state.askRegion("from screen mode", crop: crop)
    state.ask("plain typed")
    #expect(state.pendingText.count == 2)
    state.captureMode = .app
    #expect(state.pendingText.count == 1 && state.pendingText[0].crop == nil)
    #expect(cancelledSelector == 1)

    // Queue a crop for AppA, then switch privateApp to AppB: AppA's crop is dropped.
    state.privateApp = "AppA"
    #expect(cancelledSelector == 2)
    state.askRegion("from AppA", crop: crop)
    #expect(state.pendingText.contains { $0.crop != nil })
    state.privateApp = "AppB"
    #expect(!state.pendingText.contains { $0.crop != nil })
    #expect(cancelledSelector == 3)
}
