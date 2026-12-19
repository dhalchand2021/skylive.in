import FreefallCore

/// User-facing companion text shared by SwiftUI and VoiceOver.
enum BuddyText {
    static func label(_ text: String, language: InterfaceLanguage = L10n.current)
        -> (display: String, accessibility: String) {
        let display = L10n.text(text, language: language)
        return (display, L10n.format("Freefall, %1$@", language: language, display))
    }

    static func stateAnnouncement(_ text: String, language: InterfaceLanguage = L10n.current) -> String {
        let display = L10n.text(text.isEmpty ? "idle" : text, language: language)
        return L10n.format("Freefall is %1$@", language: language, display)
    }

    static func confirmation(summary: String, seconds: Int, language: InterfaceLanguage = L10n.current) -> String {
        L10n.format("Freefall wants to %1$@ in %2$@ seconds", language: language, summary.lowercased(), String(seconds))
    }
}
