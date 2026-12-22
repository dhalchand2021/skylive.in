import Foundation
import Testing
@testable import FreefallCore

@Suite struct OptionMatchTests {
    @Test func normFoldsWidthCasePunctuationAndChineseSynonyms() {
        #expect(OptionMatch.norm("  Five Minutes ") == "fiveminutes")
        #expect(OptionMatch.norm("５ 分钟") == "5分钟")
        #expect(OptionMatch.norm("永不") == "never")
        #expect(OptionMatch.norm("立即") == "immediately")
        #expect(OptionMatch.norm("— Delete all —") == "deleteall")
        #expect(OptionMatch.norm("") == "")
    }

    @Test func arabicReadsChineseNumbersAndHalfUnits() {
        #expect(OptionMatch.arabic("十五分钟") == "15分钟")
        #expect(OptionMatch.arabic("二十三") == "23")
        #expect(OptionMatch.arabic("半小时") == "0.5小时")
        // seconds() folds "N个半" to "N.5" before arabic(); arabic alone reads the 半 as 0.5.
        #expect(OptionMatch.arabic("2个半小时") == "2个0.5小时")
        #expect(OptionMatch.arabic("abc") == "abc")
    }

    @Test func secondsReadsEnglishAndChineseDurations() throws {
        #expect(OptionMatch.seconds("5 minutes") == 300)
        #expect(OptionMatch.seconds("5 分钟") == 300)
        #expect(OptionMatch.seconds("For 2 hours, 30 minutes") == 9000)
        #expect(OptionMatch.seconds("半小时") == 1800)
        #expect(OptionMatch.seconds("1小时半") == 5400)
        #expect(OptionMatch.seconds("2个半小时") == 9000)
        #expect(OptionMatch.seconds("永远") == nil)
        #expect(OptionMatch.seconds("Never") == nil)
    }

    @Test func bestPrefersAnExactNormalizedMatch() {
        #expect(OptionMatch.best("5 分钟", ["15 分钟", "5 分钟", "30 分钟"]) == 1)
        #expect(OptionMatch.best("５分钟", ["5 分钟", "15 分钟"]) == 0)
    }

    @Test func bestComparesDurationsBySecondsNeverBySubstring() {
        // "5 分钟" must not fall into "15 分钟" (they differ by one digit).
        #expect(OptionMatch.best("5 分钟", ["15 分钟"]) == nil)
        #expect(OptionMatch.best("5 分钟", ["300 秒", "15 分钟"]) == 0)
        #expect(OptionMatch.best("15 分钟", ["5 分钟", "15 分钟"]) == 1)
    }

    @Test func bestAcceptsOneUnambiguousSubstringInEitherDirection() {
        #expect(OptionMatch.best("minutes", ["Never", "Five minutes", "One hour"]) == 1)
        #expect(OptionMatch.best("delete everything", ["Delete everything", "Cancel"]) == 0)
        #expect(OptionMatch.best("delete", ["Delete everything", "Delete all", "Cancel"]) == nil)
    }

    @Test func containsWholeDoesNotSplitDigits() {
        #expect(OptionMatch.containsWhole("15 minutes", "15"))
        #expect(!OptionMatch.containsWhole("15 minutes", "5"))
        #expect(OptionMatch.containsWhole("5 minutes", "5"))
        #expect(OptionMatch.containsWhole("never", "ever"))
        #expect(!OptionMatch.containsWhole("never", "zz"))
    }

    @Test func bestReturnsNilForEmptyOrUnknownInput() {
        #expect(OptionMatch.best("", ["One", "Two"]) == nil)
        #expect(OptionMatch.best("   ", ["One"] ) == nil)
        #expect(OptionMatch.best("Purple", ["Red", "Blue"]) == nil)
        #expect(OptionMatch.best("Red", []) == nil)
    }

    @Test func riskyNamesTheOptionsThatNeedAConfirmation() {
        for title in ["Delete selected", "移到废纸篓", "Send", "Publish", "Purchase", "退出登录", "Uninstall"] {
            #expect(OptionMatch.risky(title), "\(title)")
        }
        for title in ["Done", "Cancel", "5 分钟", "打开文件", "Always"] {
            #expect(!OptionMatch.risky(title), "\(title)")
        }
    }
}
