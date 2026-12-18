import Foundation

/// Saved routines the user owns locally. Kept in `~/.freefall/routines.json`
/// (folder 0700, file 0600) and sent to the brain only for this session
/// (`routines.set`, PROTOCOL.md). The brain never reads another client's file.
public final class RoutineStore {
    public struct Contents: Codable, Equatable, Sendable {
        public var version = 1
        public var routines: [NamedRoutine] = []
        public init() {}
        public init(routines: [NamedRoutine]) { self.routines = routines }
    }

    public static let maxRoutines = 32
    public static let maxNameChars = 80
    public static let maxSteps = 40
    public static let maxRequestChars = 512
    public static let maxTargetChars = 256
    public static let maxLabelChars = 200

    public let directory: URL
    public var url: URL { directory.appendingPathComponent("routines.json") }
    public private(set) var contents = Contents()

    public init(directory: URL = MemoryStore.defaultDirectory) {
        self.directory = directory
        contents = load()
    }

    public func load() -> Contents {
        guard let d = try? Data(contentsOf: url), let decoded = try? JSONDecoder().decode(Contents.self, from: d) else {
            return Contents()
        }
        var seen = Set<String>()
        var kept: [NamedRoutine] = []
        for r in decoded.routines {
            let name = Self.cleanName(r.name) ?? ""
            guard !name.isEmpty, name == r.name, seen.insert(Self.key(name)).inserted, Self.valid(r.plan) else { continue }
            kept.append(NamedRoutine(name: name, plan: r.plan))
            if kept.count == Self.maxRoutines { break }
        }
        return Contents(routines: kept)
    }

    /// Add a named routine after checking the name and plan. Throws a
    /// `RoutineStoreError` with a user-facing message when refused.
    @discardableResult
    public func add(name: String, plan: RoutinePlan) throws -> NamedRoutine {
        guard let clean = Self.cleanName(name) else { throw RoutineStoreError.invalidName(Self.nameProblem(name) ?? "Enter a name for this routine.") }
        guard Self.valid(plan) else { throw RoutineStoreError.invalidPlan }
        if contents.routines.count >= Self.maxRoutines { throw RoutineStoreError.full }
        let k = Self.key(clean)
        if contents.routines.contains(where: { Self.key($0.name) == k }) { throw RoutineStoreError.duplicateName }
        let routine = NamedRoutine(name: clean, plan: plan)
        contents.routines.append(routine)
        try save()
        return routine
    }

    public func remove(name: String) throws {
        let k = Self.key(name)
        let before = contents.routines.count
        contents.routines.removeAll { Self.key($0.name) == k }
        if contents.routines.count != before { try save() }
    }

    public func clear() throws {
        contents = Contents()
        if FileManager.default.fileExists(atPath: url.path) { try FileManager.default.removeItem(at: url) }
    }

