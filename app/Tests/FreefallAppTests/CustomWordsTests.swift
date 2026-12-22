import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

final class RestartCounter {
    var value = 0
}

@MainActor
@Suite(.serialized) struct CustomWordsTests {
    /// An isolated state: its own defaults suite, no real brain starts and no
    /// history file writes. `applyBrainSettings` counts restarts instead.
    func makeState() -> (state: AppState, store: UserDefaults, restarts: RestartCounter, suite: String) {
        let suite = "ai.freefall.app.custom-words-tests-\(UUID().uuidString)"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let state = AppState(store: store)
        let restarts = RestartCounter()
        state.applyBrainSettings = { restarts.value += 1 }
        return (state, store, restarts, suite)
    }

    @Test func savedCustomWordsAreSanitizedDedupedAndCappedOnSave() {
        let previousHistory = HistoryStore.enabled
        HistoryStore.enabled = false
        defer { HistoryStore.enabled = previousHistory }
        let (state, store, restarts, suite) = makeState()
        defer { store.removePersistentDomain(forName: suite) }

        let tail = (0..<120).map { "Word\($0)" }.joined(separator: ",")
        state.sttCustomWordsText = " Jev, jev\n\nKubernetes\n" + tail
        // Typing does not persist or restart anything.
        #expect(restarts.value == 0)
        #expect(store.stringArray(forKey: "sttCustomWords") == nil)
        #expect(state.sttCustomWordsDirty)

        state.applySttCustomWords()
        let stored = store.stringArray(forKey: "sttCustomWords") ?? []
        #expect(stored.first == "Jev")
        #expect(stored.count == BrainLaunch.maxCustomWords)
        #expect(state.sttCustomWords.count == BrainLaunch.maxCustomWords)
        #expect(!state.sttCustomWords.contains("jev"))
        #expect(state.savedCustomWords == stored)
        #expect(!state.sttCustomWordsDirty)
        #expect(!state.pendingBrainRestart)
        #expect(restarts.value == 1)
    }

    @Test func editingCustomWordsDoesNotRestartTheBrain() async {
        let previousHistory = HistoryStore.enabled
        HistoryStore.enabled = false
        defer { HistoryStore.enabled = previousHistory }
        let (state, store, restarts, suite) = makeState()
        defer { store.removePersistentDomain(forName: suite) }

        state.sttCustomWordsText = "Tess\nAnna"
        #expect(restarts.value == 0)
        #expect(!state.pendingBrainRestart)
        #expect(state.sttCustomWordsDirty)
        #expect(store.stringArray(forKey: "sttCustomWords") == nil)

        // Longer than the old 0.5 s typing debounce: still no restart.
        try? await Task.sleep(nanoseconds: 650_000_000)
        #expect(restarts.value == 0)
        #expect(store.stringArray(forKey: "sttCustomWords") == nil)
    }

