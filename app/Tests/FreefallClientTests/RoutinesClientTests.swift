import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@Suite struct RoutinesClientTests {
    func sample() -> NamedRoutine {
        NamedRoutine(name: "weekly report",
                     plan: RoutinePlan(request: "Export this week", target: "FixtureApp",
                                       steps: [RoutineStep(action: "press", role: "AXButton", label: "Export")]))
    }

    @Test func routinesSetReplacesTheCatalogOnTheBrain() throws {
        let s = ClientSession(config: SessionConfig())
        var sent: [Envelope] = []
        s.connection.sentTap = { sent.append($0) }
        s.setRoutines([sample()])
        let env = try #require(sent.last)
        #expect(env.type == EventType.routinesSet)
        let wire = try env.payload(RoutinesSet.self)
        #expect(wire.routines == [sample()])
        // The wire shape is the brain's: name + plan, nothing else.
        #expect(env.data["routines"]?.array?.first?["plan"]?["request"]?.string == "Export this week")
        s.setRoutines([])
        let cleared = try #require(sent.last)
        #expect(cleared.data["routines"]?.array?.isEmpty == true)
    }

    @Test func explicitRunSetsRoutineOnlyAndNeverReplay() throws {
        let s = ClientSession(config: SessionConfig())
        var sent: [Envelope] = []
        s.connection.sentTap = { sent.append($0) }
        s.sendText("run weekly report", routineOnly: true)
        let env = try #require(sent.last)
        #expect(env.type == EventType.inputTextAppend)
        #expect(env.data["text"]?.string == "run weekly report")
        #expect(env.data["routine_only"]?.bool == true)
        #expect(env.data["replay"] == nil)
        s.sendText("ordinary request")
        #expect(sent.last?.data["routine_only"] == nil)
    }

    @Test func sessionCapabilitiesAdvertiseRoutines() {
        let s = ClientSession(config: SessionConfig())
        #expect(s.capabilities.contains("routines"))
    }

    @Test func taskUpdatedCarriesARoutineCandidate() throws {
        let json = #"{"task_id":7,"state":"done","title":"weekly report","origin":"user","routine":{"request":"Export this week","target":"FixtureApp","steps":[{"action":"press","role":"AXButton","label":"Export"},{"action":"type","role":"AXSearchField","label":"Search","word":1}]}}"#
        let t = try JSONDecoder().decode(TaskUpdated.self, from: Data(json.utf8))
        #expect(t.routine?.target == "FixtureApp")
        #expect(t.routine?.steps.count == 2)
        #expect(t.routine?.steps[1].word == 1)
        let done = try JSONDecoder().decode(TaskUpdated.self, from: Data(#"{"task_id":8,"state":"done","title":"plain"}"#.utf8))
        #expect(done.routine == nil)
    }
}
