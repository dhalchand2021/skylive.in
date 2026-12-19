@testable import FreefallCore
import Testing

@Test func interfaceLanguageFollowsSupportedSystemPreferences() {
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["zh-Hans-CN", "en-US"]) == .simplifiedChinese)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["zh_CN"]) == .simplifiedChinese)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["zh-Hans-HK"]) == .simplifiedChinese)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["zh-Hant-TW", "en-US"]) == .english)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["fr-FR", "zh-Hans"]) == .simplifiedChinese)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["en-US", "zh-Hans"]) == .english)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: ["ja-JP"]) == .english)
    #expect(InterfaceLanguage.system.resolved(preferredLanguages: []) == .english)
}

@Test func manualInterfaceLanguageOverridesSystem() {
    #expect(InterfaceLanguage.english.resolved(preferredLanguages: ["zh-Hans"]) == .english)
    #expect(InterfaceLanguage.simplifiedChinese.resolved(preferredLanguages: ["en-US"]) == .simplifiedChinese)
    #expect(InterfaceLanguage(rawValue: "zh-Hans") == .simplifiedChinese)
    #expect(InterfaceLanguage(rawValue: "system") == .system)
}

@Test func catalogTranslatesAndFallsBackToEnglish() {
    #expect(L10n.text("Settings", language: .simplifiedChinese) == "设置")
    #expect(L10n.text("Ask Freefall to do something", language: .simplifiedChinese) == "告诉 Freefall 你想做什么")
    #expect(L10n.text("Settings", language: .english) == "Settings")
    #expect(L10n.text("Untranslated string", language: .simplifiedChinese) == "Untranslated string")
}

@Test func localizedFormatsPreserveValuesAndPermitReordering() {
    let key = "Private: sending only %1$@ to %2$@%3$@"
    #expect(L10n.format(key, language: .english, "Safari", "OpenAI", "") == "Private: sending only Safari to OpenAI")
    #expect(L10n.format(key, language: .simplifiedChinese, "Safari", "OpenAI", "") == "隐私模式：仅向 OpenAI 发送 Safari")
    #expect(L10n.format("Downloading %1$@%%", language: .simplifiedChinese, "95") == "正在下载 95%")
}

@Test func chineseResourceLookupPrefersCanonicalSpelling() {
    var lookups: [String] = []
    let path = L10n.simplifiedChineseResourcePath { name in
        lookups.append(name)
        return "/resources/\(name).lproj"
    }
    #expect(path == "/resources/zh-Hans.lproj")
    #expect(lookups == ["zh-Hans"])
}

@Test func chineseResourceLookupAcceptsLowercaseOnCaseSensitiveFilesystems() {
    var lookups: [String] = []
    let path = L10n.simplifiedChineseResourcePath { name in
        lookups.append(name)
        return name == "zh-hans" ? "/resources/zh-hans.lproj" : nil
    }
    #expect(path == "/resources/zh-hans.lproj")
    #expect(lookups == ["zh-Hans", "zh-hans"])
    #expect(L10n.simplifiedChineseResourcePath { _ in nil } == nil)
}
