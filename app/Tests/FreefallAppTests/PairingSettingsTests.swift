import AppKit
import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

private final class MemoryDefaults: UserDefaults {
    private var values: [String: Any] = [:]
    init() { super.init(suiteName: "freefall.tests.pairing-memory")! }
    override func object(forKey key: String) -> Any? { values[key] }
    override func set(_ value: Any?, forKey key: String) { values[key] = value }
    override func string(forKey key: String) -> String? { values[key] as? String }
    override func bool(forKey key: String) -> Bool { values[key] as? Bool ?? false }
}

@MainActor
@Test func pairingStateAppliesEventsAndStaysOffByDefault() {
    let state = AppState(store: MemoryDefaults())
    #expect(!state.pairingOn && state.pairingDevices.isEmpty && state.pairingURL == nil)
    #expect(state.pairingIndicatorNote == nil)
    let on = PairingUpdated(on: true, address: "http://192.168.1.20:51234",
                            pair_url: "http://192.168.1.20:51234/pair#token", expires_in: 600,
                            devices: [PairingDevice(id: "d1", name: "Alice's phone")])
    state.applyPairing(on)
    #expect(state.pairingOn && state.pairingAddress == "http://192.168.1.20:51234")
    #expect(state.pairingURL == "http://192.168.1.20:51234/pair#token" && state.pairingExpiresIn == 600)
    #expect(state.pairingDevices == [PairingDevice(id: "d1", name: "Alice's phone")])
    #expect(state.pairingCodeValid(at: Date()) && !state.pairingCodeValid(at: Date().addingTimeInterval(601)))
    #expect(state.pairingIndicatorNote == "Phone access on, 1 paired")
    // The brain turning pairing off (e.g. Esc twice) also clears our wanted-on state.
    state.wantsPairing = true
    state.applyPairing(PairingUpdated(on: false))
    #expect(!state.pairingOn && state.pairingURL == nil && state.pairingDevices.isEmpty)
    #expect(!state.wantsPairing && state.pairingCodeValid(at: Date()) == false)
    #expect(state.pairingIndicatorNote == nil)

    // Turning it on while not connected asks to connect; turning it off with no session stays off.
    state.status = .connecting
    state.setPairing(true)
    #expect(state.wantsPairing)
    // Refreshing the one-time code keeps phone access wanted and paired devices.
    state.refreshPairingCode()
    #expect(state.wantsPairing)
    state.session = nil
    state.status = .off
    state.setPairing(false)
    #expect(!state.wantsPairing && !state.pairingOn)
    // A stale on state clears when there is no connected session to ask.
    state.applyPairing(PairingUpdated(on: true, pair_url: "http://192.168.1.20:51234/pair#token"))
    state.status = .connecting
    state.setPairing(false)
    #expect(!state.pairingOn && state.pairingURL == nil)
    state.revokePairingDevice("missing")  // no session: safe no-op
}

@MainActor
@Test func pairingQRCodeRendersTheURLAndMenuBarBadge() {
    let image = PairingQR.image("http://192.168.1.20:51234/pair#token")
    #expect(image != nil && image!.size.width > 100 && image!.size.height > 100)
    // The menu bar bears a colored badge while phone access is on.
    #expect(StatusIcon.image(running: false).isTemplate)
    #expect(!StatusIcon.image(running: false, phone: true).isTemplate)
    #expect(!StatusIcon.image(running: true, phone: true).isTemplate)
}

@MainActor
@Test func pairingCodeStaysHiddenAfterUseBetweenTimelineTicks() {
    let state = AppState(store: MemoryDefaults())
    let phone = PairingDevice(id: "d1", name: "Alice's phone")
    state.applyPairing(PairingUpdated(on: true, address: "http://192.168.1.20:51234",
                                      pair_url: "http://192.168.1.20:51234/pair#used", expires_in: 600,
                                      devices: []))
    let previousTick = Date().addingTimeInterval(-0.5)
    // The device update reports the code used up: a Timeline date from before it still must not reveal it.
    state.applyPairing(PairingUpdated(on: true, address: "http://192.168.1.20:51234",
                                      pair_url: "http://192.168.1.20:51234/pair#used", expires_in: 0,
                                      devices: [phone]))
    #expect(state.pairingExpiresIn == 0 && state.pairingDevices == [phone])
    #expect(!state.pairingCodeValid(at: previousTick) && !state.pairingCodeValid(at: Date()))
    // Rotating the code gives a fresh 600 s code without dropping the paired phone.
    state.applyPairing(PairingUpdated(on: true, address: "http://192.168.1.20:51234",
                                      pair_url: "http://192.168.1.20:51234/pair#fresh", expires_in: 600,
                                      devices: state.pairingDevices))
    #expect(state.pairingExpiresIn == 600 && state.pairingDevices == [phone])
    #expect(state.pairingCodeValid(at: Date()))
}
