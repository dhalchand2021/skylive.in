import FreefallClient
import SwiftUI

struct DailyRoutineApp: Identifiable, Equatable {
    let id: String
    let name: String
    let detail: String
    let icon: String
    let tint: Color
}

struct DailyRoutineTask: Identifiable, Equatable {
    let id: String
    let title: String
    let detail: String
}

struct DailyTasksDemoState: Equatable {
    static let apps: [DailyRoutineApp] = [
        .init(id: "calendar", name: "Calendar", detail: "Plan the day", icon: "calendar", tint: P.sky),
        .init(id: "mail", name: "Mail", detail: "Check your inbox", icon: "envelope", tint: P.canopy),
        .init(id: "notes", name: "Notes", detail: "Keep ideas close", icon: "note.text", tint: P.hold),
    ]

    static let tasks: [DailyRoutineTask] = [
        .init(id: "review", title: "Review today's schedule", detail: "Pick your top priorities"),
        .init(id: "reply", title: "Reply to important messages", detail: "Keep it thoughtful and brief"),
        .init(id: "focus", title: "Protect a focus block", detail: "Make room for deep work"),
        .init(id: "wrap", title: "Write an end-of-day note", detail: "Capture wins and next steps"),
    ]

    var runningApps: Set<String> = ["calendar", "mail"]
    var completedTasks: Set<String> = ["review"]
    var draftSaved = false

    mutating func toggleApp(_ id: String) {
        if runningApps.contains(id) {
            runningApps.remove(id)
        } else {
            runningApps.insert(id)
        }
    }

    mutating func startWorkday() {
        runningApps = Set(Self.apps.map(\.id))
    }

    mutating func endWorkday() {
        runningApps.removeAll()
    }

    mutating func toggleTask(_ id: String) {
        if completedTasks.contains(id) {
            completedTasks.remove(id)
        } else {
            completedTasks.insert(id)
        }
    }

    mutating func saveDraft() {
        draftSaved = true
    }
}

struct DailyTasksView: View {
    @State private var demo = DailyTasksDemoState()
    @State private var recipient = "Jordan"
    @State private var message = "Morning! I reviewed the plan and will send over an update after my focus block."

