import FreefallClient
import SwiftUI

/// History: tasks by day, each action with its six clocks
/// (See, Send, Think, Act, App, Check).
struct HistoryView: View {
    static let defaultSize = NSSize(width: 780, height: 520)
    static let minimumSize = NSSize(width: 680, height: 420)
    @ObservedObject var state: AppState
    @ViewState var selection: String?
    @ViewState var query = ""

    var filtered: [TaskRecord] {
        Self.filter(state.tasks, matching: query)
    }

    private static func searchTerm(_ query: String) -> String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func filter(_ tasks: [TaskRecord], matching query: String) -> [TaskRecord] {
        let term = searchTerm(query)
        return term.isEmpty ? tasks : tasks.filter { $0.title.localizedCaseInsensitiveContains(term) }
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
        NavigationSplitView {
            List(selection: $selection) {
                ForEach(groups, id: \.0) { g in
                    Section(g.0) {
                        ForEach(g.1) { t in row(t).tag(t.id) }
                    }
                }
            }
            .searchable(text: $query, placement: .sidebar, prompt: "Search tasks")
            .navigationSplitViewColumnWidth(min: 200, ideal: 230, max: 280)
        } detail: {
            if let t = Self.detailTask(from: state.tasks, matching: query, selection: selection) {
                detail(t)
            } else {
                Text(Self.searchTerm(query).isEmpty ? "No tasks yet" : "No tasks match your search").font(T.body).foregroundStyle(P.ink2)
            }
        }
        .tint(P.canopy)
        .frame(minWidth: Self.minimumSize.width, minHeight: Self.minimumSize.height)
        .onAppear {
            if selection == nil { selection = Self.detailTask(from: state.tasks, matching: query, selection: nil)?.id }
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
                        state.ask(t.title, replay: true)  // never remembered: the title may be model text
                    }.buttonStyle(SecondaryButton())
                    Button("Copy log") {
                        let log = t.steps.map { "\($0.line)\t\(String(format: "%.2f s", $0.totalMs / 1000))" }.joined(separator: "\n")
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(log, forType: .string)
                    }.buttonStyle(SecondaryButton())
                }
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(P.surface)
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
    static let clockColors: [Color] = [P.ink3, P.ink3.opacity(0.5), P.canopy, P.canopyHi.opacity(0.6), P.sky, P.sky.opacity(0.45)]

