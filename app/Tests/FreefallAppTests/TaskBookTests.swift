import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

private func step(_ id: String, _ line: String) -> Step {
    Step(id: id, line: line, text: line, status: .done)
}

@Test func aRestartedBrainStartsANewRecordForTheSameTaskID() {
    var tasks: [TaskRecord] = []
    let first = Date(timeIntervalSince1970: 1000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "open Google Chrome"), session: "s_a", mode: "background", in: &tasks, now: first)
    TaskBook.record(step("c_000000000001", "press cmd+space"), session: "s_a", in: &tasks)
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "open Google Chrome"), session: "s_a", mode: "background", in: &tasks, now: first.addingTimeInterval(5))

    // The brain restarts: task "1" and command c_000000000001 again.
    let second = Date(timeIntervalSince1970: 2000)
    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "search YouTube"), session: "s_b", mode: "drive", in: &tasks, now: second)
    TaskBook.record(step("c_000000000001", "click 10 10"), session: "s_b", in: &tasks)
    TaskBook.update(TaskUpdated(taskID: "1", state: "done", title: "search YouTube"), session: "s_b", mode: "drive", in: &tasks, now: second.addingTimeInterval(3))

    #expect(tasks.count == 2)
    let new = tasks[0], old = tasks[1]
    #expect(new.id != old.id)
    #expect(new.title == "search YouTube" && new.mode == "drive" && new.started == second)
    #expect(new.ended == second.addingTimeInterval(3))
    #expect(new.steps.map(\.line) == ["click 10 10"])
    #expect(old.title == "open Google Chrome" && old.mode == "background" && old.started == first)
    #expect(old.ended == first.addingTimeInterval(5))
    #expect(old.steps.map(\.line) == ["press cmd+space"])
}

@Test func stepsAndClocksIgnoreStaleRecordsFromHistory() {
    // An older record (raw task id, no run) left "active" when the app quit.
    var tasks = [TaskRecord(id: "1", title: "old", state: "active", started: Date(timeIntervalSince1970: 0), mode: "background",
                            steps: [step("c_000000000001", "press cmd+space")])]
    TaskBook.record(step("c_000000000001", "type x"), session: "s_b", in: &tasks)
    #expect(tasks[0].steps.map(\.line) == ["press cmd+space"])
    #expect(TaskBook.stepIndex(cmd: "c_000000000001", session: "s_b", in: tasks) == nil)

    TaskBook.update(TaskUpdated(taskID: "1", state: "active", title: "new"), session: "s_b", mode: "drive", in: &tasks)
    TaskBook.record(step("c_000000000001", "type x"), session: "s_b", in: &tasks)
    #expect(tasks.count == 2)
    #expect(tasks[0].steps.map(\.line) == ["type x"])
    #expect(tasks[1].steps.map(\.line) == ["press cmd+space"])
    #expect(TaskBook.stepIndex(cmd: "c_000000000001", session: "s_b", in: tasks)! == (0, 0))
}

@Test func olderHistoryFilesStillLoad() throws {
    let json = """
    [{"id":"2","title":"open Google Chrome","state":"done","started":700000000,"ended":700000010,"mode":"background","notes":[],
      "steps":[{"id":"c_000000000001","line":"press cmd+space","text":"Pressed cmd+space","status":"done","ok":true,"via":"pid-events"}]}]
    """
    let tasks = try JSONDecoder().decode([TaskRecord].self, from: Data(json.utf8))
    #expect(tasks.count == 1 && tasks[0].id == "2" && tasks[0].run == nil && tasks[0].steps.count == 1)
}

@Test func taskHistoryRetainsOnlyNewestFinishedRunsWithoutDroppingPendingRuns() {
    let start = Date(timeIntervalSince1970: 1000)
    var tasks = (1...200).map { number in
        TaskRecord(id: String(number), title: "Finished", state: "done", started: start, ended: start, mode: "guide")
    }
    tasks += [
        TaskRecord(id: "active", run: "test/active", title: "Active", state: "active", started: start, mode: "guide"),
        TaskRecord(id: "queued", run: "test/queued", title: "Queued", state: "queued", started: start, mode: "guide"),
    ]
    TaskBook.update(TaskUpdated(taskID: "new", state: "done", title: "New"), session: "test", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 202)
    #expect(tasks.first?.title == "New")
    #expect(!tasks.contains { $0.id == "200" })
    #expect(tasks.suffix(2).map(\.id) == ["active", "queued"])

    TaskBook.update(TaskUpdated(taskID: "active", state: "done", title: "Active"), session: "test", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201)
    #expect(tasks.last?.id == "queued")
}

