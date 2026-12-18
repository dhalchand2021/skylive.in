import Foundation
import Testing
@testable import FreefallCore

@Suite struct RoutineStoreTests {
    func tempDir() -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("freefall-routines-\(UUID().uuidString)")
    }

    func plan(_ request: String = "Export this week", target: String = "FixtureApp") -> RoutinePlan {
        RoutinePlan(request: request, target: target, steps: [
            RoutineStep(action: "press", role: "AXButton", label: "Export"),
            RoutineStep(action: "type", role: "AXSearchField", label: "Search", word: 1),
            RoutineStep(action: "plan"),
        ])
    }

    @Test func routinesRoundTripInAPrivateFile() throws {
        let dir = tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RoutineStore(directory: dir)
        let saved = try store.add(name: "weekly report", plan: plan())
        #expect(saved.name == "weekly report")
        let again = RoutineStore(directory: dir)
        #expect(again.contents.routines == [saved])
        let attrs = try FileManager.default.attributesOfItem(atPath: again.url.path)
        #expect((attrs[.posixPermissions] as? NSNumber)?.intValue == 0o600)
        try again.remove(name: " WEEKLY   report ")
        #expect(again.contents.routines.isEmpty)
        #expect(FileManager.default.fileExists(atPath: again.url.path))
        #expect(RoutineStore(directory: dir).contents.routines.isEmpty)
    }

    @Test func duplicateAndInvalidNamesAreRefused() throws {
        let dir = tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RoutineStore(directory: dir)
        try store.add(name: "weekly report", plan: plan())
        #expect(throws: RoutineStoreError.duplicateName) { try store.add(name: " Weekly   REPORT ", plan: plan("other")) }
        for bad in ["", "   ", "line\nbreak", "tab\there", String(repeating: "x", count: 81)] {
            let e = #expect(throws: RoutineStoreError.self) { try store.add(name: bad, plan: plan("other")) }
            if case .invalidName(let why)? = e { #expect(!why.isEmpty) }
        }
        // Leading/trailing spaces are trimmed into the saved name.
        let trimmed = try store.add(name: "  open notes  ", plan: plan("Open notes"))
        #expect(trimmed.name == "open notes")
    }

    @Test func fullStoreAndInvalidPlansAreRefused() throws {
        let dir = tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RoutineStore(directory: dir)
        for n in 1...RoutineStore.maxRoutines {
            try store.add(name: "routine \(n)", plan: plan("Request \(n)"))
        }
        #expect(throws: RoutineStoreError.full) { try store.add(name: "one more", plan: plan("Request 33")) }

        let bad = [
            RoutinePlan(request: "", target: "FixtureApp", steps: [RoutineStep(action: "plan")]),
            RoutinePlan(request: "x", target: "", steps: [RoutineStep(action: "plan")]),
            RoutinePlan(request: "x", target: "FixtureApp", steps: []),
            RoutinePlan(request: "x", target: "FixtureApp", steps: [RoutineStep(action: "click", role: "AXButton", label: "Go")]),
            RoutinePlan(request: "x", target: "FixtureApp", steps: [RoutineStep(action: "press", role: "AXButton", label: "")]),
            RoutinePlan(request: "x", target: "FixtureApp", steps: [RoutineStep(action: "type", role: "AXSearchField", label: "Search")]),
            RoutinePlan(request: "x", target: "FixtureApp", steps: [RoutineStep(action: "plan", role: "AXButton", label: "Go")]),
            RoutinePlan(request: String(repeating: "x", count: 513), target: "FixtureApp", steps: [RoutineStep(action: "plan")]),
        ]
        for p in bad {
            #expect(throws: RoutineStoreError.invalidPlan) { try store.add(name: "bad", plan: p) }
        }
    }

    @Test func loadDropsMalformedDuplicatesAndExtraEntries() throws {
        let dir = tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let valid = NamedRoutine(name: "keep", plan: plan())
        let duplicate = NamedRoutine(name: " KEEP ", plan: plan("other"))
        let malformed = NamedRoutine(name: "bad", plan: RoutinePlan(request: "x", target: "FixtureApp", steps: []))
        let data = try JSONEncoder().encode(RoutineStore.Contents(routines: [malformed, valid, duplicate]))
        try data.write(to: dir.appendingPathComponent("routines.json"))
        let loaded = RoutineStore(directory: dir).contents.routines
        #expect(loaded == [valid])
    }

    @Test func suggestedNamesAvoidDuplicatesAndFitTheLimit() throws {
        let dir = tempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RoutineStore(directory: dir)
        try store.add(name: "Export weekly", plan: plan("Export"))
        #expect(store.suggestedName(for: plan("Export 2"), title: "Export weekly") == "Export weekly 2")
        #expect(store.suggestedName(for: plan("Export 2"), title: String(repeating: "y", count: 200)).count == 80)
        #expect(store.contains(plan: plan("Export")))
        #expect(!store.contains(plan: plan("other")))
    }

    @Test func planSummariesAreReadable() {
        let lines = plan().stepsSummary
        #expect(lines.count == 3)
        #expect(lines[0].contains("Export"))
        #expect(lines[1].contains("word 1") && lines[1].contains("Search"))
        #expect(lines[2].contains("planner"))
    }
}
