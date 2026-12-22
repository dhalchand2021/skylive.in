import Foundation
import Testing
@testable import FreefallCore

@Suite struct LocalizationTests {
    @Test func systemLanguageResolvesPreferredLanguages() {
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh-Hans-CN"]) == .simplifiedChinese)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh-Hans"]) == .simplifiedChinese)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh-CN"]) == .simplifiedChinese)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh-SG"]) == .simplifiedChinese)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh_Hans_CN"]) == .simplifiedChinese)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh"]) == .simplifiedChinese)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["zh-Hant-TW"]) == .english)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["en-US"]) == .english)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["en"]) == .english)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["ja-JP"]) == .english)
        #expect(AppLanguage.system.resolved(preferredLanguages: []) == .english)

        // Respects priority order in preferredLanguages.
        #expect(AppLanguage.system.resolved(preferredLanguages: ["en-US", "zh-Hans-CN"]) == .english)
        #expect(AppLanguage.system.resolved(preferredLanguages: ["ja-JP", "zh-Hans-CN", "en-US"]) == .simplifiedChinese)

        // Explicit selections ignore system preferred languages.
        #expect(AppLanguage.english.resolved(preferredLanguages: ["zh-Hans-CN"]) == .english)
        #expect(AppLanguage.simplifiedChinese.resolved(preferredLanguages: ["en-US"]) == .simplifiedChinese)
    }

    @Test func lookupTranslatesFormatsAndFallsBack() {
        #expect(L10n.t("settings.pane.general", language: .english) == "General")
        #expect(L10n.t("settings.pane.general", language: .simplifiedChinese) == "通用")

        #expect(L10n.f("overlay.confirm.a11y", language: .english, "Send", 5) == "Freefall wants to Send in 5 seconds")
        #expect(L10n.f("overlay.confirm.a11y", language: .simplifiedChinese, "发送", 5) == "Freefall 请求在 5 秒内执行：发送")

        #expect(L10n.t("nonexistent.test.key", language: .simplifiedChinese, fallback: "Fallback") == "Fallback")
        #expect(L10n.t("nonexistent.test.key", language: .english) == "nonexistent.test.key")

        #expect(AppLanguage.english.displayName(in: .simplifiedChinese) == "English")
        #expect(AppLanguage.simplifiedChinese.displayName(in: .english) == "简体中文")
        #expect(AppLanguage.system.displayName(in: .english) == "System Default")
        #expect(AppLanguage.system.displayName(in: .simplifiedChinese) == "跟随系统")
    }

    /// Extracts argument-indexed printf/Foundation format types (`@`, `d`, `f`, ...),
    /// skipping escaped `%%`. Supports both sequential (`%@`, `%d`) and positional (`%2$d`, `%1$@`).
    private static func formatSlots(_ template: String) -> [Int: Character] {
        let chars = Array(template)
        var slots: [Int: Character] = [:]
        var nextAuto = 1
        var i = 0
        while i < chars.count {
            guard chars[i] == "%" else { i += 1; continue }
            i += 1
            guard i < chars.count else { break }
            if chars[i] == "%" { i += 1; continue }

            // Optional positional prefix like `2$`
            var posDigits = ""
            var j = i
            while j < chars.count, chars[j].isASCII, chars[j].isNumber {
                posDigits.append(chars[j])
                j += 1
            }
            let slot: Int
            if !posDigits.isEmpty, j < chars.count, chars[j] == "$" {
                slot = Int(posDigits) ?? nextAuto
                i = j + 1
            } else {
                slot = nextAuto
                nextAuto += 1
            }

            // Skip flags, width, precision, and length modifiers
            while i < chars.count, "-+ #0123456789.*hlqjz".contains(chars[i]) { i += 1 }
            if i < chars.count {
                slots[slot] = chars[i]
                i += 1
            }
        }
        return slots
    }

    @Test func allConcreteCatalogsHaveMatchingKeysAndFormatSpecifiers() throws {
        let en = L10n.catalog(for: .english)
        #expect(en.count > 500, "English catalog failed to load")
        let enKeys = Set(en.keys)

        for lang in AppLanguage.concrete where lang != .english {
            let table = L10n.catalog(for: lang)
            let keys = Set(table.keys)
            let missing = enKeys.subtracting(keys).sorted()
            let extra = keys.subtracting(enKeys).sorted()
            #expect(missing.isEmpty, "\(lang.rawValue) missing keys: \(missing)")
            #expect(extra.isEmpty, "\(lang.rawValue) extra keys: \(extra)")

            for key in enKeys.sorted() {
                let enValue = try #require(en[key])
                let locValue = try #require(table[key])
                #expect(!enValue.isEmpty, "English value empty for \(key)")
                #expect(!locValue.isEmpty, "\(lang.rawValue) value empty for \(key)")
                #expect(Self.formatSlots(enValue) == Self.formatSlots(locValue),
                        "Format specifier mismatch for \(key): en=\(enValue) vs \(lang.rawValue)=\(locValue)")
            }
        }
    }

    @Test func infoPlistStringsExistAndMatchAcrossConcreteLanguages() throws {
        let dirs = L10n.catalogDirectories()
        let enDir = try #require(dirs.first {
            FileManager.default.fileExists(atPath: $0.appendingPathComponent("en.lproj/InfoPlist.strings").path)
        })
        let enPlist = try #require(L10n.parseStrings(at: enDir.appendingPathComponent("en.lproj/InfoPlist.strings")))
        #expect(enPlist["NSMicrophoneUsageDescription"] != nil)
        #expect(enPlist["NSSpeechRecognitionUsageDescription"] != nil)

        for lang in AppLanguage.concrete where lang != .english {
            let id = try #require(lang.localeIdentifier)
            let url = enDir.appendingPathComponent("\(id).lproj/InfoPlist.strings")
            let locPlist = try #require(L10n.parseStrings(at: url))
            #expect(Set(locPlist.keys) == Set(enPlist.keys), "InfoPlist.strings keys mismatch for \(id)")
            for (k, v) in locPlist {
                #expect(!v.isEmpty, "Empty InfoPlist.strings value for \(id).\(k)")
            }
        }
    }

    @Test func loadCatalogsPrefersEarlierDirectoryInSearchOrder() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("freefall-l10n-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let first = root.appendingPathComponent("bundle", isDirectory: true)
        let second = root.appendingPathComponent("fallback", isDirectory: true)
        for (dir, value) in [(first, "From Bundle"), (second, "From Fallback")] {
            let lproj = dir.appendingPathComponent("en.lproj", isDirectory: true)
            try FileManager.default.createDirectory(at: lproj, withIntermediateDirectories: true)
            try "\"probe.key\" = \"\(value)\";\n".write(to: lproj.appendingPathComponent("Localizable.strings"),
                                                        atomically: true, encoding: .utf8)
        }
        let loaded = L10n.loadCatalogs(from: [first, second])
        #expect(loaded[.english]?["probe.key"] == "From Bundle")
    }

    @Test func globalLanguageDefaultsToEnglishForDeterministicTests() {
        #expect(L10n.resolvedLanguage == .english)
    }
}
