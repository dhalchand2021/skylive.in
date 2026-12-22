import Foundation
import Testing
@testable import FreefallApp

@Test func languageSelectionIsIndependentOfSpeech() throws {
    let suite = UUID().uuidString
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    store.set("en", forKey: "voiceLanguage")
    #expect(InterfaceLanguage.load(store) == .english)
    store.set("zh-Hans", forKey: InterfaceLanguage.key)
    let language = InterfaceLanguage.load(store)
    #expect(language.text("Dry-run") == "模拟执行")
    #expect(language.text("Guide") == "引导我操作")
    #expect(language.text("Untranslated") == "Untranslated")
    #expect(store.string(forKey: "voiceLanguage") == "en")
    store.set("unknown", forKey: InterfaceLanguage.key)
    #expect(InterfaceLanguage.load(store) == .english)
}

@Test func chineseSharingNoticePreservesRecipients() {
    let notice = InterfaceLanguage.sharingNotice(["Alpha", "Beta"], localVoice: true, memory: true)
    #expect(notice.contains("Alpha、Beta"))
    #expect(notice.contains("语音只在本机处理"))
    #expect(notice.contains("摘要"))
    #expect(!InterfaceLanguage.sharingNotice([], localVoice: false, memory: false).contains("摘要"))
}
