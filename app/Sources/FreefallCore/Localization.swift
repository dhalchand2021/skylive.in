import Foundation

/// The interface in the Mac's language. Every key is the English copy itself,
/// and a language file is a translation of it: a line a language does not
/// translate, a language the app is not running in, and a build without the
/// `.lproj` folders (swift test, `--shot`) all get the English line back
/// unchanged, so English behaviour is exactly what it was before.
///
/// SwiftUI's own `Text("...")`, `Button("...")`, `Label("...")`, `.help("...")`
/// and the other two-parameter views take a `LocalizedStringKey` and look
/// themselves up in the main bundle; this is for copy the app builds as a plain
/// `String`: titles it hands to AppKit, enum words, and sentences composed in
/// FreefallCore.
public enum L10n {
    public static func string(_ key: String) -> String {
        Bundle.main.localizedString(forKey: key, value: key, table: nil)
    }

    /// A translated line with `%@`/`%d` placeholders, filled in the order given.
    public static func format(_ key: String, _ arguments: CVarArg...) -> String {
        String(format: string(key), arguments: arguments)
    }
}