    private var completedCount: Int { demo.completedTasks.count }
    private var progress: Double {
        Double(completedCount) / Double(DailyTasksDemoState.tasks.count)
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    dayCard
                    HStack(alignment: .top, spacing: 16) {
                        appsCard
                        checklistCard
                    }
                    messageCard
                    footer
                }
                .padding(22)
            }
        }
        .frame(width: 820, height: 680)
        .background(P.surface)
        .tint(P.canopy)
    }

    private var header: some View {
        HStack(spacing: 10) {
            DropMark(size: 22)
            VStack(alignment: .leading, spacing: 1) {
                Text("Freefall").font(T.headline).foregroundStyle(P.ink)
                Text("DAILY ROUTINE").font(T.caption).foregroundStyle(P.ink3)
            }
            Spacer()
            HStack(spacing: 6) {
                Circle().fill(P.sky).frame(width: 7, height: 7)
                Text("LOCAL DEMO").font(T.caption).foregroundStyle(P.ink2)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(Capsule().fill(P.surfaceSunken))
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
        .overlay(alignment: .bottom) { Rectangle().fill(P.hairline).frame(height: 1) }
    }

    private var dayCard: some View {
        HStack(alignment: .center, spacing: 20) {
            VStack(alignment: .leading, spacing: 9) {
                Text(Date.now.formatted(.dateTime.weekday(.wide).month(.wide).day()).uppercased())
                    .font(T.caption).tracking(1.1).foregroundStyle(P.ink2)
                Text("Your day, at a glance").font(T.display).foregroundStyle(P.ink)
                Text("A calmer start, one small step at a time.")
                    .font(T.body).foregroundStyle(P.ink2)
                HStack(spacing: 9) {
                    Button("Start workday") { demo.startWorkday() }
                        .buttonStyle(PrimaryButton())
                    Button("Close apps") { demo.endWorkday() }
                        .buttonStyle(SecondaryButton())
                }
                .padding(.top, 4)
            }
            Spacer(minLength: 4)
            VStack(alignment: .leading, spacing: 8) {
                Text("TODAY'S PROGRESS").font(T.caption).tracking(0.7).foregroundStyle(P.ink2)
                Text("\(completedCount) of \(DailyRoutineDemoState.tasks.count)")
                    .font(.system(size: 25, weight: .semibold, design: .rounded)).foregroundStyle(P.ink)
                ProgressView(value: progress).tint(P.canopy)
                Text(demo.runningApps.isEmpty ? "Apps are closed" : "\(demo.runningApps.count) apps open")
                    .font(T.caption).foregroundStyle(P.ink2)
            }
            .padding(15)
            .frame(width: 170, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surface.opacity(0.8)))
        }
        .padding(20)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            RoundedRectangle(cornerRadius: Theme.Radius.window)
                .fill(LinearGradient(colors: [P.canopySoft, P.surfaceSunken.opacity(0.7)], startPoint: .topLeading, endPoint: .bottomTrailing))
        }
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.window).stroke(P.hairline, lineWidth: 0.5))
    }

    private var appsCard: some View {
        routineCard(title: "Your apps", subtitle: "Open what you need, close what you don't.", icon: "square.grid.2x2") {
            VStack(spacing: 0) {
                ForEach(Array(DailyTasksDemoState.apps.enumerated()), id: \.element.id) { index, app in
                    appRow(app)
                    if index < DailyTasksDemoState.apps.count - 1 {
                        Divider().overlay(P.hairline).padding(.leading, 42)
                    }
                }
            }
        }
    }

    private func appRow(_ app: DailyRoutineApp) -> some View {
        let isOpen = demo.runningApps.contains(app.id)
        return HStack(spacing: 10) {
            Image(systemName: app.icon)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(app.tint)
                .frame(width: 32, height: 32)
                .background(RoundedRectangle(cornerRadius: 9).fill(app.tint.opacity(0.12)))
            VStack(alignment: .leading, spacing: 2) {
                Text(app.name).font(T.label).foregroundStyle(P.ink)
                Text(isOpen ? "Open · simulated" : app.detail).font(T.caption).foregroundStyle(P.ink2)
            }
            Spacer(minLength: 4)
            Button(isOpen ? "Quit" : "Launch") { demo.toggleApp(app.id) }
                .buttonStyle(LinkButton(color: isOpen ? P.ink2 : P.canopy))
                .accessibilityLabel("\(isOpen ? "Quit" : "Launch") \(app.name) in demo")
        }
        .padding(.vertical, 9)
    }

    private var checklistCard: some View {
        routineCard(title: "Daily checklist", subtitle: "A few useful things to finish today.", icon: "checklist") {
            VStack(spacing: 0) {
                ForEach(Array(DailyTasksDemoState.tasks.enumerated()), id: \.element.id) { index, task in
                    taskRow(task)
                    if index < DailyTasksDemoState.tasks.count - 1 {
                        Divider().overlay(P.hairline).padding(.leading, 29)
                    }
                }
            }
        }
    }

    private func taskRow(_ task: DailyRoutineTask) -> some View {
        let isDone = demo.completedTasks.contains(task.id)
        return Button { demo.toggleTask(task.id) } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: isDone ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 17))
                    .foregroundStyle(isDone ? P.landed : P.ink3)
                    .frame(width: 20)
                    .padding(.top, 1)
                VStack(alignment: .leading, spacing: 3) {
                    Text(task.title).font(T.label).foregroundStyle(isDone ? P.ink2 : P.ink)
                        .strikethrough(isDone)
                    Text(task.detail).font(T.caption).foregroundStyle(P.ink2)
                }
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
            .padding(.vertical, 9)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(task.title)
        .accessibilityValue(isDone ? "Completed" : "Not completed")
        .accessibilityHint("Toggle this daily task")
    }

    private var messageCard: some View {
        routineCard(title: "Message draft", subtitle: "Write a quick note and keep it ready.", icon: "paperplane") {
            VStack(alignment: .leading, spacing: 11) {
                HStack(spacing: 10) {
                    Text("To").font(T.caption).foregroundStyle(P.ink2).frame(width: 30, alignment: .leading)
                    TextField("Recipient", text: $recipient)
                        .textFieldStyle(.plain).font(T.body).foregroundStyle(P.ink)
                        .padding(9)
                        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
                }
                HStack(alignment: .top, spacing: 10) {
                    Text("Note").font(T.caption).foregroundStyle(P.ink2).frame(width: 30, alignment: .leading).padding(.top, 9)
                    TextEditor(text: $message)
                        .font(T.body).foregroundStyle(P.ink)
                        .scrollContentBackground(.hidden)
                        .frame(height: 64)
                        .padding(4)
                        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
                }
                HStack(spacing: 10) {
                    Button(demo.draftSaved ? "Draft saved" : "Save draft locally") {
                        demo.saveDraft()
                    }
                    .buttonStyle(SecondaryButton())
                    .disabled(demo.draftSaved)
                    Text(demo.draftSaved ? "Saved in this demo only · not delivered" : "Nothing is sent from this prototype.")
                        .font(T.caption).foregroundStyle(P.ink2)
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 6) {
            Image(systemName: "hand.raised").foregroundStyle(P.sky)
            Text("Demo only. App controls, checklist, and drafts stay on this screen; no OS actions or messages are sent.")
                .foregroundStyle(P.ink2)
        }
        .font(T.caption)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func routineCard<Content: View>(
        title: String,
        subtitle: String,
        icon: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 9) {
                Image(systemName: icon).font(.system(size: 14, weight: .semibold)).foregroundStyle(P.canopy)
                    .frame(width: 28, height: 28)
                    .background(RoundedRectangle(cornerRadius: 8).fill(P.canopySoft))
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(T.headline).foregroundStyle(P.ink)
                    Text(subtitle).font(T.caption).foregroundStyle(P.ink2)
                }
            }
            content()
        }
        .padding(15)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.window).fill(P.surface))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.window).stroke(P.hairline, lineWidth: 0.5))
        .shadow(color: .black.opacity(0.035), radius: 8, y: 3)
    }
}