    @Test func savingCustomWordsDuringATaskPersistsAndDefersTheRestart() {
        let previousHistory = HistoryStore.enabled
        HistoryStore.enabled = false
        defer { HistoryStore.enabled = previousHistory }
        let (state, store, restarts, suite) = makeState()
        defer { store.removePersistentDomain(forName: suite) }

        state.brainSession = "s1"
        state.tasks = [
            TaskRecord(id: "1", run: "s1/1", title: "Working", state: "active", started: Date(), mode: "background")
        ]
        #expect(state.hasActiveTask)

        state.sttCustomWordsText = "Tess"
        state.applySttCustomWords()

        // Persisted, but no restart and the running task is untouched.
        #expect(state.savedCustomWords == ["Tess"])
        #expect(store.stringArray(forKey: "sttCustomWords") == ["Tess"])
        #expect(restarts.value == 0)
        #expect(state.pendingBrainRestart)
        #expect(state.sttCustomWordsNote != nil)
        #expect(state.hasActiveTask)
        #expect(state.tasks.first?.state == "active")

        // Once the task finishes, the deferred restart runs exactly once.
        state.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "Working"))
        #expect(!state.hasActiveTask)
        #expect(!state.pendingBrainRestart)
        #expect(state.sttCustomWordsNote == nil)
        #expect(restarts.value == 1)
    }

    @Test func finishingFirstLookClearsItBeforeADeferredCustomWordsRestart() {
        let previousHistory = HistoryStore.enabled
        HistoryStore.enabled = false
        defer { HistoryStore.enabled = previousHistory }
        let (state, store, restarts, suite) = makeState()
        defer { store.removePersistentDomain(forName: suite) }

        // A custom-words save deferred behind a running task.
        state.brainSession = "s1"
        state.tasks = [
            TaskRecord(id: "1", run: "s1/1", title: "Working", state: "active", started: Date(), mode: "background")
        ]
        state.sttCustomWordsText = "Tess"
        state.applySttCustomWords()
        #expect(state.pendingBrainRestart)

        // The first look runs before the disclosure is accepted.
        state.consent = Disclosure.Consent()
        state.autoStartBrain = true
        state.brainURL = "ws://127.0.0.1:8765/v1/session"
        state.ensureBrain = { _, _ in }
        state.runFirstLook()
        #expect(state.firstLook && !state.disclosureAccepted)

        var firstLookWhenApplied: Bool?
        state.applyBrainSettings = {
            firstLookWhenApplied = state.firstLook
            restarts.value += 1
        }
        state.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "scroll down"))
        #expect(firstLookWhenApplied == false, "the first look is cleared before the deferred restart runs")
        #expect(!state.firstLook)
        #expect(restarts.value == 1)
        #expect(!state.pendingBrainRestart)
    }

    @Test func aDeferredCustomWordsRestartAfterFirstLookStopsTheBrainWithoutAskingForConsent() {
        let previousHistory = HistoryStore.enabled
        HistoryStore.enabled = false
        defer { HistoryStore.enabled = previousHistory }
        let (state, store, _, suite) = makeState()
        defer { store.removePersistentDomain(forName: suite) }

        state.brainSession = "s1"
        state.tasks = [
            TaskRecord(id: "1", run: "s1/1", title: "Working", state: "active", started: Date(), mode: "background")
        ]
        state.sttCustomWordsText = "Tess"
        state.applySttCustomWords()
        #expect(state.pendingBrainRestart)

        state.consent = Disclosure.Consent()
        state.autoStartBrain = true
        state.brainURL = "ws://127.0.0.1:8765/v1/session"
        var specs: [String] = []
        state.ensureBrain = { [unowned state] _, _ in specs.append(state.brainProviderSpec) }
        var stops = 0
        state.brainIsRunning = { true }
        state.stopOwnBrain = { stops += 1 }
        var disclosures = 0
        state.showDisclosure = { disclosures += 1 }
        state.applyBrainSettings = { [unowned state] in state.brainSettingsChanged() }

        state.runFirstLook()
        state.taskUpdated(TaskUpdated(taskID: "1", state: "done", title: "scroll down"))

        #expect(!state.firstLook)
        #expect(!state.pendingBrainRestart)
        #expect(!state.needsDisclosure)
        #expect(disclosures == 0)
        #expect(state.session == nil)
        #expect(specs == ["fake:demo"], "no brain start for the saved words before the consent")
        #expect(stops == 2, "endFirstLook and brainSettingsChanged both stop the own brain")
    }

    @Test func savingCustomWordsWhenIdleAppliesImmediately() {
        let previousHistory = HistoryStore.enabled
        HistoryStore.enabled = false
        defer { HistoryStore.enabled = previousHistory }
        let (state, store, restarts, suite) = makeState()
        defer { store.removePersistentDomain(forName: suite) }

        state.sttCustomWordsText = "Kubernetes"
        #expect(restarts.value == 0)
        state.applySttCustomWords()
        #expect(state.savedCustomWords == ["Kubernetes"])
        #expect(store.stringArray(forKey: "sttCustomWords") == ["Kubernetes"])
        #expect(!state.pendingBrainRestart)
        #expect(restarts.value == 1)

        // Saving unchanged words again is a no-op.
        state.applySttCustomWords()
        #expect(restarts.value == 1)
    }
}
