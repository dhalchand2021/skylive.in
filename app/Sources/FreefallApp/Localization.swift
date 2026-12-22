import Foundation

/// The language Freefall shows its own screens in.
///
/// This is not `AppState.voiceLanguage`: that one is the language you speak
/// to the model (speech to text), kept per request. This one only changes the
/// app's chrome. English is the source language; the key of every entry is the
/// English text, so the untranslated app reads exactly as before.
enum InterfaceLanguage: String, CaseIterable, Identifiable {
    case english = "en"
    case simplifiedChinese = "zh-CN"

    var id: String { rawValue }

    /// A language names itself in the picker.
    var title: String {
        switch self {
        case .english: return "English"
        case .simplifiedChinese: return "简体中文"
        }
    }

    /// Locale used for dates, times and (where the system localizes it) numbers.
    var locale: Locale {
        Locale(identifier: self == .simplifiedChinese ? "zh-Hans" : "en")
    }
}

extension Notification.Name {
    /// Posted after the interface language changed (Settings > General).
    static let freefallInterfaceLanguageChanged = Notification.Name("FreefallInterfaceLanguageChanged")
}

/// Small hand-written string table for the app's own chrome.
///
/// English is the source language and the key: `t("Settings")` is "Settings"
/// in English, the Chinese entry in 简体中文. A missing Chinese entry falls
/// back to English, so a gap never shows a raw key or an empty label.
///
/// `f` is `String(format:)` over a localized template, for strings that carry
/// values: `f("%d s", n)`. The English template is the key, so it also has to
/// be valid `String(format:)` syntax.
enum L10n {
    /// Set by `AppState` when it loads or the language picker changes.
    static var language: InterfaceLanguage = .english

    static var chinese: [String: String] { ChineseStrings.entries }

    static func t(_ key: String) -> String {
        t(key, language: language)
    }

    static func t(_ key: String, language: InterfaceLanguage) -> String {
        guard language == .simplifiedChinese else { return key }
        if let exact = chinese[key] { return exact }
        return composed(key) ?? key
    }

    /// A few Core sentences are put together from a reason, a provider name
    /// and a suffix (the Demo-model offer, a saved key, a ChatGPT plan). They
    /// are translated piecewise so the whole sentence does not need a key for
    /// every provider.
    private static func composed(_ key: String) -> String? {
        let signedIn = " You are signed in to ChatGPT in the Codex CLI, so Freefall can use that plan with no API key."
        let paste = " Paste it in Settings > Models, or pick another model."
        for (english, target) in [(signedIn, " 你已在 Codex CLI 登录 ChatGPT，因此 Freefall 无需 API 密钥即可使用该方案。"),
                                   (paste, " 请在「设置」>「模型」中粘贴，或选择其他模型。")]
        where key.hasSuffix(english) && key.count > english.count {
            let base = String(key.dropLast(english.count))
            if let translated = composed(base) ?? chinese[base] { return translated + target }
        }
        let saved = " key is already saved."
        if key.hasSuffix(saved), let your = key.range(of: " Your ") {
            let name = String(key[your.upperBound..<key.index(key.endIndex, offsetBy: -saved.count)])
            let base = String(key[..<your.lowerBound])
            if let translated = composed(base) ?? chinese[base] { return translated + " 你的 \(name) 密钥已保存。" }
        }
        let needs = " needs a key before it can work."
        if let range = key.range(of: needs) {
            let name = String(key[..<range.lowerBound])
            return "\(name) 需要密钥才能工作。"
        }
        if key.hasPrefix("Use "), key.count > 4 { return "使用 " + key.dropFirst(4) }
        return nil
    }

    static func f(_ format: String, _ args: CVarArg...) -> String {
        String(format: t(format), arguments: args)
    }
}
