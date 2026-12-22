import Foundation

/// Localized copy for Foundation-level messages (also used by the CLI).
func l10n(_ key: String) -> String {
    Bundle.main.localizedString(forKey: key, value: key, table: nil)
}
