import AppKit
import Testing
@testable import FreefallClient
@testable import FreefallCore
@testable import FreefallApp

/// Moving Freefall to the parallel screen and back. No socket opens and no
/// real screen is read: `ensureBrain` never completes.
@MainActor
struct ParallelScreenTests {
    func app() -> AppState {
        let state = onboardingState()
        state.autoStartBrain = true
        state.brainURL = "ws://127.0.0.1:8765/v1/session"
        state.ensureBrain = { _, _ in }
        state.mode = .guide
        return state
    }

    @Test func switchingUsesBackgroundAndGivesTheModeBack() {
        let state = app()
        let (mode, before) = (state.mode, state.effectiveMode)
        state.toggleParallelScreen()
        #expect(state.parallelScreen && state.effectiveMode == .background)
        #expect(state.mode == mode)  // what the user picked is kept
        state.status = .connected
        state.label = .working
        #expect(state.menuBarTitle.hasPrefix("Parallel screen"))
        #expect(state.sendingText.contains("the parallel screen"))
        state.label = .idle
        state.toggleParallelScreen()
        #expect(!state.parallelScreen)
        #expect(state.effectiveMode == before)
    }

    @Test func aRunningTaskKeepsItsScreen() {
        let state = app()
        state.session = ClientSession(config: SessionConfig())
        state.wire(state.session!)
        state.session!.events.connected(SessionCreated(session: "s1"))
        state.session!.events.task(TaskUpdated(taskID: "1", state: "active", title: "Test"))
        #expect(state.current != nil)
        state.toggleParallelScreen()
        #expect(!state.parallelScreen && state.session != nil)
    }

    @Test func aRequestStillBeingPlannedIsNotDropped() {
        let state = app()
        state.status = .connected
        state.label = .thinking
        state.toggleParallelScreen()
        #expect(!state.parallelScreen)
    }

    @Test func liveStaysOnTheUsersScreen() {
        let state = app()
        state.toggleParallelScreen()
        state.setLive(true)
        #expect(!state.live && !state.wantsLive)
    }
}
