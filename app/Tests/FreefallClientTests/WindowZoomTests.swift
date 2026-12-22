import Foundation
import FreefallCore
import Testing
@testable import FreefallClient

@Suite struct WindowZoomTests {
    let activity = ZoomWindow(id: 42, pid: 7, name: "Activity Monitor",
                              bounds: CGRect(x: -1800, y: 900, width: 900, height: 600))

    @Test func identifiesNamedWindowWithoutZoomWords() {
        let other = ZoomWindow(id: 99, pid: 8, name: "Mail", bounds: activity.bounds)
        let request = "Describe all seven screens and then close the activity monitor."
        #expect(ZoomWindow.matches(request, in: [other, activity]).map(\.id) == [42])
        #expect(ZoomWindow.matches("Read my email", in: [other]).isEmpty)
        #expect(ZoomWindow.matches("Compare Mail and Activity Monitor", in: [other, activity]).count == 2)
        #expect(ZoomWindow.matches(request, in: [activity, activity]).count == 2)
    }

    @Test func cropsToWindowOnLowerMonitor() throws {
        let screens = [
            DisplayGeometry(id: 1, x: -1920, y: -240, widthPt: 1920, heightPt: 1080, scale: 1),
            DisplayGeometry(id: 2, x: -1920, y: 840, widthPt: 1920, heightPt: 1080, scale: 1),
            DisplayGeometry(id: 3, x: 0, y: 0, widthPt: 1080, heightPt: 1920, scale: 2)
        ]
        let layout = try #require(OverviewLayout(screens, maxEdge: 1500))
        let box = try #require(activity.region(layout))
        #expect(box == [54, 564, 462, 312])
        let region = try #require(DetailRegion(.inspect(x: box[0], y: box[1], w: box[2], h: box[3]), layout: layout))
        #expect(region.display.id == 2)
        #expect(region.width == 924 && region.height == 624)
    }

    @Test func nativeCloseUsesCurrentGeometryAndPressOnlyOnce() {
        let moved = ZoomWindow(id: 42, pid: 7, name: activity.name, bounds: activity.bounds.offsetBy(dx: 900, dy: -800))
        var presses = 0
        let result = activity.revalidate(in: [moved], resolve: { live in
            #expect(live.bounds == moved.bounds)
            return { presses += 1; return true }
        }, active: { true })
        #expect(result.ok && result.via == "ax-press" && presses == 1)
    }

    @Test func neverPressesChangedAmbiguousObscuredOrStoppedTargets() {
        let other = ZoomWindow(id: 99, pid: 7, name: activity.name, bounds: activity.bounds)
        let reused = ZoomWindow(id: 42, pid: 8, name: activity.name, bounds: activity.bounds)
        var count = 0
        for list in [[], [other], [activity, other], [reused]] {
            let out = activity.revalidate(in: list, resolve: { _ in { count += 1; return true } }, active: { true })
            #expect(out.error == "close_target_changed")
        }
        let obscured = activity.revalidate(in: [activity], resolve: { _ in nil }, active: { true })
        #expect(obscured.error == "close_button_unverified")
        let stopped = activity.revalidate(in: [activity], resolve: { _ in { count += 1; return true } }, active: { false })
        #expect(stopped.error == "stopped" && count == 0)
        let failed = activity.revalidate(in: [activity], resolve: { _ in { count += 1; return false } }, active: { true })
        #expect(failed.error == "close_press_failed" && count == 1)
    }
}

@Test func offscreenAloneNeverProvesClosure() {
    typealias B = ZoomWindow.CloseBinding
    #expect(B.status(listed: false, minimized: nil, invalid: true) == "retired")
    #expect(B.status(listed: false, minimized: true, invalid: false) == "minimized")
    #expect(B.status(listed: true, minimized: false, invalid: false) == "present")
    #expect(B.status(listed: nil, minimized: nil, invalid: true) == "unavailable")
    #expect(B.status(listed: false, minimized: nil, invalid: false) == "unavailable")
}
