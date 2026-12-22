import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// Follow-up to the #435 port: a mode change reconnects Live, and if the
/// brain then fails to start, Live must turn off and close the mic instead of
/// staying on and showing Listening with audio going nowhere.
@MainActor
@Test func liveTurnsOffWhenTheBrainFailsToStartOnReconnect() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    var starts = 0
    state.ensureBrain = { _, done in
        starts += 1
        done(.failed("The brain could not start."))
    }
    state.mode = .background
    state.session = ClientSession(config: SessionConfig())  // an open session, as when Live is on
    state.live = true
    state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: true)))  // Live's company accepted
    state.overlay.model.set(state: .listening)

    state.mode = .guide  // closes the session and reconnects because Live is on

    #expect(starts == 1)
    #expect(state.status == .unreachable("The brain could not start."))
    #expect(!state.live && state.liveDetail == nil)
    #expect(state.overlay.model.state != .listening)
}

/// Without Live the same failure leaves Live off and only reports the brain.
@MainActor
@Test func aFailedBrainStartWithoutLiveChangesNoLiveState() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    state.ensureBrain = { _, done in done(.failed("The brain could not start.")) }
    state.connect()
    #expect(state.status == .unreachable("The brain could not start.") && !state.live)
}

/// A mode change must replace the session it closed, not only when Live is
/// on: a Background/Drive toggle otherwise leaves "Not connected" until the
/// next request or a relaunch (public #1359).
@MainActor @Test func aModeChangeWithAnOpenSessionReconnectsWithoutLive() {
    let state = onboardingState()
    // Loopback, and the app does not start a brain: connect() opens the
    // session at once, and the test never aims a socket off this Mac.
    state.autoStartBrain = false
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false)))
    state.mode = .background
    state.session = ClientSession(config: SessionConfig())  // an open session, no Live

    state.mode = .drive

    #expect(state.session != nil)  // replaced, not left closed
    state.session?.close()
}

/// An Ask queued in Dry run must not auto-run after a switch to Drive: the
/// pending entry carries the mode it was submitted under, and a mismatched
/// session returns it to the Ask field to be resubmitted deliberately
/// (#1837 review).
@MainActor @Test func aQueuedAskFromAnotherModeReturnsToTheDraft() {
    let state = onboardingState()
    state.provider = "Local"
    state.model = "qwen2.5vl:7b"
    state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false)))
    state.driveConsent = true
    state.mode = .dryRun
    state.pendingText = [PendingText(text: "open Notes", mode: state.effectiveMode.rawValue)]

    state.mode = .drive  // the switch before the session opened
    let s = ClientSession(config: SessionConfig())
    state.session = s
    state.status = .connecting
    state.wire(s)
    s.events.connected(SessionCreated(session: "s1"))

    #expect(state.draft == "open Notes")  // editable again, not sent under Drive
    #expect(state.pendingText.isEmpty)

    // Resubmitted under Drive, the next session sends it.
    state.pendingText = [PendingText(text: state.draft, mode: state.effectiveMode.rawValue)]
    state.draft = ""
    let s2 = ClientSession(config: SessionConfig())
    state.session = s2
    state.wire(s2)
    s2.events.connected(SessionCreated(session: "s2"))
    #expect(state.pendingText.isEmpty && state.draft.isEmpty)
}

/// Two Asks queued while still connecting, then a mode switch: neither may
/// run under the new mode and neither may be lost — the earliest returns to
/// the draft, the second stays mode-locked in the queue (#1837 review).
@MainActor @Test func twoQueuedAsksFromAnotherModeLoseNeither() {
    let state = onboardingState()
    state.quietSessions = true  // typed asks skip the permission preflight
    state.recordReadiness = { _ in }
    state.provider = "Local"
    state.model = "qwen2.5vl:7b"
    state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false)))
    state.driveConsent = true
    state.mode = .dryRun
    state.status = .connecting  // connecting: asks queue instead of calling connect()

    state.ask("open Notes")    // A
    state.ask("scroll down")   // B — both stamped Dry run
    #expect(state.pendingText.map(\.text) == ["open Notes", "scroll down"])

    state.mode = .drive        // the switch before the session opened
    let s = ClientSession(config: SessionConfig())
    var sent = 0
    s.connection.sentTap = { if $0.type == EventType.inputTextAppend { sent += 1 } }
    state.session = s
    state.wire(s)
    s.events.connected(SessionCreated(session: "s1"))

    #expect(sent == 0)  // neither ran under Drive
    #expect(state.draft == "open Notes")            // A editable again
    #expect(state.pendingText.map(\.text) == ["scroll down"])  // B mode-locked
    #expect(state.pendingText.first?.mode == InputMode.dryRun.rawValue)
}

