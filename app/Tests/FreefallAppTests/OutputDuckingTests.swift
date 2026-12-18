import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

final class FakeOutput: OutputVolume {
    var defaultOutput: UInt32? = 1
    var levels: [UInt32: Float] = [1: 0.8, 2: 0.7]
    var muted: Bool? = false
    var canObserve = true
    var writable = true
    var delayWrites = false
    var routed: (() -> Void)?
    var writes: [Float] = []
    var roundDown: Float = 0

    func isMuted(_ device: UInt32) -> Bool? { muted }
    func volume(_ device: UInt32) -> Float? { levels[device] }
    func setVolume(_ value: Float, on device: UInt32) -> Bool {
        guard writable else { return false }
        writes.append(value)
        if !delayWrites { levels[device] = value - roundDown }
        return true
    }
    func observeRoute(_ changed: @escaping () -> Void) -> (() -> Void)? {
        guard canObserve else { return nil }
        routed = changed
        return { self.routed = nil }
    }
}

@Test func duckingDefaultsOffAndSurvivesSettingsRoundTrip() throws {
    for data in ["{}", #"{"talkVolumeLimit":-1}"#, #"{"talkVolumeLimit":"25"}"#] {
        let settings = try JSONDecoder().decode(CompanionSettings.self, from: Data(data.utf8))
        #expect(settings.talkVolumeLimit == nil)
    }
    var settings = CompanionSettings()
    settings.talkVolumeLimit = 25
    let data = try JSONEncoder().encode(settings)
    #expect(try JSONDecoder().decode(CompanionSettings.self, from: data) == settings)
}

@Test func duckingSkipsMutedQuietUnknownAndReadOnlyDevices() {
    let output = FakeOutput()
    let duck = OutputDucking(output)
    duck.begin(limit: nil)
    output.muted = true
    duck.begin(limit: 25)
    output.muted = nil
    duck.begin(limit: 25)
    output.muted = false
    output.levels[1] = 0.1
    duck.begin(limit: 25)
    output.defaultOutput = nil
    duck.begin(limit: 25)
    output.defaultOutput = 2
    output.canObserve = false
    duck.begin(limit: 25)
    output.canObserve = true
    output.writable = false
    duck.begin(limit: 25)
    #expect(output.routed == nil)
    #expect(output.writes.isEmpty)
}

@Test func duckingRestoresOriginalDeviceOnceAndIgnoresStaleRouteCallbacks() {
    let output = FakeOutput()
    let duck = OutputDucking(output)
    output.roundDown = 0.002
    duck.begin(limit: 25)
    output.roundDown = 0
    duck.begin(limit: 10)
    let old = output.routed
    output.defaultOutput = 2
    old?()
    #expect(output.levels == [1: 0.8, 2: 0.7])
    #expect(output.routed == nil)
    duck.begin(limit: 50)
    old?()
    #expect(output.levels[2] == 0.5)
    duck.end()
    duck.end()
    #expect(output.writes == [0.25, 0.8, 0.5, 0.7])
}

@Test func duckingRespectsManualVolumeAndMuteChanges() {
    let output = FakeOutput()
    let duck = OutputDucking(output)
    duck.begin(limit: 25)
    output.levels[1] = 0.4
    output.muted = true
    duck.end()
    #expect(output.levels[1] == 0.4)
    #expect(output.muted == true)
    #expect(output.routed == nil)
}

@Test func duckingQueuesRestoreAfterADelayedWriteOnShortPress() {
    let output = FakeOutput()
    output.delayWrites = true
    let duck = OutputDucking(output)
    duck.begin(limit: 25)
    duck.end()
    #expect(output.writes == [0.25, 0.8])
}

@Test func duckingDoesNotTouchReplacementWhenOriginalDeviceDisappears() {
    let output = FakeOutput()
    let duck = OutputDucking(output)
    duck.begin(limit: 25)
    output.levels[1] = nil
    output.defaultOutput = 2
    output.routed?()
    #expect(output.levels[2] == 0.7)
    #expect(output.writes == [0.25])
    #expect(output.routed == nil)
}

@Test func duckingPreservesManualChangesWhileTheOutputWriteIsPending() {
    let output = FakeOutput()
    output.delayWrites = true
    let duck = OutputDucking(output)
    duck.begin(limit: 25)
    output.levels[1] = 0.55
    duck.end()
    #expect(output.writes == [0.25])
    #expect(output.levels[1] == 0.55)
}
