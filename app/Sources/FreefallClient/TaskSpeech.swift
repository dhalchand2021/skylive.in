import Foundation
import FreefallCore

/// One foreground task at a time. Never read back old history, raw commands,
/// or the user's request. Only a final task event can announce success.
struct TaskSpeech {
    private var active: String?
    private var initialNotes: [String] = []
    private var acted = false
    private var replied = false
    private var failed = false
    private var lines = Set<String>()
    private var prompt: String?

    mutating func unique(_ text: String) -> String? {
        let line = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let key = line.lowercased().split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
            .trimmingCharacters(in: .punctuationCharacters)
        guard !key.isEmpty, lines.insert(key).inserted else { return nil }
        return line
    }

    mutating func reply(_ text: String) -> String? {
        guard let line = unique(text) else { return nil }
        replied = true
        return line
    }

    mutating func command(_ command: Command, mode: InputMode) -> String? {
        if case .draw(let spec) = command, spec.shape == .answer, let text = spec.text {
            return reply(text)
        }
        if !command.isGuideSafe && (mode == .drive || mode == .background) {
            acted = true
            replied = false  // an earlier question or progress line preceded this action
        }
        return nil
    }

    mutating func failure(_ error: ErrorEvent) -> String? {
        failed = true
        let notice = CompanionNotice.error(code: error.code, message: error.message)
        // Avoid reading long diagnostic dumps aloud.
        return unique(notice.full.count <= 320 ? notice.full : notice.short)
    }

    mutating func permission(_ request: ConfirmRequest) -> String? {
        guard prompt != request.confirm_id else { return nil }
        prompt = request.confirm_id
        return "Please review the action on screen and approve or decline it."
    }

    mutating func resolvePermission(_ id: String) -> Bool {
        guard prompt == id else { return false }
        prompt = nil
        return true
    }

    mutating func update(_ task: TaskUpdated, mode: InputMode, k2: Bool = false) -> String? {
        if task.state == "active", active != task.task_id {
            self = TaskSpeech()
            active = task.task_id
            initialNotes = task.notes ?? []
        }
        guard task.task_id == active, task.state == "done" || task.state == "stopped" else { return nil }
        active = nil
        guard !failed else { return nil }
        let notes = task.notes ?? []
        let note = notes == initialNotes ? "" : (notes.last?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "")
        if task.state == "stopped" {
            guard !note.isEmpty else { return nil }
            return unique(note.count <= 320 ? note : "The task stopped. Check the details on screen.")
        }
        guard acted, !replied, mode == .drive || mode == .background else { return nil }
        if note == "Verified the target window closed." {
            guard k2 else { return "I verified that the window closed." }
            return [
                "I closed the window and verified it. I prefer evidence to optimism.",
                "The window is closed. I checked, since clicking a button and getting a result are two different things.",
                "I verified that the window closed. A remarkably cooperative window."
            ].randomElement()
        }
        if note.isEmpty || note.hasPrefix("instant:") || note == "done" || note.count > 240 || note.hasPrefix("verified complete by step_done") {
            return k2 ? "The task is complete. I’ll spare you the procedural details." : "The task is complete."
        }
        return unique(note)
    }
}
