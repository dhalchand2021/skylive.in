import Foundation
import Testing

/// The app's translations (app/Resources/<lang>.lproj). A translation must
/// keep its key's placeholders: a %@ where the code passes a number, or a
/// dropped argument, would show the wrong value or crash the format.
/// Which keys exist is checked by scripts/l10n.sh (it needs a full build).
@Suite struct LocalizationTests {
    static let resources = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("Resources")

    static func tables(_ name: String) throws -> [(lang: String, table: [String: String])] {
        let dirs = try FileManager.default.contentsOfDirectory(at: resources, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "lproj" }
        return try dirs.compactMap { dir in
            let file = dir.appendingPathComponent(name)
            guard FileManager.default.fileExists(atPath: file.path) else { return nil }
            let plist = try PropertyListSerialization.propertyList(from: Data(contentsOf: file), format: nil)
            return (dir.deletingPathExtension().lastPathComponent, try #require(plist as? [String: String]))
        }
    }

    /// The argument types of a format string, in argument order (%2$@ counts as the second).
    static func placeholders(_ s: String) -> [String] {
        let re = try! NSRegularExpression(pattern: #"%(?:(\d+)\$)?[-+ 0#']*\d*(?:\.\d+)?(hh|h|ll|l|q|z|t|j)?([@dDiuUxXoOfFeEgGcCsSpaA%])"#)
        var seq: [String] = [], placed: [Int: String] = [:]
        let ns = s as NSString
        for m in re.matches(in: s, range: NSRange(location: 0, length: ns.length)) {
            let kind = ns.substring(with: m.range(at: 3))
            if kind == "%" { continue }
            let size = m.range(at: 2).location == NSNotFound ? "" : ns.substring(with: m.range(at: 2))
            if m.range(at: 1).location != NSNotFound, let i = Int(ns.substring(with: m.range(at: 1))) {
                placed[i] = size + kind
            } else {
                seq.append(size + kind)
            }
        }
        return placed.keys.sorted().compactMap { placed[$0] } + seq
    }

    @Test func thereIsAJapaneseTable() throws {
        let langs = try Self.tables("Localizable.strings").map(\.lang)
        #expect(langs.contains("ja"))
    }

    @Test func everyTranslationKeepsItsPlaceholders() throws {
        for (lang, table) in try Self.tables("Localizable.strings") {
            #expect(!table.isEmpty, "\(lang)")
            for (key, value) in table {
                #expect(Self.placeholders(key) == Self.placeholders(value), "\(lang): \(key) -> \(value)")
                #expect(!value.trimmingCharacters(in: .whitespaces).isEmpty, "\(lang): \(key) is empty")
            }
        }
    }

    @Test func placeholdersFollowPositions() {
        #expect(Self.placeholders("%@ and %lld") == ["@", "lld"])
        #expect(Self.placeholders("%2$lld then %1$@") == ["@", "lld"])
        #expect(Self.placeholders("100%% of %@") == ["@"])
    }

    /// The privacy prompts macOS shows: only keys the Info.plist has.
    @Test func infoPlistStringsNameRealKeys() throws {
        let info = Self.resources.appendingPathComponent("Freefall-Info.plist")
        let plist = try #require(PropertyListSerialization.propertyList(from: Data(contentsOf: info), format: nil) as? [String: Any])
        let declared = try #require(plist["CFBundleLocalizations"] as? [String])
        for (lang, table) in try Self.tables("InfoPlist.strings") {
            #expect(declared.contains(lang), "\(lang) is not in CFBundleLocalizations")
            for key in table.keys { #expect(plist[key] != nil, "\(lang): \(key) is not in Freefall-Info.plist") }
        }
        for lang in try Self.tables("Localizable.strings").map(\.lang) {
            #expect(declared.contains(lang), "\(lang) is not in CFBundleLocalizations")
        }
    }
}
