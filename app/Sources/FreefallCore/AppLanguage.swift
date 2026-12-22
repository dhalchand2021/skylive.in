import Foundation

/// The interface languages Freefall ships translations for.
///
/// Each `code` is the name of a `<code>.lproj/Localizable.strings` folder in
/// the app bundle (and an `AppleLanguages` value). English is the source
/// language: a key missing from another language falls back to its English
/// text, so a partial translation degrades cleanly.
///
/// First launch follows the Mac's language list (`Locale.preferredLanguages`);
/// once the user picks a language in Settings, that choice is stored in
/// `appLanguage` and applied through `AppleLanguages` on the next launch.
public enum AppLanguage {
    public struct Option: Equatable, Sendable {
        /// `.lproj` folder name and `AppleLanguages` value.
        public let code: String
        /// Native name, shown in the Settings picker.
        public let name: String
        /// English name, for logs and tests.
        public let english: String

        public init(code: String, name: String, english: String) {
            self.code = code
            self.name = name
            self.english = english
        }
    }

    /// Used when neither a stored choice nor a preferred language matches.
    public static let fallback = "en"

    /// Every shipped language, in the order the Settings picker lists them.
    public static let all: [Option] = [
        .init(code: "en", name: "English", english: "English"),
        .init(code: "zh-Hans", name: "简体中文", english: "Simplified Chinese"),
        .init(code: "zh-Hant", name: "繁體中文", english: "Traditional Chinese"),
        .init(code: "ja", name: "日本語", english: "Japanese"),
        .init(code: "ko", name: "한국어", english: "Korean"),
        .init(code: "es", name: "Español", english: "Spanish"),
        .init(code: "fr", name: "Français", english: "French"),
        .init(code: "de", name: "Deutsch", english: "German"),
        .init(code: "pt", name: "Português", english: "Portuguese"),
        .init(code: "it", name: "Italiano", english: "Italian"),
        .init(code: "ru", name: "Русский", english: "Russian"),
        .init(code: "ar", name: "العربية", english: "Arabic"),
        .init(code: "hi", name: "हिन्दी", english: "Hindi"),
    ]

    /// UserDefaults key holding the chosen code ("" / absent = follow the Mac).
    public static let defaultsKey = "appLanguage"
    /// The Foundation key that picks which `.lproj` `Bundle.main` loads.
    public static let appleLanguagesKey = "AppleLanguages"

    public static func option(for code: String) -> Option? {
        all.first { $0.code == code }
    }

    public static func name(for code: String) -> String {
        option(for: code)?.name ?? (option(for: fallback)?.name ?? "English")
    }

    /// The language the user picked, or "" to follow the Mac. An unknown
    /// stored value counts as "".
    public static func storedCode(in defaults: UserDefaults = .standard) -> String {
        let raw = defaults.string(forKey: defaultsKey) ?? ""
        return option(for: raw) != nil ? raw : ""
    }

    /// Maps a system language tag ("zh-Hans-CN", "zh_TW", "pt-BR", "fr-FR",
    /// "en_US.UTF-8") to a shipped code, or nil when Freefall has no
    /// translation for it.
    public static func normalize(_ tag: String) -> String? {
        let trimmed = tag.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let bare = trimmed.split(whereSeparator: { $0 == "." || $0 == "@" }).first.map(String.init) ?? ""
        let t = bare.replacingOccurrences(of: "_", with: "-")
        guard !t.isEmpty, t != "c", t != "posix" else { return nil }
        if t.hasPrefix("zh") {
            if t.contains("hant") || t.hasPrefix("zh-tw") || t.hasPrefix("zh-hk") || t.hasPrefix("zh-mo") {
                return "zh-Hant"
            }
            return "zh-Hans"
        }
        let base = t.split(separator: "-").first.map(String.init) ?? ""
        switch base {
        case "en", "ja", "ko", "es", "fr", "de", "pt", "it", "ru", "ar", "hi":
            return base
        default:
            return nil
        }
    }

    /// The language the UI shows: an explicit choice, else the first shipped
    /// language in `preferred` (the Mac's language list), else English.
    public static func resolved(stored: String, preferred: [String]) -> String {
        if let chosen = option(for: stored) { return chosen.code }
        for tag in preferred {
            if let code = normalize(tag) { return code }
        }
        return fallback
    }

    /// The language the UI shows right now, from the stored choice and the
    /// process's preferred languages.
    public static func current(in defaults: UserDefaults = .standard) -> String {
        resolved(stored: storedCode(in: defaults), preferred: Locale.preferredLanguages)
    }

    /// Applies the stored choice before anything reads a localized string
    /// (call first thing at launch). With no choice, any override is cleared
    /// so macOS picks from the Mac's language list.
    public static func bootstrap(defaults: UserDefaults = .standard) {
        let stored = storedCode(in: defaults)
        if stored.isEmpty {
            defaults.removeObject(forKey: appleLanguagesKey)
        } else {
            defaults.set([stored], forKey: appleLanguagesKey)
        }
    }

    /// Saves the user's choice ("" = follow the Mac) and points
    /// `AppleLanguages` at it so the next launch loads that `.lproj`.
    public static func store(_ code: String, in defaults: UserDefaults = .standard) {
        let valid = option(for: code) != nil ? code : ""
        if valid.isEmpty {
            defaults.removeObject(forKey: defaultsKey)
            defaults.removeObject(forKey: appleLanguagesKey)
        } else {
            defaults.set(valid, forKey: defaultsKey)
            defaults.set([valid], forKey: appleLanguagesKey)
        }
    }
}