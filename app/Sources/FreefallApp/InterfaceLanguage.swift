import SwiftUI

/// Interface strings only. Never translate provider identifiers, commands or user input.
enum InterfaceLanguage: String, CaseIterable {
    case english = "en"
    case simplifiedChinese = "zh-Hans"

    static let key = "interfaceLanguage"

    static func load(_ store: UserDefaults) -> Self {
        Self(rawValue: store.string(forKey: key) ?? "") ?? .english
    }

    func text(_ source: String) -> String {
        self == .simplifiedChinese ? Self.chinese[source] ?? source : source
    }
}

extension AppState {
    func ui(_ source: String) -> String { interfaceLanguage.text(source) }
}

struct InterfaceLanguagePicker: View {
    @ObservedObject var state: AppState

    var body: some View {
        Picker(state.ui("Interface language"), selection: $state.interfaceLanguage) {
            Text("English").tag(InterfaceLanguage.english)
            Text("简体中文").tag(InterfaceLanguage.simplifiedChinese)
        }
        .accessibilityLabel(state.ui("Interface language"))
    }
}
