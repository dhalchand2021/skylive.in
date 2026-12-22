import Foundation

/// Localize presentation strings only. Protocol values and user text stay unchanged.
func uiText(_ english: String) -> String {
    Bundle.main.localizedString(forKey: english, value: english, table: nil)
}

var simplifiedChinese: Bool {
    Bundle.main.preferredLocalizations.first == "zh-Hans"
}
