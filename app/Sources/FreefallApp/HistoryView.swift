import AppKit
import FreefallClient
import SwiftUI

/// History: tasks by day, each action with its six clocks
/// (See, Send, Think, Act, App, Check). 780 x 520.
struct HistoryView: View {
    @ObservedObject var state: AppState
    var embedded: Bool = false
    @ObservedObject private var accessibility = AccessibilitySettings.shared
    @Environment(\.dismiss) private var dismiss
    @State var selection: String?
    @State var query = ""
    @State private var logCopied = false
    @State private var copiedResetTask: Task<Void, Never>?
    @FocusState private var listFocused: Bool

    var filtered: [TaskRecord] {
        Self.filter(state.tasks, matching: query)
    }

    static func filter(_ tasks: [TaskRecord], matching query: String) -> [TaskRecord] {
        query.isEmpty ? tasks : tasks.filter { $0.title.localizedCaseInsensitiveContains(query) }
    }

    var groups: [(String, [TaskRecord])] {
        let cal = Calendar.current
        var today: [TaskRecord] = [], yesterday: [TaskRecord] = [], earlier: [TaskRecord] = []
        for t in filtered {
            if cal.isDateInToday(t.started) { today.append(t) } else if cal.isDateInYesterday(t.started) { yesterday.append(t) } else { earlier.append(t) }
        }
        return [("Today", today), ("Yesterday", yesterday), ("Earlier", earlier)].filter { !$0.1.isEmpty }
    }

    static func detailTask(from tasks: [TaskRecord], matching query: String, selection: String?) -> TaskRecord? {
        let visible = filter(tasks, matching: query)
        return visible.first { $0.id == selection } ?? visible.first { $0.state != "active" } ?? visible.first
    }

    var body: some View {
        Group {
            if embedded {
                embeddedBody
            } else {
                standaloneBody
            }
        }
        .tint(P.canopy)
        .onExitCommand {
            if !query.isEmpty {
                query = ""
            } else if !embedded {
                dismiss()
                NSApp.keyWindow?.close()
            }
        }
        .onAppear {
            if selection == nil { selection = Self.detailTask(from: state.tasks, matching: query, selection: nil)?.id }
            DispatchQueue.main.async { listFocused = true }
        }
        .onChange(of: selection) { _, _ in
            copiedResetTask?.cancel()
            copiedResetTask = nil
            logCopied = false
        }
        .onDisappear {
            copiedResetTask?.cancel()
            copiedResetTask = nil
        }
    }

    private var standaloneBody: some View {
        NavigationSplitView {
            List(selection: $selection) {
                ForEach(groups, id: \.0) { g in
                    Section(g.0) {
                        ForEach(g.1) { t in row(t).tag(t.id) }
                    }
                }
            }
            .focused($listFocused)
            .searchable(text: $query, placement: .sidebar, prompt: "Search tasks")
            .navigationSplitViewColumnWidth(230)
        } detail: {
            detailPane
        }
        .frame(width: 780, height: 520)
    }

