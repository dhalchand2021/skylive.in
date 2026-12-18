import Foundation

/// UI language preference for the macOS app.
///
/// `.system` follows macOS's `Locale.preferredLanguages` and falls back to
/// English when a preferred language is not yet translated. Adding a new
/// language takes one enum case here plus a matching `<id>.lproj/Localizable.strings`
/// (and optional `InfoPlist.strings`) under `app/Resources/Localizations/`.
public enum AppLanguage: String, CaseIterable, Identifiable, Codable, Sendable {
    case system = "system"
    case english = "en"
    case simplifiedChinese = "zh-Hans"

    public var id: String { rawValue }

    /// Concrete languages with shipped string catalogs (excludes `.system`).
    public static let concrete: [AppLanguage] = [.english, .simplifiedChinese]

    /// Label shown in Settings > General > Language. Concrete languages use
    /// their native endonym so a user can always recognize their own language.
    public func displayName(in language: AppLanguage? = nil) -> String {
        switch self {
        case .system: return L10n.t("language.system", language: language)
        case .english: return "English"
        case .simplifiedChinese: return "简体中文"
        }
    }

    /// BCP-47 identifier for concrete languages; nil for `.system`.
    public var localeIdentifier: String? {
        switch self {
        case .system: return nil
        case .english: return "en"
        case .simplifiedChinese: return "zh-Hans"
        }
    }

    /// Resolves `.system` against a prioritized list of BCP-47 tags
    /// (typically `Locale.preferredLanguages`), defaulting to `.english`.
    public func resolved(preferredLanguages: [String] = Locale.preferredLanguages) -> AppLanguage {
        guard self == .system else { return self }
        for raw in preferredLanguages {
            let tag = raw.lowercased().replacingOccurrences(of: "_", with: "-")
            if tag == "zh-hans" || tag.hasPrefix("zh-hans-") || tag == "zh-cn" || tag == "zh-sg" || tag == "zh" {
                return .simplifiedChinese
            }
            if tag == "en" || tag.hasPrefix("en-") {
                return .english
            }
        }
        return .english
    }
}

/// Pure-Foundation localization lookup backed by standard Apple `.lproj/Localizable.strings`
/// catalogs. Builds with Command Line Tools only (no Xcode required), avoids SwiftPM
/// top-level `.bundle` codesign failures, and supports live language switching.
///
/// Global state defaults to `.english` so parallel unit tests stay deterministic
/// regardless of the host Mac's locale; `FreefallApp` binds it to the user's
/// `AppLanguage` preference (default `.system`) at launch.
public enum L10n {
    public static let didChangeNotification = Notification.Name("ai.freefall.languageDidChange")

    private final class State: @unchecked Sendable {
        let lock = NSLock()
        var preference: AppLanguage = .english
        var resolved: AppLanguage = .english
        var catalogs: [AppLanguage: [String: String]] = L10n.loadDefaultCatalogs()
    }

    private static let state = State()

    /// User preference currently bound to global lookup.
    public static var language: AppLanguage {
        state.lock.lock()
        defer { state.lock.unlock() }
        return state.preference
    }

    /// Concrete language currently active for global lookup.
    public static var resolvedLanguage: AppLanguage {
        state.lock.lock()
        defer { state.lock.unlock() }
        return state.resolved
    }

    /// Sets the global UI language and posts `didChangeNotification` when the
    /// resolved language or preference changes.
    public static func setLanguage(_ preference: AppLanguage, preferredLanguages: [String] = Locale.preferredLanguages) {
        let resolved = preference.resolved(preferredLanguages: preferredLanguages)
        let changed: Bool = {
            state.lock.lock()
            defer { state.lock.unlock() }
            let diff = state.preference != preference || state.resolved != resolved
            state.preference = preference
            state.resolved = resolved
            return diff
        }()
        if changed {
            if Thread.isMainThread {
                NotificationCenter.default.post(name: didChangeNotification, object: nil)
            } else {
                DispatchQueue.main.async {
                    NotificationCenter.default.post(name: didChangeNotification, object: nil)
                }
            }
        }
    }

    /// Returns the loaded key-value catalog for a concrete language.
    public static func catalog(for language: AppLanguage) -> [String: String] {
        let target = language.resolved()
        state.lock.lock()
        defer { state.lock.unlock() }
        return state.catalogs[target] ?? [:]
    }

    /// Translates `key` in `language` (defaults to the active global language),
    /// falling back to English and then `fallback ?? key`.
    public static func t(_ key: String, language: AppLanguage? = nil, fallback: String? = nil) -> String {
        let target: AppLanguage
        let tables: [AppLanguage: [String: String]]
        state.lock.lock()
        target = (language ?? state.resolved).resolved()
        tables = state.catalogs
        state.lock.unlock()

        if let value = tables[target]?[key], !value.isEmpty { return value }
        if target != .english, let en = tables[.english]?[key], !en.isEmpty { return en }
        return fallback ?? key
    }

    /// Formats a localized template string using the target language's locale.
    public static func f(_ key: String, language: AppLanguage? = nil, _ args: CVarArg...) -> String {
        let target = (language ?? resolvedLanguage).resolved()
        let template = t(key, language: target)
        let locale = Locale(identifier: target.localeIdentifier ?? "en")
        return String(format: template, locale: locale, arguments: args)
    }

    /// Candidate directories that may contain `<lang>.lproj/Localizable.strings`:
    /// 1. Inside `Freefall.app/Contents/Resources/` (`bundle.sh` copies them there);
    /// 2. In the repo's `app/Resources/Localizations/` next to the built bundle;
    /// 3. Relative to this source file during `swift test` / `swift run`.
    public static func catalogDirectories(
        resources: URL? = Bundle.main.resourceURL,
        bundlePath: String = Bundle.main.bundlePath,
        sourceFile: String = #filePath
    ) -> [URL] {
        var dirs: [URL] = []
        if let resources {
            dirs.append(resources)
            dirs.append(resources.appendingPathComponent("Localizations", isDirectory: true))
        }
        let root = BrainLaunch.rootNextTo(bundlePath: bundlePath)
        dirs.append(URL(fileURLWithPath: root).appendingPathComponent("app/Resources/Localizations", isDirectory: true))
        let fromSource = URL(fileURLWithPath: sourceFile)
            .deletingLastPathComponent()  // FreefallCore
            .deletingLastPathComponent()  // Sources
            .deletingLastPathComponent()  // app
            .appendingPathComponent("Resources/Localizations", isDirectory: true)
        dirs.append(fromSource)
        return dirs
    }

    /// Parses one `.strings` file using Foundation's native property list parser.
    public static func parseStrings(at url: URL) -> [String: String]? {
        guard let dict = NSDictionary(contentsOf: url) as? [String: String] else { return nil }
        return dict
    }

    /// Loads catalogs for every concrete `AppLanguage` from the first matching
    /// directory in `directories`.
    public static func loadCatalogs(from directories: [URL]) -> [AppLanguage: [String: String]] {
        var out: [AppLanguage: [String: String]] = [:]
        for lang in AppLanguage.concrete {
            guard let id = lang.localeIdentifier else { continue }
            for dir in directories {
                let url = dir.appendingPathComponent("\(id).lproj/Localizable.strings")
                if let parsed = parseStrings(at: url) {
                    out[lang] = parsed
                    break
                }
            }
        }
        return out
    }

    private static func loadDefaultCatalogs() -> [AppLanguage: [String: String]] {
        loadCatalogs(from: catalogDirectories())
    }
}
