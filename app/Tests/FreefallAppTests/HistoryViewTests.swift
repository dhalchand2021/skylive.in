import AppKit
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

@MainActor @Test func historyWithAnActionKeepsTheSidebarInsideTheWindow() throws {
    _ = NSApplication.shared
    let suite = "ai.freefall.history-layout." + UUID().uuidString
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    store.set("Demo", forKey: "provider")
    let state = AppState(store: store)
    let step = Step(id: "s", line: "click 40 30", text: "Select a note", status: .done)
    state.tasks = [TaskRecord(id: "t", title: "Read notes", state: "done", started: Date(), mode: "dryRun", steps: [step])]

    let window = AppWindows.make("history", state: state)
    defer { window.close() }
    let content = try #require(window.contentView)
    window.layoutIfNeeded()
    content.layoutSubtreeIfNeeded()
    #expect(content.bounds.width == 780)
    func splitView(in view: NSView) -> NSSplitView? {
        if let split = view as? NSSplitView { return split }
        for child in view.subviews {
            if let split = splitView(in: child) { return split }
        }
        return nil
    }
    let split = try #require(splitView(in: content))
    let frame = split.convert(split.bounds, to: content)
    #expect(frame.minX >= content.bounds.minX)
    #expect(frame.maxX <= content.bounds.maxX)
}