    private var embeddedBody: some View {
        HStack(spacing: 0) {
            VStack(spacing: 0) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 12))
                        .foregroundStyle(P.ink3)
                        .accessibilityHidden(true)
                    TextField("Search tasks", text: $query)
                        .textFieldStyle(.plain)
                        .font(T.callout)
                        .foregroundStyle(P.ink)
                        .accessibilityLabel("Search tasks")
                    if !query.isEmpty {
                        Button { query = "" } label: {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 12))
                                .foregroundStyle(P.ink3)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Clear search")
                    }
                }
                .padding(.horizontal, 10)
                .frame(height: 32)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
                .padding(10)

                Divider().overlay(P.hairline)

                if groups.isEmpty {
                    VStack(spacing: 6) {
                        Image(systemName: "clock")
                            .font(.system(size: 20))
                            .foregroundStyle(P.ink3)
                            .accessibilityHidden(true)
                        Text(query.isEmpty ? "No tasks yet" : "No matches")
                            .font(T.callout)
                            .foregroundStyle(P.ink2)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    List(selection: $selection) {
                        ForEach(groups, id: \.0) { g in
                            Section(g.0) {
                                ForEach(g.1) { t in row(t).tag(t.id) }
                            }
                        }
                    }
                    .listStyle(.inset)
                    .focused($listFocused)
                }
            }
            .frame(width: 190)
            .background(P.surface)

            Divider().overlay(P.hairline)

            detailPane
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private var detailPane: some View {
        if let t = Self.detailTask(from: state.tasks, matching: query, selection: selection) {
            detail(t)
        } else {
            VStack(spacing: 8) {
                Image(systemName: "clock.arrow.circlepath")
                    .font(.system(size: 24))
                    .foregroundStyle(P.ink3)
                    .accessibilityHidden(true)
                Text(query.isEmpty ? "No tasks yet" : "No tasks match your search")
                    .font(T.body)
                    .foregroundStyle(P.ink2)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(P.surface)
        }
    }

    func row(_ t: TaskRecord) -> some View {
        HStack(spacing: 8) {
            StepGlyph(status: t.state == "active" ? .active : t.landed ? .done : .failed)
            VStack(alignment: .leading, spacing: 1) {
                Text(t.title).font(T.body).lineLimit(1)
                Text(t.started.formatted(date: .omitted, time: .shortened)).font(T.caption).foregroundStyle(P.ink3)
            }
            Spacer()
            Text(formatDuration(t.duration)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
        }
        .frame(height: 34)
        .accessibilityElement(children: .combine)
    }

    func detail(_ t: TaskRecord) -> some View {
        let scale = max(1, t.steps.map(\.totalMs).max() ?? 1)
        let waited = t.steps.compactMap(\.waitedMs).reduce(0, +)
        return ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(t.title).font(T.title).foregroundStyle(P.ink)
                    Text(meta(t, waited: waited)).font(T.caption).foregroundStyle(P.ink2)
                }
                if !t.notes.isEmpty {
                    Text(t.notes.joined(separator: " ")).font(T.body).foregroundStyle(P.ink2)
                        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
                }
                legend
                VStack(spacing: 0) {
                    ForEach(Array(t.steps.enumerated()), id: \.1.id) { i, s in
                        actionRow(i + 1, s, scale: scale)
                        if i < t.steps.count - 1 { Divider().overlay(P.hairline) }
                    }
                }
                HStack(spacing: 8) {
                    Button("Replay in Dry-run") {
                        state.mode = .dryRun
                        state.ask(t.title)
                    }.buttonStyle(SecondaryButton())
                    Button {
                        copyLog(for: t)
                    } label: {
                        HStack(spacing: 5) {
                            if logCopied {
                                Image(systemName: "checkmark")
                                    .font(T.caption.weight(.semibold))
                                    .accessibilityHidden(true)
                            }
                            Text(logCopied ? "Log copied" : "Copy log")
                        }
                    }
                    .buttonStyle(SecondaryButton())
                    .accessibilityLabel(logCopied ? "Log copied" : "Copy log")
                }
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(P.surface)
    }

    private func copyLog(for t: TaskRecord) {
        let log = t.steps.map { "\($0.line)\t\(String(format: "%.2f s", $0.totalMs / 1000))" }.joined(separator: "\n")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(log, forType: .string)
        logCopied = true
        NSAccessibility.post(
            element: NSApp as Any,
            notification: .announcementRequested,
            userInfo: [.announcement: "Log copied", .priority: NSAccessibilityPriorityLevel.medium.rawValue]
        )
        copiedResetTask?.cancel()
        copiedResetTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(2))
            if !Task.isCancelled { logCopied = false }
        }
    }

    func meta(_ t: TaskRecord, waited: Double) -> String {
        let cal = Calendar.current
        let day = cal.isDateInToday(t.started) ? "Today" : cal.isDateInYesterday(t.started) ? "Yesterday"
            : t.started.formatted(.dateTime.day().month(.abbreviated))
        var s = "\(day) \(t.started.formatted(date: .omitted, time: .shortened)) · \(t.mode.capitalized) · \(t.steps.count) actions · \(String(format: "%.1f s", t.duration))"
        if waited > 0 { s += String(format: ", %.1f s of it waiting for you", waited / 1000) }
        return s
    }

    static let clockNames = ["See", "Send", "Think", "Act", "App", "Check"]
    // High-contrast semantic tokens (>= 3:1 in both light and dark modes).
    static let clockColors: [Color] = [P.ink, P.ink2, P.canopyText, P.canopyDeep, P.skyText, P.landedText]

    static func spokenClockLabel(number n: Int, step s: Step) -> String {
        let values = [s.see, s.send, s.think, s.act, s.app, s.check].map { Int($0 ?? 0) }
        let parts = zip(clockNames, values).map { "\($0.lowercased()) \($1) milliseconds" }.joined(separator: ", ")
        var label = "Action \(n), \(s.text), \(s.ok ? "succeeded" : "failed"), \(String(format: "%.1f", s.totalMs / 1000)) seconds: \(parts)"
        if let waited = s.waitedMs, waited > 0 {
            label += String(format: ", waited %.1f seconds for you", waited / 1000)
        }
        return label
    }

    var legend: some View {
        HStack(spacing: embedded ? 7 : 12) {
            ForEach(0..<6) { i in
                HStack(spacing: 3) {
                    clockSwatch(index: i)
                        .frame(width: 9, height: 9)
                        .clipShape(RoundedRectangle(cornerRadius: 2))
                    Text(Self.clockNames[i]).font(T.caption).foregroundStyle(P.ink2)
                }
            }
            HStack(spacing: 3) {
                Hatch().frame(width: 9, height: 9).clipShape(RoundedRectangle(cornerRadius: 2))
                Text(embedded ? "Wait" : "Waited for you").font(T.caption).foregroundStyle(P.ink2)
            }
        }
        .accessibilityHidden(true)
    }

    @ViewBuilder
    private func clockSwatch(index: Int) -> some View {
        if accessibility.differentiateWithoutColor {
            ClockPattern(index: index, color: Self.clockColors[index])
        } else {
            Self.clockColors[index]
        }
    }

    func actionRow(_ n: Int, _ s: Step, scale: Double) -> some View {
        let values = [s.see, s.send, s.think, s.act, s.app, s.check].map { $0 ?? 0 }
        let nameWidth: Double = embedded ? 115 : 170
        let width: Double = embedded ? 110 : 230
        return HStack(spacing: embedded ? 8 : 10) {
            Text("\(n)").font(T.mono).foregroundStyle(P.ink3).frame(width: 16, alignment: .leading)
            VStack(alignment: .leading, spacing: 2) {
                Text(s.line).font(T.mono).foregroundStyle(P.ink).lineLimit(1)
                Text(s.text).font(T.caption).foregroundStyle(P.ink3).lineLimit(1)
            }
            .frame(width: nameWidth, alignment: .leading)
            Image(systemName: s.ok ? "checkmark" : "xmark")
                .font(T.caption.weight(.bold))
                .foregroundStyle(s.ok ? P.landedText : P.cutawayText)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 1) {
                    ForEach(0..<6) { i in
                        let w = max(0, values[i] / scale * width)
                        if w > 0 {
                            if i == 3, let waited = s.waitedMs, waited > 0 {
                                let ww = min(w, waited / scale * width)
                                HStack(spacing: 0) {
                                    clockSwatch(index: 3)
                                        .clipShape(RoundedRectangle(cornerRadius: 2))
                                        .frame(width: max(1.5, w - ww))
                                    Hatch().frame(width: ww).clipShape(RoundedRectangle(cornerRadius: 2))
                                }
                            } else {
                                clockSwatch(index: i)
                                    .clipShape(RoundedRectangle(cornerRadius: 2))
                                    .frame(width: max(2, w))
                            }
                        }
                    }
                }
                .frame(width: width, height: 10, alignment: .leading)
                if let waited = s.waitedMs, waited > 0 {
                    Text(String(format: "waited %.1f s for you", waited / 1000))
                        .font(T.caption)
                        .foregroundStyle(P.holdText)
                }
            }
            .help(zip(Self.clockNames, values).map { "\($0) \(Int($1)) ms" }.joined(separator: "  "))
            Spacer(minLength: 4)
            Text(String(format: "%.2f s", s.totalMs / 1000)).font(T.monoStrong.monospacedDigit()).foregroundStyle(P.ink)
                .fixedSize().frame(width: 54, alignment: .trailing)
        }
        .padding(.vertical, 9)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Self.spokenClockLabel(number: n, step: s))
    }
}

