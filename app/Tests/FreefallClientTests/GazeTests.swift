import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@Suite struct GazeTests {
    let map = Mapping(shotW: 400, shotH: 200,
                      display: DisplayGeometry(id: 3, x: -800, y: -50, widthPt: 800, heightPt: 400, scale: 2))

    @Test func offUnlessSelectedAndNegotiated() throws {
        let cfg = SessionConfig()
        #expect(cfg.gazeSource == .off)
        #expect(!ClientSession(config: cfg).capabilities.contains("gaze"))
        let meta = FrameMeta(seq: 1, width: 400, height: 200, display: 3, scale: 2, changedRect: [])
        #expect(!String(decoding: try JSONEncoder().encode(meta), as: UTF8.self).contains("gaze"))
        var requested = cfg
        requested.gazeSource = .beam
        let session = ClientSession(config: requested)
        #expect(session.capabilities.contains("gaze"))
        var status = ""
        session.events.gazeStatus = { status = $0 }
        let reply = Envelope(type: EventType.sessionCreated, ts: 0, data: ["session": "s1", "brain": "older"])
        session.negotiateGaze(try reply.payload(SessionCreated.self))
        #expect(session.gazeReader == nil)
        #expect(status.contains("Update"))
    }

    @MainActor @Test(arguments: [GazeSource.beam, .fovea, .udp])
    func gazeCoexistsWithDrawingAndRequiresCapture(_ source: GazeSource) {
        var cfg = SessionConfig()
        cfg.gazeSource = source
        let caps = ClientSession(config: cfg, overlay: OverlayController()).capabilities
        #expect(caps.contains("gaze") && caps.contains("draw") && caps.contains("draw.visible"))
        cfg.captureEnabled = false
        #expect(!ClientSession(config: cfg).capabilities.contains("gaze"))
    }

    @MainActor @Test func aBriefPrivacyHoldStopsGazeBeforeItIsReported() async {
        var cfg = SessionConfig()
        cfg.gazeSource = .udp
        let s = ClientSession(config: cfg)
        s.gazeFrame = CapturedFrame(jpeg: Data(), seq: 1, ts: 1, width: 400, height: 200, display: map.display)
        let capture = s.newCapturer()
        capture.secureFields = { _ in .hold(.noBounds) }
        #expect(capture.maskFields(.screen(front: nil)) == nil)
        await withCheckedContinuation { continuation in
            DispatchQueue.main.async { continuation.resume() }
        }
        #expect(s.gazeFrame == nil)
        #expect(capture.holdReported == nil)
    }

    @Test func globalToRetinaCropAndFreshness() throws {
        let sample = try #require(GazeSample("[10,-400,150]"))
        #expect(sample.pixel(in: map, now: 10.1, mask: nil) { nil } == [200, 100, 16])
        #expect(sample.pixel(in: map, now: 10.5, mask: nil) { nil } == nil)
        #expect(sample.pixel(in: map, now: 9, mask: nil) { nil } == nil)
        #expect(GazeSample("[10,0,150]")?.pixel(in: map, now: 10, mask: nil) { nil } == nil)
        #expect(GazeSample("[]") == nil)
        #expect(GazeSample("[10,1,true]") == nil)
        #expect(GazeSample("[10,NaN,0]") == nil)
    }

    @Test func sizeChangesApplyWithoutReconnectingAndUseTheCurrentCrop() throws {
        let cfg = SessionConfig()
        #expect(!cfg.showGazeCircle && cfg.gazeRadius == 16)
        let session = ClientSession(config: cfg)
        session.setGazeCircle(show: true, radius: 250)
        #expect(session.showGazeCircle && session.gazeRadius == 64)
        session.setGazeCircle(show: false, radius: -1)
        #expect(!session.showGazeCircle && session.gazeRadius == 8)
        let bounds = GazePreview.bounds([200, 100, 32], in: map, mainHeight: 1000)
        #expect(bounds.width == 128 && bounds.height == 128)
        #expect(bounds.midX == -399 && bounds.midY == 849)
    }

    @Test func privateModeNeedsVisibleWindowAndRoomForWholeRing() throws {
        let sample = try #require(GazeSample("[10,-400,150]"))
        let visible = StackedWindow(x: -800, y: -50, w: 800, h: 400, isTarget: true)
        let other = StackedWindow(x: -410, y: 140, w: 40, h: 40, isTarget: false)
        let inside = [[100, 50, 200, 100]]
        #expect(sample.pixel(in: map, now: 10, mask: inside) { [visible] } == [200, 100, 16])
        #expect(sample.pixel(in: map, now: 10, mask: inside, radius: 64) { [visible] } == nil)
        #expect(sample.pixel(in: map, now: 10, mask: inside, radius: 32) { [visible] } == [200, 100, 32])
        #expect(sample.pixel(in: map, now: 10, mask: inside) { [other, visible] } == nil)
        #expect(sample.pixel(in: map, now: 10, mask: inside) { nil } == nil)
        #expect(sample.pixel(in: map, now: 10, mask: [[0, 0, 210, 200]]) { [visible] } == nil)
        #expect(sample.pixel(in: map, now: 10, mask: [[0, 0, 100, 200], [300, 0, 100, 200]]) { [visible] } == nil)
        #expect(sample.pixel(in: map, now: 10, mask: []) { [visible] } == nil)
    }
}