    var legend: some View {
        HStack(spacing: 12) {
            ForEach(0..<6) { i in
                HStack(spacing: 4) {
                    RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[i]).frame(width: 8, height: 8)
                    Text(Self.clockNames[i]).font(T.caption).foregroundStyle(P.ink2)
                }
            }
            HStack(spacing: 4) {
                Hatch().frame(width: 8, height: 8).clipShape(RoundedRectangle(cornerRadius: 2))
                Text("Waited for you").font(T.caption).foregroundStyle(P.ink2)
            }
        }
        .accessibilityHidden(true)
    }

    static let timingSegmentSpacing: Double = 1
    static let timingSegmentMinWidth: Double = 1.5

    /// Budget segment widths so every non-zero clock (plus inter-segment gaps
    /// and minimum widths) fits inside `trackWidth` without clipping the tail.
    static func timingSegmentWidths(
        values: [Double],
        scale: Double,
        trackWidth: Double,
        spacing: Double = timingSegmentSpacing,
        minSegmentWidth: Double = timingSegmentMinWidth
    ) -> [Double] {
        var widths = Array(repeating: 0.0, count: values.count)
        guard scale > 0, trackWidth > 0 else { return widths }
        let active = values.indices.filter { values[$0] > 0 }
        guard !active.isEmpty else { return widths }

        let gaps = Double(active.count - 1) * spacing
        let usable = max(0, trackWidth - gaps)
        guard usable > 0 else { return widths }

        let floorWidth = min(minSegmentWidth, usable / Double(active.count))
        for i in active {
            widths[i] = max(floorWidth, values[i] / scale * usable)
        }

        let total = active.reduce(0.0) { $0 + widths[$1] }
        let excess = total - usable
        if excess > 0 {
            let slack = active.reduce(0.0) { $0 + max(0, widths[$1] - floorWidth) }
            if slack > 0 {
                for i in active {
                    let s = max(0, widths[i] - floorWidth)
                    widths[i] -= excess * (s / slack)
                }
            }
        }
        return widths
    }

    /// Split the Act segment into active + waited sub-widths whose sum equals `segmentWidth`.
    static func actSegmentSplit(segmentWidth: Double, actMs: Double, waitedMs: Double) -> (active: Double, waited: Double) {
        guard segmentWidth > 0 else { return (0, 0) }
        guard actMs > 0, waitedMs > 0 else { return (segmentWidth, 0) }
        let waitRatio = min(1, waitedMs / actMs)
        if waitRatio >= 1 { return (0, segmentWidth) }
        let rawActive = segmentWidth * (1 - waitRatio)
        let active = min(segmentWidth, max(1, rawActive))
        return (active, max(0, segmentWidth - active))
    }

    func actionRow(_ n: Int, _ s: Step, scale: Double) -> some View {
        let values = [s.see, s.send, s.think, s.act, s.app, s.check].map { $0 ?? 0 }
        return HStack(spacing: 10) {
            Text("\(n)").font(T.mono).foregroundStyle(P.ink3).frame(width: 16, alignment: .leading)
            VStack(alignment: .leading, spacing: 2) {
                Text(s.line).font(T.mono).foregroundStyle(P.ink).lineLimit(1)
                Text(s.text).font(T.caption).foregroundStyle(P.ink3).lineLimit(1)
            }
            .frame(width: 170, alignment: .leading)
            Image(systemName: s.ok ? "checkmark" : "xmark").font(.system(size: 9, weight: .bold)).foregroundStyle(s.ok ? P.canopy : P.cutaway)
            VStack(alignment: .leading, spacing: 2) {
                GeometryReader { geo in
                    let width = max(0, geo.size.width)
                    let widths = Self.timingSegmentWidths(values: values, scale: scale, trackWidth: width)
                    HStack(spacing: Self.timingSegmentSpacing) {
                        ForEach(0..<6) { i in
                            let w = widths[i]
                            if w > 0 {
                                if i == 3, let waited = s.waitedMs, waited > 0 {
                                    let split = Self.actSegmentSplit(segmentWidth: w, actMs: values[3], waitedMs: waited)
                                    HStack(spacing: 0) {
                                        if split.active > 0 {
                                            RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[3]).frame(width: split.active)
                                        }
                                        if split.waited > 0 {
                                            Hatch().frame(width: split.waited).clipShape(RoundedRectangle(cornerRadius: 2))
                                        }
                                    }
                                } else {
                                    RoundedRectangle(cornerRadius: 2).fill(Self.clockColors[i]).frame(width: w)
                                }
                            }
                        }
                    }
                    .frame(width: width, height: 10, alignment: .leading)
                    .clipped()
                }
                .frame(minWidth: 80, maxWidth: .infinity)
                .frame(height: 10)
                if let waited = s.waitedMs, waited > 0 {
                    Text(String(format: "waited %.1f s for you", waited / 1000)).font(.system(size: 9.5)).foregroundStyle(P.hold)
                        .lineLimit(1)
                }
            }
            .help(zip(Self.clockNames, values).map { "\($0) \(Int($1)) ms" }.joined(separator: "  "))
            Text(String(format: "%.2f s", s.totalMs / 1000)).font(T.monoStrong.monospacedDigit()).foregroundStyle(P.ink)
                .fixedSize().frame(width: 58, alignment: .trailing)
        }
        .padding(.vertical, 9)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Action \(n), \(s.text), \(String(format: "%.1f", s.totalMs / 1000)) seconds: think \(Int(s.think ?? 0)) milliseconds, act \(Int(s.act ?? 0))")
    }
}

/// Amber diagonal stripes for time spent waiting on a confirmation.
struct Hatch: View {
    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(P.hold.opacity(0.25)))
            var x: CGFloat = -size.height
            while x < size.width {
                var p = Path()
                p.move(to: CGPoint(x: x, y: size.height))
                p.addLine(to: CGPoint(x: x + size.height, y: 0))
                ctx.stroke(p, with: .color(P.hold), lineWidth: 1.6)
                x += 4
            }
        }
    }
}
