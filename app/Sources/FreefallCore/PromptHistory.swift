/// Session-only recall of typed requests. Task titles can come from the model.
public struct PromptHistory {
    private var entries: [String] = []
    private var index: Int?
    private var draft = ""

    public init() {}

    public mutating func record(_ text: String) {
        reset()
        // Never offer a truncated or redacted command for resubmission.
        guard MemoryStore.clean(text) == text, entries.last != text else { return }
        entries.append(text)
        if entries.count > MemoryStore.maxTasks { entries.removeFirst() }
    }

    public mutating func reset() {
        index = nil
        draft = ""
    }

    public mutating func older(from current: String) -> String? {
        guard !entries.isEmpty else { return nil }
        if index == nil { draft = current }
        let next = max(0, (index ?? entries.count) - 1)
        index = next
        return entries[next]
    }

    public mutating func newer() -> String? {
        guard let index else { return nil }
        if index + 1 == entries.count {
            defer { reset() }
            return draft
        }
        self.index = index + 1
        return entries[index + 1]
    }
}