    /// Write with 0600 in a 0700 folder; refuses a folder another user owns or can write.
    public func save() throws {
        let fm = FileManager.default
        if !fm.fileExists(atPath: directory.path) {
            try fm.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
        let attrs = try fm.attributesOfItem(atPath: directory.path)
        let owner = (attrs[.ownerAccountID] as? NSNumber)?.uint32Value
        let mode = (attrs[.posixPermissions] as? NSNumber)?.intValue ?? 0
        guard owner == getuid(), mode & 0o022 == 0 else { throw RoutineStoreError.folderNotPrivate }
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try enc.encode(contents)
        let tmp = directory.appendingPathComponent(".routines.json.tmp")
        try? fm.removeItem(at: tmp)
        guard fm.createFile(atPath: tmp.path, contents: data, attributes: [.posixPermissions: 0o600]) else {
            throw RoutineStoreError.writeFailed
        }
        if fm.fileExists(atPath: url.path) {
            _ = try fm.replaceItemAt(url, withItemAt: tmp)
        } else {
            try fm.moveItem(at: tmp, to: url)
        }
        try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }

    /// What the user can call the routine, e.g. the finished task's title,
    /// trimmed to the wire limit. Empty when there is no usable name.
    public func suggestedName(for plan: RoutinePlan, title: String = "") -> String {
        func clean(_ raw: String) -> String? {
            guard !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
            return Self.cleanName(String(raw.trimmingCharacters(in: .whitespacesAndNewlines).prefix(Self.maxNameChars)))
        }
        let candidates = [clean(title), clean(plan.request), "Routine"].compactMap { $0 }
        for candidate in candidates where !candidate.isEmpty {
            var base = String(candidate.prefix(Self.maxNameChars))
            while !base.isEmpty && Self.key(base).isEmpty { base.removeLast() }
            if !contents.routines.contains(where: { Self.key($0.name) == Self.key(base) }) { return base }
            for n in 2...99 {
                let suffix = " \(n)"
                let room = Self.maxNameChars - suffix.count
                let named = String(base.prefix(room)) + suffix
                if !contents.routines.contains(where: { Self.key($0.name) == Self.key(named) }) { return named }
            }
        }
        return ""
    }

    /// Whether a plan from the brain is already saved unchanged.
    public func contains(plan: RoutinePlan) -> Bool {
        contents.routines.contains { $0.plan == plan }
    }

    static func key(_ name: String) -> String {
        name.split(whereSeparator: \.isWhitespace).joined(separator: " ").lowercased()
    }

    static func cleanName(_ name: String) -> String? {
        let t = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, t.unicodeScalars.count <= maxNameChars, printable(t), !key(t).isEmpty else { return nil }
        return t
    }

    static func nameProblem(_ name: String) -> String? {
        let t = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { return "Enter a name for this routine." }
        if t.unicodeScalars.count > maxNameChars { return "A routine name can be at most \(maxNameChars) characters." }
        if !printable(t) { return "The name has characters a routine cannot use." }
        return nil
    }

    static func printable(_ text: String) -> Bool {
        text.unicodeScalars.allSatisfy { s in
            switch s.properties.generalCategory {
            case .control, .format, .lineSeparator, .paragraphSeparator, .surrogate, .privateUse, .unassigned:
                return false
            default:
                return true
            }
        }
    }

    static func valid(_ plan: RoutinePlan) -> Bool {
        guard printable(plan.request), printable(plan.target),
              !plan.request.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              plan.request.unicodeScalars.count <= maxRequestChars,
              !plan.target.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              plan.target.unicodeScalars.count <= maxTargetChars,
              1...maxSteps ~= plan.steps.count else { return false }
        return plan.steps.allSatisfy { valid($0) }
    }

    static func valid(_ step: RoutineStep) -> Bool {
        switch step.action {
        case "plan":
            return step.role == nil && step.label == nil && step.word == nil
        case "press", "focus":
            return step.word == nil && hasLabel(step)
        case "type":
            guard let w = step.word, 1...maxRequestChars ~= w, hasLabel(step) else { return false }
            return true
        default:
            return false
        }
    }

    static func hasLabel(_ step: RoutineStep) -> Bool {
        guard let role = step.role, let label = step.label,
              !role.isEmpty, role.unicodeScalars.count <= 64, printable(role),
              !label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              label.unicodeScalars.count <= maxLabelChars, printable(label) else { return false }
        return true
    }
}

public enum RoutineStoreError: Error, Equatable {
    case invalidName(String), duplicateName, full, invalidPlan, folderNotPrivate, writeFailed

    public var message: String {
        switch self {
        case .invalidName(let why): return why
        case .duplicateName: return "A routine with that name already exists."
        case .full: return "You can save at most \(RoutineStore.maxRoutines) routines."
        case .invalidPlan: return "This routine is not one Freefall can replay."
        case .folderNotPrivate: return "The routines folder is not private to you, so it was not saved."
        case .writeFailed: return "The routine could not be saved."
        }
    }

    public static func message(for error: Error) -> String {
        (error as? RoutineStoreError)?.message ?? "The routine could not be saved."
    }
}

extension RoutinePlan {
    /// One plain-words line describing each saved step, for review before and after saving.
    public var stepsSummary: [String] {
        steps.map { step in
            switch step.action {
            case "plan":
                return "Let the planner finish the remaining steps"
            case "type":
                let word = step.word.map { "word \($0)" } ?? "a word"
                return "Type \(word) in \u{201C}\(step.label ?? "")\u{201D}"
            case "press":
                return "Press \u{201C}\(step.label ?? "")\u{201D}"
            case "focus":
                return "Focus \u{201C}\(step.label ?? "")\u{201D}"
            default:
                return "\(step.action) \u{201C}\(step.label ?? "")\u{201D}"
            }
        }
    }
}
