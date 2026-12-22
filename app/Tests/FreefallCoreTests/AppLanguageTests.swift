import Foundation
import Testing
@testable import FreefallCore

@Suite struct AppLanguageTests {
    /// A throwaway suite plus the value stored in its own domain (a plain
    /// `UserDefaults.stringArray` would also see the system's AppleLanguages).
    static func scratch(_ name: String) -> (defaults: UserDefaults, suite: String) {
        let suite = "freefall.tests.lang.\(name).\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        return (d, suite)
    }

    static func stored(_ d: UserDefaults, _ suite: String, _ key: String) -> Any? {
        d.persistentDomain(forName: suite)?[key]
    }

    @Test func everyShippedLanguageHasACodeAndAName() {
        #expect(AppLanguage.all.first?.code == "en")
        #expect(AppLanguage.all.contains { $0.code == "zh-Hans" })
        #expect(AppLanguage.all.contains { $0.code == "zh-Hant" })
        #expect(Set(AppLanguage.all.map(\.code)).count == AppLanguage.all.count)
        #expect(AppLanguage.all.allSatisfy { !$0.name.isEmpty && !$0.english.isEmpty })
        #expect(AppLanguage.option(for: "xx") == nil)
    }

    @Test func translatedListsKeepEveryName() throws {
        let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent()
        for language in AppLanguage.all where language.code != "en" {
            let url = app.appendingPathComponent("Resources/locales/\(language.code).lproj")
            let bundle = try #require(Bundle(url: url))
            let word = bundle.localizedString(forKey: "l10n.list.and", value: nil, table: nil)
            let names = ["OpenRouter", "Google", "OpenAI"]
            for group in [Array(names.prefix(2)), names] {
                let list = L10n.join(group, in: bundle)
                #expect(group.allSatisfy { list.contains($0) })
                #expect(list.contains(word) && !list.contains("l10n.list."))
            }
        }
    }

    @Test func systemTagsMapToShippedLanguages() {
        #expect(AppLanguage.normalize("zh-Hans-CN") == "zh-Hans")
        #expect(AppLanguage.normalize("zh_CN") == "zh-Hans")
        #expect(AppLanguage.normalize("zh-CN") == "zh-Hans")
        #expect(AppLanguage.normalize("zh-SG") == "zh-Hans")
        #expect(AppLanguage.normalize("zh-Hant-TW") == "zh-Hant")
        #expect(AppLanguage.normalize("zh_TW") == "zh-Hant")
        #expect(AppLanguage.normalize("zh-HK") == "zh-Hant")
        #expect(AppLanguage.normalize("zh-MO") == "zh-Hant")
        #expect(AppLanguage.normalize("ja-JP") == "ja")
        #expect(AppLanguage.normalize("ko_KR") == "ko")
        #expect(AppLanguage.normalize("es-MX") == "es")
        #expect(AppLanguage.normalize("fr-CA") == "fr")
        #expect(AppLanguage.normalize("de-AT") == "de")
        #expect(AppLanguage.normalize("pt_BR") == "pt")
        #expect(AppLanguage.normalize("pt-PT") == "pt")
        #expect(AppLanguage.normalize("it-IT") == "it")
        #expect(AppLanguage.normalize("ru-RU") == "ru")
        #expect(AppLanguage.normalize("ar-SA") == "ar")
        #expect(AppLanguage.normalize("hi-IN") == "hi")
        #expect(AppLanguage.normalize("en_US.UTF-8") == "en")
        #expect(AppLanguage.normalize("fr_FR@euro") == "fr")
        // Not shipped, or no locale at all: nil, so the caller falls back.
        #expect(AppLanguage.normalize("th-TH") == nil)
        #expect(AppLanguage.normalize("nl_NL") == nil)
        #expect(AppLanguage.normalize("C") == nil)
        #expect(AppLanguage.normalize("POSIX") == nil)
        #expect(AppLanguage.normalize("") == nil)
    }

    @Test func firstLaunchFollowsTheSystemLanguageList() {
        #expect(AppLanguage.resolved(stored: "", preferred: ["zh-Hans-CN", "en-US"]) == "zh-Hans")
        #expect(AppLanguage.resolved(stored: "", preferred: ["fr-FR"]) == "fr")
        #expect(AppLanguage.resolved(stored: "", preferred: ["th-TH", "ja-JP"]) == "ja")
        // Nothing shipped in the Mac's list: English.
        #expect(AppLanguage.resolved(stored: "", preferred: ["th-TH", "vi-VN"]) == "en")
        #expect(AppLanguage.resolved(stored: "", preferred: []) == "en")
    }

    @Test func anExplicitChoiceWinsOverTheSystem() {
        #expect(AppLanguage.resolved(stored: "ja", preferred: ["zh-Hans-CN"]) == "ja")
        #expect(AppLanguage.resolved(stored: "zh-Hant", preferred: ["en-US"]) == "zh-Hant")
        // An unknown stored code counts as no choice.
        #expect(AppLanguage.resolved(stored: "xx", preferred: ["de-DE"]) == "de")
    }

    @Test func storingAChoiceOverridesAppleLanguagesAndSystemDefaultClearsIt() {
        let (d, suite) = Self.scratch("store")
        AppLanguage.store("zh-Hans", in: d)
        #expect(Self.stored(d, suite, AppLanguage.defaultsKey) as? String == "zh-Hans")
        #expect(Self.stored(d, suite, AppLanguage.appleLanguagesKey) as? [String] == ["zh-Hans"])
        #expect(AppLanguage.storedCode(in: d) == "zh-Hans")

        // The next launch applies it before any string is read.
        AppLanguage.bootstrap(defaults: d)
        #expect(Self.stored(d, suite, AppLanguage.appleLanguagesKey) as? [String] == ["zh-Hans"])

        // Back to the system: both the choice and the override go.
        AppLanguage.store("", in: d)
        #expect(Self.stored(d, suite, AppLanguage.defaultsKey) == nil)
        #expect(Self.stored(d, suite, AppLanguage.appleLanguagesKey) == nil)
        AppLanguage.bootstrap(defaults: d)
        #expect(Self.stored(d, suite, AppLanguage.appleLanguagesKey) == nil)
        #expect(AppLanguage.storedCode(in: d) == "")
    }

    @Test func unknownCodesAreStoredAsSystemDefault() {
        let (d, suite) = Self.scratch("invalid")
        AppLanguage.store("tlh", in: d)  // Klingon is not shipped
        #expect(AppLanguage.storedCode(in: d) == "")
        #expect(Self.stored(d, suite, AppLanguage.appleLanguagesKey) == nil)
    }
}