@Test func anUnfinishedRecordOfAnEarlierSessionCountsTowardTheHistoryLimit() {
    let start = Date(timeIntervalSince1970: 1000)
    // The app quit mid-task last time: that record stays "active" for good.
    let stale = TaskRecord(id: "stale", run: "old/1", title: "Interrupted", state: "active", started: start, mode: "guide")
    var tasks = [stale] + (1...199).map { number in
        TaskRecord(id: String(number), title: "Finished", state: "done", started: start, ended: start, mode: "guide")
    }
    TaskBook.update(TaskUpdated(taskID: "a", state: "done", title: "A"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 200 && tasks.contains { $0.id == "stale" })
    TaskBook.update(TaskUpdated(taskID: "b", state: "active", title: "B"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201)  // this session's active run is outside the limit
    TaskBook.update(TaskUpdated(taskID: "c", state: "done", title: "C"), session: "new", mode: "guide", in: &tasks, now: start)
    #expect(tasks.count == 201 && tasks.contains { $0.title == "B" })
    #expect(!tasks.contains { $0.id == "199" })
    for n in 0..<200 {
        TaskBook.update(TaskUpdated(taskID: "d\(n)", state: "done", title: "D"), session: "new", mode: "guide", in: &tasks, now: start)
    }
    #expect(!tasks.contains { $0.id == "stale" })
    #expect(tasks.contains { $0.title == "B" && $0.state == "active" })
}

/// A refused step keeps the client's reason and reads it, not "Clicked"
/// (public #1297: the refusal surfaced as only "command failed or denied").
@Test func aFailedStepReadsItsRefusalReason() {
    var s = Step(id: "c_1", line: "click 102 390 left", text: "Clicked", status: .failed, ok: false,
                 error: "off_target_window: blocked by another app's window")
    #expect(s.detail == "blocked by another app's window")
    s.error = "no_target_app"  // a code without its own words still reads
    #expect(s.detail == "no_target_app")
    let ran = Step(id: "c_2", line: "click 1 2 left", text: "Clicked", status: .done)
    #expect(ran.detail == "Clicked")
}

/// A saved failed step from before the reason was kept still names the
/// failure in words. History already marks it with an icon; the caption
/// used to stay "Clicked", the same as a successful click (#1849 review).
@Test func aLegacyFailedStepWithoutAReasonStillNamesTheFailure() throws {
    let json = """
    [{"id":"2","title":"open youtube","state":"stopped","started":700000000,"ended":700000010,"mode":"background","notes":[],
      "steps":[
        {"id":"c_ok","line":"click 343 560","text":"Clicked","status":"done","ok":true,"via":"pid-events"},
        {"id":"c_fail","line":"click 305 547","text":"Clicked","status":"failed","ok":false,"via":"none"}
      ]}]
    """
    let tasks = try JSONDecoder().decode([TaskRecord].self, from: Data(json.utf8))
    #expect(tasks.count == 1 && tasks[0].steps.count == 2)
    let ran = tasks[0].steps[0], failed = tasks[0].steps[1]
    #expect(ran.ok && ran.detail == "Clicked")
    #expect(!failed.ok && failed.status == .failed && failed.via == "none" && failed.error == nil)
    #expect(failed.text == "Clicked")
    #expect(failed.detail == "Failed")
    #expect(failed.detail != ran.detail)
    #expect(!failed.detail.contains(failed.line))
    #expect(!failed.detail.contains("click"))

    let roundTrip = try JSONDecoder().decode([TaskRecord].self, from: JSONEncoder().encode(tasks))
    #expect(roundTrip[0].steps[1].error == nil)
    #expect(roundTrip[0].steps[1].detail == "Failed")

    var blank = failed
    blank.error = ""
    #expect(blank.detail == "Failed")

    var withReason = failed
    withReason.error = "off_target_window: blocked by another app's window"
    #expect(withReason.detail == "blocked by another app's window")
}
