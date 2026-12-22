import AppKit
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

/// Public #2567: fixed-width timing bars in the detail pane used to force
/// NavigationSplitView wider than the 780 pt window, centering the overflow
/// and clipping both the sidebar's left edge and the detail's right edge.
@MainActor
@Test func historySidebarStaysInsideWindowAtDefaultMinimumAndWideSizes() async throws {
    _ = NSApplication.shared
    let beforeHistoryEnabled = HistoryStore.enabled
    HistoryStore.enabled = false
    defer { HistoryStore.enabled = beforeHistoryEnabled }

    let suite = "ai.freefall.history-layout-tests"
    let store = try #require(UserDefaults(suiteName: suite))
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }

    let state = AppState(store: store)
    state.keyIsSaved = { _ in true }
    state.chatgptSignIn = .missing
    state.status = .connected

    let now = Date()
    let cal = Calendar.current
    var todayTask = TaskRecord(
        id: "today",
        title: "Search for Jev",
        state: "done",
        started: now.addingTimeInterval(-600),
        ended: now.addingTimeInterval(-591.6),
        mode: "background",
        notes: ["Typed Jev in Directory and pressed Search after the 3 s confirm."]
    )
    todayTask.steps = [
        Step(id: "1", line: "click 712 116", text: "Clicked the search field", status: .done, see: 90, send: 40, think: 610, act: 120, app: 180, check: 100),
        Step(id: "2", line: "click 852 116", text: "Pressed Search", status: .done, see: 90, send: 40, think: 410, act: 3260, app: 120, check: 100, waitedMs: 3000),
    ]
    let yesterday = cal.date(byAdding: .day, value: -1, to: now) ?? now.addingTimeInterval(-86_400)
    let earlier = cal.date(byAdding: .day, value: -3, to: now) ?? now.addingTimeInterval(-259_200)
    state.tasks = [
        todayTask,
        TaskRecord(id: "yesterday", title: "Rename the Q4 deck in Finder", state: "done", started: yesterday, ended: yesterday.addingTimeInterval(14), mode: "background"),
        TaskRecord(id: "earlier", title: "Book Thursday 3 pm with Sam", state: "stopped", started: earlier, ended: earlier.addingTimeInterval(9), mode: "background"),
    ]

    let window = AppWindows.make("history", state: state)
    defer { window.orderOut(nil) }

    #expect(window.styleMask.contains(.resizable))
    #expect(window.contentMinSize == HistoryView.minimumSize)

    func firstView<V: NSView>(of type: V.Type, in root: NSView) -> V? {
        if let match = root as? V { return match }
        for child in root.subviews {
            if let found = firstView(of: type, in: child) { return found }
        }
        return nil
    }

    func settleLayout(at size: NSSize) async throws -> (split: CGRect, outline: CGRect, contentWidth: CGFloat) {
        window.setContentSize(size)
        window.layoutIfNeeded()
        for _ in 0..<100 {
            if let content = window.contentView {
                content.layoutSubtreeIfNeeded()
                if let split = firstView(of: NSSplitView.self, in: content),
                   let outline = firstView(of: NSOutlineView.self, in: content),
                   split.frame.width > 0, outline.frame.width > 0 {
                    let splitRect = split.convert(split.bounds, to: nil)
                    let outlineRect = outline.convert(outline.bounds, to: nil)
                    if abs(splitRect.width - content.bounds.width) <= 1.0 && outlineRect.minX >= -0.5 {
                        return (splitRect, outlineRect, content.bounds.width)
                    }
                }
            }
            try await Task.sleep(for: .milliseconds(10))
        }
        let content = try #require(window.contentView)
        let split = try #require(firstView(of: NSSplitView.self, in: content))
        let outline = try #require(firstView(of: NSOutlineView.self, in: content))
        return (split.convert(split.bounds, to: nil), outline.convert(outline.bounds, to: nil), content.bounds.width)
    }

    for size in [HistoryView.defaultSize, HistoryView.minimumSize, NSSize(width: 960, height: 560)] {
        let measured = try await settleLayout(at: size)
        #expect(measured.split.minX >= -0.5, "split view overflows left edge at \(size): \(measured.split)")
        #expect(measured.split.maxX <= measured.contentWidth + 0.5, "split view overflows right edge at \(size): \(measured.split) vs \(measured.contentWidth)")
        #expect(measured.outline.minX >= -0.5, "sidebar outline clips left edge at \(size): \(measured.outline)")
        #expect(measured.outline.maxX <= measured.contentWidth + 0.5, "sidebar outline exceeds window at \(size): \(measured.outline)")
    }
}

@Test func timingBarSegmentsFitInsideTrackWithGapsAndMinimums() {
    let cases: [([Double], Double, Double)] = [
        ([90, 40, 410, 3260, 120, 100], 4020, 114.5),  // 680 pt window with 230 pt sidebar
        ([90, 40, 410, 3260, 120, 100], 4020, 214.5),  // 780 pt default window
        ([1, 1, 1, 10_000, 1, 1], 10_005, 80),         // five tiny segments hitting min width
        ([10, 10, 10, 10, 10, 10], 60, 10),            // narrower than 6 * minWidth + gaps
    ]
    for (values, scale, trackWidth) in cases {
        let widths = HistoryView.timingSegmentWidths(values: values, scale: scale, trackWidth: trackWidth)
        let active = widths.indices.filter { values[$0] > 0 }
        let gaps = Double(max(0, active.count - 1)) * HistoryView.timingSegmentSpacing
        var cursor = 0.0
        for (offset, idx) in active.enumerated() {
            #expect(widths[idx] > 0, "active segment \(idx) should stay visible")
            cursor += widths[idx]
            if offset < active.count - 1 { cursor += HistoryView.timingSegmentSpacing }
        }
        #expect(cursor <= trackWidth + 0.001, "last nonzero segment overflows track \(trackWidth): end=\(cursor), gaps=\(gaps)")
        if trackWidth >= Double(active.count) * HistoryView.timingSegmentMinWidth + gaps {
            for idx in active {
                #expect(widths[idx] >= HistoryView.timingSegmentMinWidth - 0.001)
            }
        }
    }

    for (segW, actMs, waitedMs) in [(88.0, 3260.0, 3000.0), (40.0, 3260.0, 3259.0), (40.0, 3260.0, 3260.0)] {
        let split = HistoryView.actSegmentSplit(segmentWidth: segW, actMs: actMs, waitedMs: waitedMs)
        #expect(abs((split.active + split.waited) - segW) < 0.001)
        #expect(split.active >= 0 && split.waited >= 0)
    }
}