/// Dry run connecting: A is submitted, C is typed and left unsent, then the
/// mode switches to Drive and the handshake holds A. Sessions are wired and
/// never started, so no socket opens.
@MainActor
private func heldAskAfterSwitchToDrive() -> (AppState, ClientSession) {
    let state = onboardingState()
    state.quietSessions = true
    state.recordReadiness = { _ in }
    state.provider = "Local"
    state.model = "qwen2.5vl:7b"
    state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false)))
    state.driveConsent = true
    state.mode = .dryRun
    state.status = .connecting
    state.scheduleReconnect = { _, _ in }  // recovery is driven by the test

    state.ask("open Notes")  // A, stamped Dry run
    state.draft = "check the weather"  // C, typed and not submitted
    state.mode = .drive

    let s = ClientSession(config: SessionConfig())
    var sent = 0
    s.connection.sentTap = { if $0.type == EventType.inputTextAppend { sent += 1 } }
    state.session = s
    state.wire(s)
    s.events.connected(SessionCreated(session: "s1"))
    #expect(sent == 0)
    #expect(state.draft == "check the weather")
    #expect(state.pendingText.map(\.text) == ["open Notes"])
    #expect(state.pendingText.first?.mode == InputMode.dryRun.rawValue)
    return (state, s)
}

/// Without a drop, returning to Dry run sends the held Ask once.
@MainActor @Test func aHeldAskSendsWhenTheOriginalModeReturns() {
    let (state, _) = heldAskAfterSwitchToDrive()
    state.session = nil  // mode change must not call connect() in this test
    state.mode = .dryRun
    let s = ClientSession(config: SessionConfig())
    var sent: [String] = []
    s.connection.sentTap = {
        if $0.type == EventType.inputTextAppend, let text = $0.data["text"]?.string { sent.append(text) }
    }
    state.session = s
    state.wire(s)
    s.events.connected(SessionCreated(session: "s2"))
    #expect(sent == ["open Notes"])
    #expect(state.pendingText.isEmpty)
    #expect(state.draft == "check the weather")
}

/// A never-sent Ask held for another mode stays recoverable after the
/// current session drops and recovery opens a new one (#1837 review).
@MainActor @Test func aHeldAskSurvivesAnUnexpectedDisconnectAndRecovery() {
    let (state, s) = heldAskAfterSwitchToDrive()

    s.events.disconnected("The network connection was lost.")
    #expect(state.draft == "check the weather")
    #expect(state.pendingText.map(\.text) == ["open Notes"])
    #expect(state.pendingText.first?.mode == InputMode.dryRun.rawValue)
    #expect(state.reconnectAttempt == 1)

    // Recovery handshake, still in Drive: A stays held, C stays in the field.
    let recovered = ClientSession(config: SessionConfig())
    var recoveredSent = 0
    recovered.connection.sentTap = { if $0.type == EventType.inputTextAppend { recoveredSent += 1 } }
    state.session = recovered
    state.wire(recovered)
    recovered.events.connected(SessionCreated(session: "s2"))
    #expect(recoveredSent == 0)
    #expect(state.draft == "check the weather")
    #expect(state.pendingText.map(\.text) == ["open Notes"])

    // Back in Dry run, A goes out once.
    state.session = nil
    state.mode = .dryRun
    let dry = ClientSession(config: SessionConfig())
    var sent: [String] = []
    dry.connection.sentTap = {
        if $0.type == EventType.inputTextAppend, let text = $0.data["text"]?.string { sent.append(text) }
    }
    state.session = dry
    state.wire(dry)
    dry.events.connected(SessionCreated(session: "s3"))
    #expect(sent == ["open Notes"])
    #expect(state.pendingText.isEmpty)
    #expect(state.draft == "check the weather")
}
