import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

struct TaskSpeechTests {
    func task(_ state: String, _ note: String = "", id: String = "1") -> TaskUpdated {
        TaskUpdated(taskID: id, state: state, title: "Private request", notes: note.isEmpty ? [] : [note])
    }

    @MainActor @Test func writtenAnswerAndSayShareOneVoice() {
        var cfg = SessionConfig()
        cfg.mode = .guide
        let s = ClientSession(config: cfg)
        let fake = FakeSpeech()
        s.speaker = fake
        s.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": "1", "state": "active"]))
        s.queue = [WireCommand(cmdID: "a", line: #"answer "Which window?""#, mode: "guide")]
        s.pump()
        #expect(fake.spoken == ["Which window?"])
        s.say("which window?")
        #expect(fake.spoken.count == 1)
        s.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": "2", "state": "active"]))
        s.say("Which window?")
        #expect(fake.spoken.count == 2)
    }

    @MainActor @Test func k2StyleReachesPlannerAndVerifiedSpeechOnlyWhenEnabled() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        #expect(!ClientSession(config: cfg).capabilities.contains("replies.k2"))
        cfg.k2Personality = true
        let session = ClientSession(config: cfg)
        #expect(session.capabilities.contains("replies.k2"))
        let fake = FakeSpeech()
        session.speaker = fake
        session.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": "1", "state": "active"]))
        _ = session.taskSpeech.command(.click(x: 3, y: 4, button: .left, count: 1), mode: .drive)
        #expect(fake.spoken.isEmpty)
        let finished = Envelope(type: EventType.taskUpdated, ts: 1,
                                data: ["task_id": "1", "state": "done", "notes": ["Verified the target window closed."]])
        session.handle(finished)
        session.handle(finished)
        #expect(fake.spoken.count == 1)
        #expect(fake.spoken.first?.contains("window") == true)
        #expect(fake.spoken.first?.contains("closed") == true)
        #expect(fake.spoken.first != "I verified that the window closed.")
    }

    @Test func verifiedClosureOnlyAfterCompletion() {
        var speech = TaskSpeech()
        let closed = task("done", "Verified the target window closed.")
        #expect(speech.update(closed, mode: .drive) == nil)
        #expect(speech.update(task("active"), mode: .drive) == nil)
        #expect(speech.command(.inspect(x: 0, y: 0, w: 30, h: 30), mode: .drive) == nil)
        #expect(speech.command(.click(x: 3, y: 4, button: .left, count: 1), mode: .drive) == nil)
        #expect(speech.update(task("active"), mode: .drive) == nil)
        #expect(speech.update(closed, mode: .drive) == "I verified that the window closed.")
        #expect(speech.update(closed, mode: .drive) == nil)
    }

    @Test func reactivatedTaskDoesNotReadOldNotes() {
        var speech = TaskSpeech()
        _ = speech.update(task("active", "Previous result"), mode: .drive)
        _ = speech.reply("I’ll open the application.")
        _ = speech.command(.open(target: "Example"), mode: .drive)
        #expect(speech.update(task("done", "Opened Example."), mode: .drive) == "Opened Example.")
        _ = speech.update(task("active", "Opened Example."), mode: .drive)
        #expect(speech.update(task("stopped", "Opened Example."), mode: .drive) == nil)
    }

    @Test func failedTaskAndHistoryDoNotEcho() {
        var speech = TaskSpeech()
        _ = speech.update(task("active"), mode: .drive)
        let reason = "The window is covered."
        #expect(speech.failure(ErrorEvent(code: "stopped", message: reason)) == reason)
        #expect(speech.update(task("stopped", reason), mode: .drive) == nil)
        #expect(speech.update(task("done", "Old message", id: "0"), mode: .drive) == nil)
    }

    @Test func onePermissionPromptPerRequest() {
        var speech = TaskSpeech()
        let request = ConfirmRequest(confirmID: "c", cmdID: nil, summary: "Sensitive command", countdown: 10)
        let line = speech.permission(request)
        #expect(line?.contains("approve or decline") == true)
        #expect(line?.contains("Sensitive") == false)
        #expect(speech.permission(request) == nil)
        let unrelated = speech.resolvePermission("other")
        #expect(!unrelated)
        let resolved = speech.resolvePermission("c")
        #expect(resolved)
    }

    @Test func silentSimulationAndNoRedundantSummary() {
        for mode in [InputMode.drive, .dryRun, .background] {
            var speech = TaskSpeech()
            _ = speech.update(task("active"), mode: mode)
            _ = speech.command(.open(target: "Example"), mode: mode)
            if mode != .dryRun { #expect(speech.reply("Opened Example.") != nil) }
            #expect(speech.update(task("done", "Opened the application"), mode: mode) == nil)
        }
    }

    @MainActor @Test func stoppedAndLiveSessionsStaySilent() {
        let s = ClientSession(config: SessionConfig())
        let fake = FakeSpeech()
        s.speaker = fake
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true, "provider": "fake:x"]))
        s.announce("Hello")
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": false]))
        s.userStop()
        s.announce("Failed")
        #expect(fake.spoken.isEmpty)
    }
}
