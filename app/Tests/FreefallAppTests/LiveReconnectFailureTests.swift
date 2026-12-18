import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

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

/// #119, still on v0.3.0: Live with only a planner key (DeepSeek) asks for
/// Gemini Live, the brain answers `on: false` with the missing key, and the
/// app used to clear that line inside `endLive`. The switch then looks dead.
@MainActor
@Test func aFailedLiveStartKeepsTheReasonOnScreen() throws {
    let state = onboardingState()
    let session = ClientSession(config: SessionConfig())
    state.session = session
    state.wire(session)
    state.live = true
    let failed = try JSONDecoder().decode(
        LiveState.self,
        from: Data(#"{"on":false,"provider":"gemini-live:gemini-live-1","error":"ProviderError: no Gemini API key (set GEMINI_API_KEY)"}"#.utf8))
    session.events.liveState(failed)
    #expect(!state.live)
    #expect(state.liveDetail == nil)
    #expect(state.liveStartError == "Live needs a Gemini key")
    #expect(state.answerIsProblem)
    #expect(state.answer?.contains("GEMINI_API_KEY") == true)
    #expect(state.overlay.model.state == .error)
}

/// A stop with no reason, and a disconnect's "live session closed", stay quiet.
@MainActor
@Test func aCleanLiveStopDoesNotLookLikeAFailure() throws {
    let state = onboardingState()
    let session = ClientSession(config: SessionConfig())
    state.session = session
    state.wire(session)
    state.live = true
    let off = try JSONDecoder().decode(LiveState.self, from: Data(#"{"on":false}"#.utf8))
    session.events.liveState(off)
    #expect(!state.live && state.liveStartError == nil)
    #expect(state.overlay.model.state != .error)

    state.live = true
    let dropped = try JSONDecoder().decode(LiveState.self, from: Data(#"{"on":false,"error":"live session closed"}"#.utf8))
    session.events.liveState(dropped)
    #expect(!state.live && state.liveStartError == nil)
    #expect(state.overlay.model.state != .error)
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
