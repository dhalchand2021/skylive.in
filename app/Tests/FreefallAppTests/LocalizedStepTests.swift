import FreefallCore
import Testing
@testable import FreefallApp

@Test func stepDescriptionsCanBeTranslatedWithoutChangingHistory() {
    #expect(Step.words(for: "click 100 200") == "Clicked")
    #expect(Step.words(for: "click 100 200", language: .simplifiedChinese) == "已点击")
    #expect(Step.words(for: "type \"你好\"", language: .simplifiedChinese) == "已输入“你好”")
    #expect(Step.words(for: "done \"User content\"", language: .simplifiedChinese) == "User content")
}