/// Distinct monochrome-safe pattern per timing clock for Differentiate Without Color.
private struct ClockPattern: View {
    let index: Int
    let color: Color

    var body: some View {
        Canvas { ctx, size in
            let rect = CGRect(origin: .zero, size: size)
            switch index {
            case 0: // Solid
                ctx.fill(Path(rect), with: .color(color))
            case 1: // Vertical stripes
                ctx.fill(Path(rect), with: .color(color.opacity(0.3)))
                var x: CGFloat = 1
                while x < size.width {
                    ctx.fill(Path(CGRect(x: x, y: 0, width: 1.4, height: size.height)), with: .color(color))
                    x += 3
                }
            case 2: // Horizontal stripes
                ctx.fill(Path(rect), with: .color(color.opacity(0.3)))
                var y: CGFloat = 1
                while y < size.height {
                    ctx.fill(Path(CGRect(x: 0, y: y, width: size.width, height: 1.6)), with: .color(color))
                    y += 3.5
                }
            case 3: // Diagonal right
                ctx.fill(Path(rect), with: .color(color.opacity(0.3)))
                var x: CGFloat = -size.height
                while x < size.width {
                    var p = Path()
                    p.move(to: CGPoint(x: x, y: size.height))
                    p.addLine(to: CGPoint(x: x + size.height, y: 0))
                    ctx.stroke(p, with: .color(color), lineWidth: 1.4)
                    x += 3.5
                }
            case 4: // Dots
                ctx.fill(Path(rect), with: .color(color.opacity(0.3)))
                var x: CGFloat = 1.5
                while x < size.width {
                    var y: CGFloat = 1.5
                    while y < size.height {
                        ctx.fill(Path(ellipseIn: CGRect(x: x - 1, y: y - 1, width: 2, height: 2)), with: .color(color))
                        y += 3.5
                    }
                    x += 3.5
                }
            default: // Border outline with centre line
                ctx.fill(Path(rect), with: .color(color.opacity(0.25)))
                ctx.stroke(Path(rect.insetBy(dx: 0.75, dy: 0.75)), with: .color(color), lineWidth: 1.5)
            }
        }
    }
}

/// Amber diagonal stripes for time spent waiting on a confirmation.
struct Hatch: View {
    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(P.holdText.opacity(0.22)))
            var x: CGFloat = -size.height
            while x < size.width {
                var p = Path()
                p.move(to: CGPoint(x: x, y: size.height))
                p.addLine(to: CGPoint(x: x + size.height, y: 0))
                ctx.stroke(p, with: .color(P.holdText), lineWidth: 1.6)
                x += 4
            }
        }
    }
}
