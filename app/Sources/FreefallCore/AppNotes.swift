import Foundation

/// Per-app notes (public issue #143): instructions the model follows in one
/// app only. The brain keeps them (its `notes` command, src/freefall/app_notes.py);
/// Settings > Privacy lists, adds and removes them through that command with `--json`.
public enum AppNotes {
    /// What `notes --json` prints: the outcome, the app name the notes are
    /// stored under, every app's notes, and whether notes are sent at all.
    public struct Answer: Decodable, Equatable, Sendable {
        public var ok: Bool
        public var error: String?
        public var app: String?
        public var apps: [String: [String]]
        /// Notes for every app (#2620), in the order the model sees them.
        /// Absent from an older brain's answer: none.
        public var everywhere: [String]
        public var enabled: Bool

        public init(ok: Bool, error: String?, app: String?, apps: [String: [String]], everywhere: [String] = [],
                    enabled: Bool) {
            self.ok = ok
            self.error = error
            self.app = app
            self.apps = apps
            self.everywhere = everywhere
            self.enabled = enabled
        }

        private enum CodingKeys: String, CodingKey { case ok, error, app, apps, everywhere, enabled }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            ok = try c.decode(Bool.self, forKey: .ok)
            error = try c.decodeIfPresent(String.self, forKey: .error)
            app = try c.decodeIfPresent(String.self, forKey: .app)
            apps = try c.decode([String: [String]].self, forKey: .apps)
            everywhere = try c.decodeIfPresent([String].self, forKey: .everywhere) ?? []
            enabled = try c.decode(Bool.self, forKey: .enabled)
        }

        /// App names in the order Settings shows them.
        public var appNames: [String] {
            apps.keys.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        }
    }

    /// The last JSON line of the tool's output (anything printed before it,
    /// such as a warning, is skipped), or nil.
    public static func parse(_ output: Data) -> Answer? {
        let lines = String(decoding: output, as: UTF8.self).split(separator: "\n")
        guard let last = lines.last(where: { $0.hasPrefix("{") }) else { return nil }
        return try? JSONDecoder().decode(Answer.self, from: Data(last.utf8))
    }

    public static let module = ["-m", "freefall.cli", "notes", "--json"]
    public static var listArguments: [String] { module + ["list"] }
    // "--" ends the options: an app name or note that starts with "-" is
    // still read as the app or the note, never as an option.
    public static func addArguments(app: String, note: String) -> [String] { module + ["add", "--", app, note] }
    public static func removeArguments(app: String) -> [String] { module + ["remove", "--", app] }
    public static func addEverywhereArguments(note: String) -> [String] { module + ["add", "--everywhere", "--", note] }
    /// `number` counts from 1, as Settings lists the notes.
    public static func removeEverywhereArguments(number: Int) -> [String] {
        module + ["remove", "--everywhere", String(number)]
    }

    /// Ready-made starts for a note for every app: tapping one fills the
    /// field, never saves it, so the user finishes it in their own words.
    public static let everywhereSuggestions = [
        "My default browser is ",
        "Answer me in ",
        "I have more than one display; ",
        "Prefer keyboard shortcuts over clicking",
    ]

    /// The apps Settings offers: the names of the running apps exactly as
    /// macOS reports them, which is also the name the client reports as the
    /// front app, so a note matches. They are localized ("Courrier" for Mail
    /// on a French Mac); nothing here is a hard-coded English name. Regular
    /// apps only (no agents or helpers), Freefall itself left out, each name
    /// once, sorted.
    public static func choices(running: [(name: String?, regular: Bool)], own: String?) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for app in running where app.regular {
            guard let name = app.name?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty,
                  name != own, seen.insert(name.lowercased()).inserted else { continue }
            out.append(name)
        }
        return out.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }
}
