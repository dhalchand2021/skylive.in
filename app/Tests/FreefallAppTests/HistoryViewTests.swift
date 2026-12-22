import Foundation
import Testing
@testable import FreefallApp

@Test func historyDetailIgnoresASelectionHiddenBySearch() {
    let date = Date(timeIntervalSince1970: 0)
    let unrelated = TaskRecord(id: "1", title: "Shopping", state: "done", started: date, mode: "dryRun")
    let matching = TaskRecord(id: "2", title: "Draft notes", state: "done", started: date, mode: "dryRun")

    #expect(HistoryView.detailTask(from: [unrelated, matching], matching: "NOTES", selection: unrelated.id)?.id == matching.id)
    #expect(HistoryView.detailTask(from: [unrelated], matching: "notes", selection: unrelated.id) == nil)
    #expect(HistoryView.detailTask(from: [unrelated, matching], matching: "", selection: unrelated.id)?.id == unrelated.id)
}

@Test func historySearchIgnoresLeadingAndTrailingWhitespace() {
    let date = Date(timeIntervalSince1970: 0)
    let unrelated = TaskRecord(id: "1", title: "Shopping", state: "done", started: date, mode: "dryRun")
    let matching = TaskRecord(id: "2", title: "Draft notes", state: "done", started: date, mode: "dryRun")
    let tasks = [unrelated, matching]

    #expect(HistoryView.filter(tasks, matching: "  draft notes\n") == [matching])
    #expect(HistoryView.detailTask(from: tasks, matching: "\t \n", selection: unrelated.id)?.id == unrelated.id)
    #expect(HistoryView.filter(tasks, matching: "draft  notes").isEmpty)
}

@Test func historyCopiesOnlyTaskMetadataWhenNoActionsWereRecorded() {
    let start = Date(timeIntervalSince1970: 100)
    var task = TaskRecord(id: "private-id", title: "Private request", state: "stopped", started: start,
                          ended: start.addingTimeInterval(1.5), mode: "dry-run", notes: ["Private screen text"])
    #expect(HistoryView.logText(for: task) == "Task stopped · dry-run mode · 0 actions · 1.5 s")

    task.state = "done"
    #expect(HistoryView.logText(for: task) == "Task done · dry-run mode · 0 actions · 1.5 s")

    task.state = "unexpected\ntext"
    task.mode = "other private text"
    #expect(HistoryView.logText(for: task) == "Task unknown · unknown mode · 0 actions · 1.5 s")
}

@Test func historyKeepsCommandOrderAndTimingInTheActionLog() {
    let task = TaskRecord(id: "1", title: "Request", state: "done", started: Date(), mode: "guide", steps: [
        Step(id: "a", line: "look", text: "Looked", status: .done, see: 250, think: 1000),
        Step(id: "b", line: "wait 500", text: "Waited", status: .done, act: 500),
    ])
    #expect(HistoryView.logText(for: task) == "look\t1.25 s\nwait 500\t0.50 s")
}
