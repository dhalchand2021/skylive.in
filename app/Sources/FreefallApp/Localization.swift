import SwiftUI

/// Simplified Chinese localization helpers.
///
/// SwiftUI localizes `Text("literal")` automatically, but `Text(string)` with a
/// String value is verbatim. These overloads send String text through the same
/// localizable lookup, so both paths use zh-Hans/Localizable.strings.
extension Text {
    init(_ localized: String) { self.init(LocalizedStringKey(localized)) }
}

extension Button where Label == Text {
    init(_ title: String, action: @escaping () -> Void) {
        self.init(LocalizedStringKey(title), action: action)
    }
}

extension View {
    func help(_ text: String) -> some View { help(Text(text)) }
    func accessibilityLabel(_ text: String) -> some View { accessibilityLabel(Text(text)) }
    func accessibilityHint(_ text: String) -> some View { accessibilityHint(Text(text)) }
    func accessibilityValue(_ text: String) -> some View { accessibilityValue(Text(text)) }
}

/// Localized copy for AppKit strings (menus, window titles, alerts).
func loc(_ key: String) -> String {
    Bundle.main.localizedString(forKey: key, value: key, table: nil)
}
