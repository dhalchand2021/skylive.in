import Foundation
import Testing
@testable import FreefallApp

/// The interface language is the app's own chrome only: it never touches
/// `voiceLanguage`, the language spoken to the model.
@Suite("Interface language")
struct LocalizationTests {
    @Test func simplifiedChineseIsNamedInItself() {
        #expect(InterfaceLanguage.english.rawValue == "en")
        #expect(InterfaceLanguage.simplifiedChinese.rawValue == "zh-CN")
        #expect(InterfaceLanguage.simplifiedChinese.title == "简体中文")
        #expect(InterfaceLanguage.simplifiedChinese.locale.identifier == "zh-Hans")
    }

    @Test func englishIsTheSourceTextAndFallsBackToItself() {
        // English is the key: no lookup happens while English is selected.
        #expect(L10n.t("Settings", language: .english) == "Settings")
        #expect(L10n.t("Settings", language: .simplifiedChinese) == "设置")
        #expect(L10n.t("Not a key", language: .simplifiedChinese) == "Not a key")
    }

    @Test func chineseTableHasEveryEntryAndTheSameFormatSpecifiers() {
        #expect(ChineseStrings.entries.count > 400)
        for (key, value) in ChineseStrings.entries {
            #expect(!key.isEmpty)
            #expect(!value.isEmpty)
            #expect(formatSpecifiers(key) == formatSpecifiers(value), "format mismatch for \(key)")
        }
    }

    @Test func composedModelOfferStringsAreTranslated() {
        let notice = "This is the Demo model. It is a scripted demo: it shows a plan and where it would act, but it never clicks or types. Pick a real model to get work done."
        #expect(L10n.t(notice + " Your OpenRouter key is already saved.", language: .simplifiedChinese).contains("你的 OpenRouter 密钥已保存"))
        #expect(L10n.t("OpenAI needs a key before it can work.", language: .simplifiedChinese) == "OpenAI 需要密钥才能工作。")
        #expect(L10n.t("Use OpenRouter", language: .simplifiedChinese) == "使用 OpenRouter")
    }

    private func formatSpecifiers(_ text: String) -> [String] {
        let pattern = #"%(?:\d+\$)?[-+ #0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:hh|h|ll|l|q|L|z|t|j)?[@diouxXeEfFgGcsp%]"#
        let regex = try! NSRegularExpression(pattern: pattern)
        let ns = text as NSString
        return regex.matches(in: text, range: NSRange(location: 0, length: ns.length))
            .map { ns.substring(with: $0.range) }
            .filter { $0 != "%%" }
            .sorted()
    }
}
