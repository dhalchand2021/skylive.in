import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Public #1242: the brain's resting label is "Listening" whether or not the
/// microphone is open. The companion shows it only while the microphone is
/// capturing. Offline: an overlay that is never shown, no microphone.
@MainActor @Suite struct RestingLabelTests {
    func session() -> ClientSession {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.inputTap = false
        cfg.captureEnabled = false
        return ClientSession(config: cfg, overlay: OverlayController())
    }

    func label(_ s: ClientSession, _ label: String, detail: String? = nil) {
        let data: JSONValue = detail.map { ["label": .string(label), "detail": .string($0)] } ?? ["label": .string(label)]
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: data))
    }

    func liveState(_ s: ClientSession, _ on: Bool) {
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": .bool(on)]))
    }

    /// Esc twice stops input locally. The brain may send Paused later or already be paused.
    @Test func escapeTwiceShowsHowToStartANewRequest() throws {
        let s = session()
        let model = try #require(s.overlay?.model)
        let hint = "Stopped. Talk or type a new request."
        var labels: [String] = []
        s.events.label = { labels.append($0.label) }
        label(s, "Working")

        s.userInput(.killAll)
        #expect(s.stopped && model.state == .paused)
        #expect(model.labelText == hint)

        label(s, "Paused")
        #expect(s.stopped && model.state == .paused)
        #expect(model.labelText == hint)
        #expect(labels == ["Working", "Paused"])
    }

    @Test(arguments: ["Working", "Paused"])
    func aLocalStopAnnouncesTheHintOnceEvenIfAlreadyPaused(_ initial: String) throws {
        let s = session()
        defer { s.close() }
        let model = try #require(s.overlay?.model)
        let hint = "Stopped. Talk or type a new request."
        var messages: [String] = []
        var priorities: [Bool] = []
        model.announceStatus = { text, high in
            messages.append(text)
            priorities.append(high)
        }

        label(s, initial)
        #expect(priorities == [false])
        messages.removeAll()
        priorities.removeAll()

        s.userInput(.killAll)
        #expect(model.labelText == hint)
        #expect(messages == [hint])
        #expect(priorities == [true]) // A recent status must not throttle the stop.
        label(s, "Paused")
        s.userInput(.killAll)
        #expect(messages == [hint])

        // A late status can replace the pill before the acknowledgement arrives.
        label(s, "Working")
        #expect(priorities == [true, false])
        label(s, "Paused")
        #expect(model.labelText == hint)
        #expect(priorities == [true, false])

        // A new request may be stopped before the next label arrives.
        messages.removeAll()
        priorities.removeAll()
        s.sendText("What changed?")
        s.userInput(.killAll)
        #expect(messages == [hint])
        #expect(priorities == [true])
    }

    @Test func aPauseWithoutALocalStopKeepsItsLabel() throws {
        let s = session()
        let model = try #require(s.overlay?.model)
        label(s, "Paused")
        #expect(!s.stopped && model.labelText == "Paused")

        s.userInput(.killAll)
        #expect(model.labelText == "Stopped. Talk or type a new request.")
        s.sendText("What changed?")
        label(s, "Paused")
        #expect(!s.stopped && model.labelText == "Paused")
    }

    @Test func restingLabelWithTheMicrophoneClosedShowsIdleNotListening() throws {
        let s = session()
        let model = try #require(s.overlay?.model)
        label(s, "Listening")  // what the brain sends on connect and after each task
        #expect(model.state == .idle && model.labelText.isEmpty)
        label(s, "Working", detail: "Typing in Search")
        #expect(model.state == .working && model.labelText == "Typing in Search")
        label(s, "Listening")
        #expect(model.state == .idle && model.labelText.isEmpty)
    }

    @Test func restingLabelWhilePushToTalkIsHeldKeepsListening() throws {
        let s = session()
        let model = try #require(s.overlay?.model)
        var held = true
        s.microphoneOpen = { held }
        model.set(state: .listening)  // the app, when the talk shortcut goes down
        label(s, "Listening")
        #expect(model.state == .listening && model.labelText == "Listening")
        held = false
        label(s, "Thinking")
        label(s, "Listening")  // nothing was heard: back to rest
        #expect(model.state == .idle && model.labelText.isEmpty)
    }

    @Test func restingLabelInLiveModeShowsListening() throws {
        let s = session()
        let model = try #require(s.overlay?.model)
        liveState(s, true)
        label(s, "Listening")
        #expect(model.state == .listening && model.labelText == "Listening")
        liveState(s, false)
        #expect(model.state == .idle)
        label(s, "Thinking")
        label(s, "Listening")
        #expect(model.state == .idle && model.labelText.isEmpty)
    }

    /// The app's stall stop closes the mic before the brain says Live is
    /// off: the app's answer wins, so the pill does not claim it still hears.
    @Test func theAppsClosedMicrophoneWinsOverLiveStillOn() throws {
        let s = session()
        let model = try #require(s.overlay?.model)
        var open = true
        s.microphoneOpen = { open }
        liveState(s, true)
        label(s, "Listening")
        #expect(model.state == .listening)
        open = false  // Live ended on the app side, brain not told yet
        label(s, "Thinking")
        label(s, "Listening")
        #expect(s.live != nil)
        #expect(model.state == .idle && model.labelText.isEmpty)
    }

    /// The label still ends the task on the client, whatever the companion shows.
    @Test func restingLabelStillEndsPlanningWithTheMicrophoneClosed() {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        let s = ClientSession(config: cfg, overlay: OverlayController())
        label(s, "Thinking")
        #expect(s.acceptsTakeover)
        label(s, "Listening")
        #expect(!s.acceptsTakeover)
    }
}
