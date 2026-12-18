import Combine
import Foundation
import FreefallCore
import SwiftUI

/// Broadcasts `L10n.didChangeNotification` to SwiftUI views that are not
/// directly driven by `AppState` (such as overlay panels and drawing cards).
public final class L10nObserver: ObservableObject {
    public static let shared = L10nObserver()

    @Published public private(set) var language: AppLanguage = L10n.resolvedLanguage
    private var token: NSObjectProtocol?

    private init() {
        token = NotificationCenter.default.addObserver(
            forName: L10n.didChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.language = L10n.resolvedLanguage
        }
    }

    deinit {
        if let token { NotificationCenter.default.removeObserver(token) }
    }
}

private struct AppLanguageEnvironmentKey: EnvironmentKey {
    static let defaultValue: AppLanguage? = nil
}

extension EnvironmentValues {
    /// Explicit UI language override for SwiftUI subtrees (nil follows `L10n.resolvedLanguage`).
    public var appLanguage: AppLanguage? {
        get { self[AppLanguageEnvironmentKey.self] }
        set { self[AppLanguageEnvironmentKey.self] = newValue }
    }
}
