import AppKit
import SwiftUI
import Testing
@testable import FreefallApp

@MainActor @Test func floatingCommandBoxTypesEachEventOnce() throws {
    _ = NSApplication.shared
    let suite = "ai.freefall.command-input-\(UUID())"
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.keyIsSaved = { _ in true }
    state.chatgptSignIn = .missing
    let panel = CommandPanel(contentViewController: PopoverView(state: state).makeController())
    panel.styleMask = [.titled, .closable, .miniaturizable]
    defer { panel.orderOut(nil) }
    let view = try #require(panel.contentView)
    view.layoutSubtreeIfNeeded()
    func field(in view: NSView) -> NSTextField? {
        if let text = view as? NSTextField, text.isEditable { return text }
        for child in view.subviews {
            if let text = field(in: child) { return text }
        }
        return nil
    }
    let text = try #require(field(in: view))
    try #require(panel.makeFirstResponder(text))
    let editor = try #require(text.currentEditor() as? NSTextView)
    var time = ProcessInfo.processInfo.systemUptime
    func press(_ character: String, _ code: UInt16, repeating: Bool = false) throws {
        time += 0.01
        func event(_ type: NSEvent.EventType) throws -> NSEvent {
            try #require(NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [], timestamp: time,
                                          windowNumber: panel.windowNumber, context: nil, characters: character,
                                          charactersIgnoringModifiers: character, isARepeat: repeating, keyCode: code))
        }
        panel.sendEvent(try event(.keyDown))
        panel.sendEvent(try event(.keyDown))
        if !repeating {
            time += 0.001
            panel.sendEvent(try event(.keyDown))
        }
        panel.sendEvent(try event(.keyUp))
    }
    try press("h", 4)
    try press("e", 14)
    try press("l", 37)
    try press("l", 37)
    try press("o", 31)
    #expect(editor.string == "hello")
    #expect(state.draft == "hello")
    try press("o", 31, repeating: true)
    #expect(editor.string == "helloo")
    try press("\u{7f}", 51)
    #expect(editor.string == "hello")
    let codes: [Character: UInt16] = [" ": 49, "a": 0, "b": 11, "h": 4, "i": 34, "s": 1, "e": 14, "k": 40, "r": 15]
    for c in " abhishek here" { try press(String(c), try #require(codes[c])) }
    #expect(editor.string == "hello abhishek here")
    #expect(state.draft == editor.string)
}

@MainActor @Test func commandWindowSurvivesReopenAndCloseRequestsQuit() throws {
    _ = NSApplication.shared
    let suite = "ai.freefall.command-window-\(UUID())"
    let store = try #require(UserDefaults(suiteName: suite))
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.onboarded = true
    state.keyIsSaved = { _ in true }
    state.chatgptSignIn = .missing
    var quit = false
    let delegate = AppDelegate(state: state) { quit = true }
    delegate.openCommandBox()
    let panel = try #require(delegate.commandPanel)
    defer { panel.close() }
    #expect(panel.isVisible)
    #expect(!panel.hidesOnDeactivate)
    _ = delegate.applicationShouldHandleReopen(NSApp, hasVisibleWindows: true)
    #expect(delegate.commandPanel === panel)
    // Dispatching performClose can end the AppKit test process before other tests finish.
    #expect(panel.delegate === delegate)
    #expect(!delegate.windowShouldClose(panel))
    #expect(quit)
}
