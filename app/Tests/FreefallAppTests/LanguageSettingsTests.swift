import AppKit
import Foundation
import FreefallClient
import FreefallCore
import SwiftUI
import Testing
@testable import FreefallApp

@MainActor
@Test func languagePreferenceDefaultsToSystemAndPersistsAcrossLaunches() throws {
    let suite = "ai.freefall.app.language-settings-tests"
    let store = try #require(UserDefaults(suiteName: suite))
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }

    let state = AppState(store: store)
    #expect(state.appLanguage == .system)
    #expect(store.string(forKey: "appLanguage") == nil)

    var notifications = 0
    state.languageChanged = { notifications += 1 }

    state.appLanguage = .simplifiedChinese
    #expect(store.string(forKey: "appLanguage") == "zh-Hans")
    #expect(notifications == 1)
    #expect(AppState(store: store).appLanguage == .simplifiedChinese)
    #expect(state.resolvedLanguage == .simplifiedChinese)

    state.appLanguage = .english
    #expect(store.string(forKey: "appLanguage") == "en")
    #expect(notifications == 2)
    #expect(AppState(store: store).appLanguage == .english)

    // Unknown persisted values fall back safely to .system.
    store.set("xx-Unknown", forKey: "appLanguage")
    #expect(AppState(store: store).appLanguage == .system)
}

@MainActor
@Test func confirmPillRendersCleanlyInSimplifiedChinese() {
    _ = NSApplication.shared
    let pill = ConfirmPill(summary: "发送邮件", remaining: 8, total: 10, hovering: false, onApprove: { _ in }, onCancel: {})
        .environment(\.appLanguage, .simplifiedChinese)
    let host = NSHostingView(rootView: pill)
    let size = host.fittingSize
    #expect(size.width > 120 && size.width < 600)
    #expect(size.height >= 28 && size.height <= 60)
}

@MainActor
@Test func buildMainMenuCanBeCalledRepeatedlyOnLiveLanguageSwitch() {
    let updateItem = NSMenuItem(title: "Check for Updates…", action: nil, keyEquivalent: "")
    let first = AppDelegate.buildMainMenu(updateItem: updateItem, updates: nil)
    #expect(updateItem.menu === first.items.first?.submenu)
    // Rebuilding the main menu on a live language switch must detach updateItem first
    // instead of throwing NSInternalInconsistencyException.
    let second = AppDelegate.buildMainMenu(updateItem: updateItem, updates: nil)
    #expect(updateItem.menu === second.items.first?.submenu)
    #expect(first.items.first?.submenu?.items.contains(updateItem) == false)
}
