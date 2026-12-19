import FreefallCore
import Testing
@testable import FreefallClient

@Suite struct BuddyLocalizationTests {
    @Test func everyVisibleStateUsesTheSameLocalizedPillAndAnnouncement() {
        let expected: [(BuddyState, String)] = [
            (.listening, "聆听中"), (.thinking, "思考中"), (.working, "执行中"),
            (.waiting, "等待你"), (.paused, "已暂停"), (.error, "错误"), (.done, "完成"),
        ]
        #expect(expected.map { $0.0 } == BuddyState.allCases.filter { !$0.word.isEmpty })

        for (state, chinese) in expected {
            let localized = BuddyText.label(state.word, language: .simplifiedChinese)
            #expect(localized.display == chinese)
            #expect(localized.accessibility == "Freefall，\(chinese)")
            #expect(BuddyText.stateAnnouncement(state.word, language: .simplifiedChinese) == "Freefall 当前状态：\(chinese)")

            let english = BuddyText.label(state.word, language: .english)
            #expect(english.display == state.word)
            #expect(english.accessibility == "Freefall, \(state.word)")
            #expect(BuddyText.stateAnnouncement(state.word, language: .english) == "Freefall is \(state.word)")
        }
    }

    @Test func idleAndCustomLabelsPreserveTheirMeaning() {
        #expect(BuddyText.stateAnnouncement("", language: .english) == "Freefall is idle")
        #expect(BuddyText.stateAnnouncement("", language: .simplifiedChinese) == "Freefall 当前状态：空闲")
        let custom = "Model-generated status"
        let label = BuddyText.label(custom, language: .simplifiedChinese)
        #expect(label.display == custom)
        #expect(label.accessibility == "Freefall，Model-generated status")
        #expect(BuddyText.stateAnnouncement(custom, language: .simplifiedChinese) == "Freefall 当前状态：Model-generated status")
    }

    @Test func confirmationUsesOneLocalizedFormatForBothVoiceOverPaths() {
        #expect(BuddyText.confirmation(summary: "发送邮件", seconds: 10, language: .simplifiedChinese)
                == "Freefall 将在 10 秒后执行：发送邮件")
        #expect(BuddyText.confirmation(summary: "Send email", seconds: 10, language: .english)
                == "Freefall wants to send email in 10 seconds")
        #expect(BuddyText.confirmation(summary: "发送邮件", seconds: 10, language: .english)
                == "Freefall wants to 发送邮件 in 10 seconds")
    }
}
