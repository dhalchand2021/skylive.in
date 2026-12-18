import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

@Suite struct RoutineOfferTests {
    @MainActor
    func makeState() -> (AppState, URL) {
        let suite = "ai.freefall.app.routine-tests-\(UUID().uuidString)"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("freefall-routine-app-\(UUID().uuidString)")
        return (AppState(store: store, memory: MemoryStore(directory: dir)), dir)
    }

    func plan(_ request: String = "Export this week") -> RoutinePlan {
        RoutinePlan(request: request, target: "FixtureApp", steps: [RoutineStep(action: "press", role: "AXButton", label: "Export")])
    }

    @MainActor
    @Test func finishedPlanIsOfferedReviewedAndSavedLocally() throws {
        let (state, dir) = makeState()
        defer { try? FileManager.default.removeItem(at: dir) }
        state.offerRoutine(plan: plan(), title: "Export weekly")
        let offer = try #require(state.routineOffer)
        #expect(offer.title == "Export weekly")
        #expect(offer.plan == plan())
        #expect(state.routineOfferName == "Export weekly")
        #expect(state.savedRoutines.isEmpty)

        state.routineOfferName = "  weekly report  "
        state.saveRoutineOffer()
        #expect(state.routineOffer == nil)
        #expect(state.routineOfferName == "")
        #expect(state.savedRoutines.map(\.name) == ["weekly report"])
        #expect(RoutineStore(directory: dir).contents.routines == state.savedRoutines)
        #expect(state.routineNote?.contains("Saved") == true)

        // The same plan is not offered again once saved.
        state.offerRoutine(plan: plan(), title: "Export weekly")
        #expect(state.routineOffer == nil)
    }

    @MainActor
    @Test func duplicateOrEmptyNamesKeepTheOfferForCorrection() throws {
        let (state, dir) = makeState()
        defer { try? FileManager.default.removeItem(at: dir) }
        state.offerRoutine(plan: plan(), title: "Export weekly")
        state.routineOfferName = "weekly report"
        state.saveRoutineOffer()
        state.offerRoutine(plan: plan("Another"), title: "Another")
        state.routineOfferName = " WEEKLY REPORT "
        state.saveRoutineOffer()
        #expect(state.routineOffer != nil)
        #expect(state.routineNote?.contains("already exists") == true)
        state.routineOfferName = "   "
        state.saveRoutineOffer()
        #expect(state.routineOffer != nil)
        #expect(state.routineNote?.contains("Enter a name") == true)
        state.dismissRoutineOffer()
        #expect(state.routineOffer == nil && state.routineNote == nil)
    }

    @MainActor
    @Test func deletingRemovesTheRoutineAndRunningNeedsAConnection() throws {
        let (state, dir) = makeState()
        defer { try? FileManager.default.removeItem(at: dir) }
        state.offerRoutine(plan: plan(), title: "Export weekly")
        state.routineOfferName = "weekly report"
        state.saveRoutineOffer()
        let routine = try #require(state.savedRoutines.first)
        state.runRoutine(routine)
        #expect(state.routineNote?.contains("Connect") == true)
        state.deleteRoutine(routine)
        #expect(state.savedRoutines.isEmpty)
        #expect(RoutineStore(directory: dir).contents.routines.isEmpty)
    }
}
