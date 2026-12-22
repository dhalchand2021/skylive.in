import Foundation

/// The app's interface strings.
///
/// SwiftUI's `Text("…")` / `Button("…")` look up their literal in
/// `Localizable.strings` on their own; strings that flow through Swift code
/// (models, notices, status lines) come here. The key is the English source
/// text, which is also the fallback when a translation is missing, so tests
/// and untranslated languages keep the exact English wording.
public enum L10n {
    /// The translation of `key` for the language the bundle loaded
    /// (`AppLanguage.bootstrap()` picked it), else `key` itself.
    public static func t(_ key: String) -> String {
        Bundle.main.localizedString(forKey: key, value: key, table: nil)
    }

    /// A translation with printf-style arguments, e.g. `L10n.f("%d notes", n)`.
    public static func f(_ key: String, _ args: CVarArg...) -> String {
        String(format: t(key), arguments: args)
    }

    /// Catalogs contain punctuation and conjunctions, not format strings.
    /// English has no catalog, so these symbolic keys need explicit defaults.
    static func listSeparator(in bundle: Bundle = .main) -> String {
        let comma = bundle.localizedString(forKey: "l10n.list.separator", value: ",", table: nil)
        return comma == "、" ? comma : comma + " "
    }

    public static func join(_ names: [String]) -> String { join(names, in: .main) }

    static func join(_ names: [String], in bundle: Bundle) -> String {
        guard let last = names.last else { return "" }
        if names.count == 1 { return last }
        let separator = listSeparator(in: bundle)
        let head = names.dropLast().joined(separator: separator)
        let word = bundle.localizedString(forKey: "l10n.list.and", value: "and", table: nil)
        switch separator {
        case "、": return head + word + last  // Chinese and Japanese
        case "، ": return head + " " + word + last  // Arabic
        default: return head + " " + word + " " + last
        }
    }

    /// One of two wordings by count, for languages that inflect the noun
    /// ("1 step" / "2 steps"). Keys are the English singular and plural.
    public static func plural(_ count: Int, _ singular: String, _ plural: String) -> String {
        count == 1 ? t(singular) : t(plural)
    }
}
