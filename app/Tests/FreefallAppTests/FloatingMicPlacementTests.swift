import AppKit
import Testing
@testable import FreefallApp

@MainActor @Test func floatingMicUsesTheVisibleTopRightAndRestoresRelativePlacement() {
    let external = NSRect(x: -1920, y: 80, width: 1920, height: 1040)
    let laptop = NSRect(x: 0, y: 25, width: 1440, height: 830)
    let size = FloatingMicPanel.size(hasTask: false)
    for display in [external, laptop] {
        let topRight = FloatingMicPanel.origin(in: display, size: size, saved: nil)
        #expect(topRight.x == display.maxX - size.width - 16)
        #expect(topRight.y == display.maxY - size.height - 16)
    }
    let moved = NSPoint(x: -1150, y: 600)
    let saved = FloatingMicPanel.relative(moved, in: external, size: size)
    #expect(FloatingMicPanel.origin(in: external, size: size, saved: saved) == moved)
    let restored = NSRect(origin: FloatingMicPanel.origin(in: laptop, size: size, saved: saved), size: size)
    #expect(laptop.contains(restored))
}

@MainActor @Test func draggingFromTheMicButtonDoesNotToggleIt() throws {
    let state = onboardingState()
    state.tasks = []  // This fixture starts idle regardless of the saved history.
    var settingsOpened = 0
    let panel = FloatingMicPanel(state: state, openCommands: {}, openSettings: { settingsOpened += 1 }, hide: {})
    state.showDisclosure = {}
    state.consent = .init()
    panel.setFrameOrigin(NSPoint(x: 80, y: 80))
    func mouse(_ type: NSEvent.EventType, _ location: NSPoint) throws {
        let event = try #require(NSEvent.mouseEvent(with: type, location: location, modifierFlags: [],
            timestamp: 0, windowNumber: panel.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1))
        panel.sendEvent(event)
    }
    let mic = NSPoint(x: 20, y: 20)
    let gear = NSPoint(x: panel.frame.width - 15, y: 20)
    #expect(panel.frame.size == NSSize(width: 70, height: 38))
    try mouse(.leftMouseDown, gear)
    try mouse(.leftMouseUp, gear)
    #expect(settingsOpened == 1 && !state.needsDisclosure && !state.floatingRequested)
    // A task starting under a press must not move the hit target until release.
    try mouse(.leftMouseDown, gear)
    let stop = NSPoint(x: 51, y: 20)
    state.tasks = [TaskRecord(id: "first", title: "Fixture task", state: "active", started: Date(), mode: "dry-run")]
    #expect(panel.frame.size == NSSize(width: 70, height: 38))
    try mouse(.leftMouseUp, gear)
    #expect(settingsOpened == 1 && panel.frame.size == NSSize(width: 102, height: 38))
    state.pendingText = ["queued input"]
    try mouse(.leftMouseDown, stop)
    state.tasks[0].id = "replacement"
    try mouse(.leftMouseUp, stop)
    #expect(state.pendingText.count == 1 && !state.needsDisclosure)
    try mouse(.leftMouseDown, stop)
    try mouse(.leftMouseUp, stop)
    #expect(state.pendingText.isEmpty && !state.needsDisclosure)
    state.tasks = []
    #expect(panel.frame.size == NSSize(width: 70, height: 38))
    try mouse(.leftMouseDown, mic)
    try mouse(.leftMouseDragged, NSPoint(x: 58, y: 40))
    #expect(panel.frame.origin == NSPoint(x: 118, y: 100))
    try mouse(.leftMouseUp, mic)
    #expect(!state.needsDisclosure)
    try mouse(.leftMouseDown, mic)
    try mouse(.leftMouseUp, mic)
    #expect(state.needsDisclosure)
}
