import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@Suite struct PairingClientTests {
    @Test func pairingUpdatedEventReachesSessionCallback() throws {
        let s = ClientSession(config: SessionConfig())
        var got: [PairingUpdated] = []
        s.events.pairing = { got.append($0) }
        let updated = PairingUpdated(on: true, address: "http://127.0.0.1:51234",
                                     pair_url: "http://127.0.0.1:51234/pair#secret", expires_in: 600,
                                     devices: [PairingDevice(id: "a1b2c3d4", name: "Phone")])
        let env = Envelope(type: EventType.pairingUpdated, ts: 0, data: try JSONValue.from(updated))
        s.handle(env)
        #expect(got == [updated])
        let off = PairingUpdated(on: false)
        s.handle(Envelope(type: EventType.pairingUpdated, ts: 1, data: try JSONValue.from(off)))
        #expect(got.last == off && got.last?.devices == [])
    }
}
