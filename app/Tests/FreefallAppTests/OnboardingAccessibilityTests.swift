import AppKit
import FreefallClient
import FreefallCore
import SwiftUI
import Testing
@testable import FreefallApp

// MARK: - Contrast (WCAG 2.1 AA)

@Test func onboardingTextMeetsAAContrastInLightAndDark() {
    #expect(abs(OB.contrast(0x000000, 0xFFFFFF) - 21) < 0.01)
    for p in OB.textPairs {
        let light = OB.contrast(p.text.light, p.on.light)
        let dark = OB.contrast(p.text.dark, p.on.dark)
        #expect(light >= 4.5, "\(p.name), light: \(light)")
        #expect(dark >= 4.5, "\(p.name), dark: \(dark)")
    }
}

@Test func heroTextAndControlsStandOut() {
    // The welcome's words sit on the sky; every stop of it passes AA.
    for stop in OB.skyLight { #expect(OB.contrast(OB.heroInkHex.light, stop) >= 4.5) }
    for stop in OB.skyDark { #expect(OB.contrast(OB.heroInkHex.dark, stop) >= 4.5) }
    // Buttons and selected borders against the page: 3:1 for non-text (WCAG 1.4.11).
    #expect(OB.contrast(OB.actionHex.light, OB.surfaceHex.light) >= 3)
    #expect(OB.contrast(OB.actionHex.dark, OB.surfaceHex.dark) >= 3)
    #expect(OB.contrast(OB.okHex.light, OB.cardHex.light) >= 3)
    #expect(OB.contrast(OB.okHex.dark, OB.cardHex.dark) >= 3)
}

// MARK: - VoiceOver labels on every screen
//
// SwiftUI builds its AppKit accessibility tree only for a connected
// accessibility client, so a test process sees an empty tree. Instead every
// onboarding control sets its label and hint through `obControl` (and every
// heading or status through `obLabel`), which records what it set while the
// real view body runs. Each screen is rendered once and the record checked.

@MainActor
func onboardingState() -> AppState {
    KeychainStore.service = "ai.freefall.onboarding-tests"  // never the real keys
    let suite = "ai.freefall.app.onboarding-tests"
    let store = UserDefaults(suiteName: suite)!  // never the real settings
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt  // no `codex` process in tests
    s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]  // no CLI runs in tests
    s.speechModel = ""
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.voiceOn = true
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    return s
}

/// Renders one screen and returns what it gave VoiceOver. Yields the main
/// actor first, so tests in other suites waiting on the main queue keep running.
@MainActor
func spoken(_ step: OnboardingStep, _ state: AppState) async -> [OBAccessibilityLog.Entry] {
    try? await Task.sleep(nanoseconds: 2_000_000)
    _ = NSApplication.shared
    OBAccessibilityLog.entries = []
    OBAccessibilityLog.recording = true
    defer { OBAccessibilityLog.recording = false }
    var install = SpeechInstall()  // no brain is asked in tests
    for m in LocalSpeechModel.all { install.status(line: "\(m.id) missing") }
    let r = ImageRenderer(content: OnboardingView(state: state, flow: .walked(to: step), previewGrants: [true, false, false],
                                                  speechPreview: install)
        .environment(\.onboardingStatic, true))
    r.scale = 0.25  // only the view bodies matter here, not the pixels
    let image = r.cgImage
    #expect(image != nil, "\(step.name): did not render")
    return OBAccessibilityLog.entries
}

/// What each screen must give VoiceOver, controls and text.
let expectedLabels: [OnboardingStep: [String]] = [
    .agent: ["Step 1 of 3: Agent", "Pick your agent", "See it work first: try scroll down", "Signed in on this Mac", "Use ChatGPT", "Check again",
             "Configure manually", "Just looking? Use the Demo model", "Skip", "Continue"],
    .share: ["Step 1 of 3: Agent, what is sent", "What is sent, and to whom", "Freefall sends your screen",
             "Share: Whole screen", "Share: Private mode: one app", "Back", "I understand"],
    .permissions: ["Step 2 of 3: Permissions", "Let Freefall see, hear and act", "Accessibility: ", "Screen Recording: ",
                   "Microphone: ", "Back", "Continue"],
    .voice: ["Step 3 of 3: Voice", "Talk to it", "to talk, in any app", "Speech to text", "Download Parakeet v3",
             "Cloud speech to text", "Also speak replies", "Reply voice: On this Mac", "Reply voice: OpenAI",
             "Play a test reply", "Skip", "Continue"],
    .practice: ["Practice, optional", "Try it safely", "Show me", "Practice: ", "on your screen", "Mode: Background",
                "Mode: Guide", "Press Escape twice to stop everything", "asks first", "to open Freefall from any app",
                "Open Freefall at login", "Remember my recent tasks", "Back", "Done"],
]

@MainActor
@Test func everyOnboardingScreenGivesVoiceOverLabelsAndHints() async {
    let state = onboardingState()
    for step in OnboardingStep.allCases {
        let entries = await spoken(step, state)
        let labels = entries.map(\.label)
        #expect(entries.contains { $0.control }, "\(step.name): no controls")
        for want in expectedLabels[step] ?? [] {
            #expect(labels.contains { $0.contains(want) }, "\(step.name): nothing labelled \"\(want)\"")
        }
        for e in entries {
            #expect(!e.label.isEmpty, "\(step.name): an element with no label")
            if e.control { #expect(!(e.hint ?? "").isEmpty, "\(step.name): \"\(e.label)\" has no hint") }
        }
    }
}

@MainActor
@Test func skipIsNeverOfferedOnTheDisclosureOrPermissions() async {
    let state = onboardingState()
    for step in OnboardingStep.allCases {
        let offersSkip = await spoken(step, state).contains { $0.control && $0.label == "Skip" }
        #expect(offersSkip == OnboardingFlow.walked(to: step).canSkip, "\(step.name)")
        if step == .share || step == .permissions { #expect(!offersSkip, "\(step.name) offers Skip") }
    }
}

@MainActor
@Test func theDisclosureShownIsTheDisclosureTextWordForWord() async {
    let state = onboardingState()
    let entries = await spoken(.share, state)
    #expect(entries.contains { $0.label == state.disclosureText })
}

@MainActor
@Test func theAgentPageOffersSignedInAccountsBeforeManualSetup() async {
    let state = onboardingState()
    var labels = await spoken(.agent, state).map(\.label)
    #expect(labels.contains("Use ChatGPT") && labels.contains("Configure manually"))
    // Folded while an account is signed in and no key is saved: no key field yet.
    #expect(!labels.contains("OpenAI API key"))
    // Nothing signed in: the manual setup is open, with the checked key field.
    state.agentAccounts = [.codex: .signedOut, .claude: .missing, .antigravity: .timedOut]
    labels = await spoken(.agent, state).map(\.label)
    #expect(!labels.contains("Use ChatGPT"))
    #expect(labels.contains("No signed-in agent found on this Mac. Set one up below."))
    #expect(labels.contains("OpenAI API key") && labels.contains("Check and save key"))
    // A Claude sign-in leads to an Anthropic key, never to the Claude plan.
    state.agentAccounts = [.codex: .missing, .claude: .signedIn, .antigravity: .missing]
    labels = await spoken(.agent, state).map(\.label)
    #expect(labels.contains("Add Anthropic key"))
    #expect(!labels.contains { $0.hasPrefix("Use Claude") })
}

// MARK: - Window surfacing (access prompt must reach the user)

/// Freefall is an LSUIElement (menu-bar accessory) app. `AppDelegate.show`
/// must activate the app BEFORE ordering its window front, or the window
/// (onboarding/disclosure, and the macOS permission prompts it triggers)
/// can stay behind the previously frontmost app and the user never sees
/// the prompt to accept. Window ordering itself needs a live WindowServer,
/// so this pins the source order in `show(_:)` against regression.
@Test func showActivatesBeforeOrderingFront() throws {
    // Tests run from the package root (app/); main.swift is under Sources.
    let root = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()  // FreefallAppTests
        .deletingLastPathComponent()  // Tests
        .deletingLastPathComponent()  // app
    let src = try String(contentsOf: root.appendingPathComponent("Sources/FreefallApp/main.swift"), encoding: .utf8)
    guard let showStart = src.range(of: "func show(_ name: String)") else {
        Issue.record("show(_:) not found in main.swift")
        return
    }
    let body = String(src[showStart.lowerBound...])
    let activate = try #require(body.firstRange(of: "NSApp.activate(ignoringOtherApps: true)"))
    let orderFront = try #require(body.firstRange(of: "makeKeyAndOrderFront(nil)"))
    #expect(activate.lowerBound < orderFront.lowerBound)
}

// MARK: - Model field must not bind live to state.model

/// The onboarding/Settings Model fields bind to a local draft committed on
/// submit. A live two-way binding to `state.model` truncated a seeded model
/// id ("qwen4-...") to its first character on appear. Pin: no
/// `TextField(..., text: $state.model)` may remain in the app sources.
@Test func modelFieldsBindToDraftsNotLiveState() throws {
    let root = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let fm = FileManager.default
    let sources = root.appendingPathComponent("Sources/FreefallApp")
    let files = try fm.contentsOfDirectory(at: sources, includingPropertiesForKeys: nil)
        .filter { $0.pathExtension == "swift" }
    var offenders: [String] = []
    for f in files {
        let text = try String(contentsOf: f, encoding: .utf8)
        if text.contains("text: $state.model") { offenders.append(f.lastPathComponent) }
    }
    #expect(offenders.isEmpty, "live model bindings remain in: \(offenders)")
}

// MARK: - Permission polling must not pause during interaction

/// `PermissionsModel.poll()` previously used `scheduledTimer` (default
/// run-loop mode), which pauses during event tracking — exactly while the
/// user returns from System Settings after authorizing. The row then stayed
/// stale ("Not yet") instead of turning green and advancing focus to the
/// next permission. Pin: the poll timer is added in `.common` modes.
@Test func permissionsPollUsesCommonRunLoopModes() throws {
    let root = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let src = try String(contentsOf: root.appendingPathComponent("Sources/FreefallApp/AppState.swift"), encoding: .utf8)
    #expect(src.contains("RunLoop.main.add(t, forMode: .common)"))
    #expect(!src.contains("scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }"))
    // Returning to the app re-checks grants immediately (onboarding view).
    let onboarding = try String(contentsOf: root.appendingPathComponent("Sources/FreefallApp/OnboardingView.swift"), encoding: .utf8)
    #expect(onboarding.contains("didBecomeActiveNotification"))
}

// MARK: - Onboarding window must surface over the frontmost app

/// Freefall launches as an LSUIElement accessory app. `activate` alone does
/// not reliably bring an accessory app's window forward while another app
/// is frontmost, so first-run onboarding could stay hidden. `show()` must
/// switch to `.regular` for onboarding/disclosure (and back to `.accessory`
/// when the last such window closes). Pin the source pattern; live window
/// ordering needs a WindowServer and is covered by the manual check.
@Test func showMakesOnboardingAFrontmostWindow() throws {
    let root = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let src = try String(contentsOf: root.appendingPathComponent("Sources/FreefallApp/main.swift"), encoding: .utf8)
    #expect(src.contains("func updateActivationPolicyForWindows()"))
    #expect(src.contains("NSApp.setActivationPolicy(needsRegular ? .regular : .accessory)"))
    #expect(src.contains("if name == \"onboarding\" || name == \"disclosure\""))
    // Policy is refreshed after ordering front and on window close.
    #expect(src.contains("updateActivationPolicyForWindows()"))
}

// MARK: - Onboarding window must land on the main screen

/// With multiple displays, `NSWindow.center()` centers on the key screen,
/// which left first-run onboarding parked on an upper display (y=-860)
/// while the user looked at the main one: frontmost, but invisible.
/// `show()` must center on the main screen's visible frame instead.
@Test func showCentersOnMainScreenVisibleFrame() throws {
    let root = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let src = try String(contentsOf: root.appendingPathComponent("Sources/FreefallApp/main.swift"), encoding: .utf8)
    #expect(src.contains("NSScreen.screens.first(where: { $0.frame.contains(NSPoint.zero) })"))
    #expect(src.contains("visibleFrame"))
    #expect(src.contains("setFrameOrigin(origin)"))
    #expect(!src.contains("\n        w.center()\n"))
    // Re-showing an existing window must re-center it too: a window created
    // (or restored) on the wrong display otherwise stays stranded there.
    #expect(src.contains("func centerOnPrimaryScreen(_ w: NSWindow)"))
    #expect(src.contains("centerOnPrimaryScreen(w)"))
    // Size must come from the content's fitting size, not w.frame.size at
    // creation (a fresh hosting window is 1x32 until first layout).
    #expect(src.contains("host.view.fittingSize"))
    #expect(src.contains("layoutSubtreeIfNeeded()"))
}
