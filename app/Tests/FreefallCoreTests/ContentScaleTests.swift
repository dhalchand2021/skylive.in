import Foundation
import Testing
@testable import FreefallCore

/// Proves that an app's own UI zoom can be undone from geometry alone.
///
/// The numbers come from real measurements (Feishu/Lark at 110% zoom and an
/// embedded web view at 125%), so the tests double as a record of what the
/// Accessibility API actually reports.
@Suite struct ContentScaleTests {
    /// Feishu at 110%: the window frame is real, the content root group is the
    /// zoomed web content reported around the screen origin.
    private let feishuWindow = ScaleRect(x: 0, y: 30, w: 3440, h: 1328)
    private let feishuContent = ScaleRect(x: 0, y: 27, w: 3127, h: 1207)

    /// A maximized window flush with the screen origin: there is no overhang to
    /// prove a scale, so only the weak evidence path can.
    private let flushWindow = ScaleRect(x: 0, y: 0, w: 2000, h: 1000)
    private let flushContent = ScaleRect(x: 0, y: 0, w: 2000 / 1.1, h: 1000 / 1.1)

    @Test func scaledContentRootProvesFeishu110Percent() {
        guard let k = ContentScale.windowRoot(feishuContent, window: feishuWindow) else {
            Issue.record("a 110% content root must prove its scale")
            return
        }
        #expect(abs(k - 1.1) < 0.01)
        // Once scaled, the content root's left and bottom edges sit on the window's.
        let mapped = feishuContent.scaled(k)
        #expect(abs(mapped.x - feishuWindow.x) <= ContentScale.tolerance(at: feishuWindow.x))
        #expect(abs(mapped.bottom - feishuWindow.bottom) <= ContentScale.tolerance(at: feishuWindow.bottom))
    }

    @Test func unscaledContentIsLeftAlone() {
        let window = ScaleRect(x: 0, y: 30, w: 3440, h: 1328)
        let content = ScaleRect(x: 0, y: 30, w: 3440, h: 1298)  // k = 1
        #expect(ContentScale.windowRoot(content, window: window) == nil)
    }

    @Test func scaleOutsideTheAllowedRangeIsRejected() {
        let window = ScaleRect(x: 0, y: 0, w: 1000, h: 800)
        #expect(ContentScale.windowRoot(ScaleRect(x: 0, y: 0, w: 100, h: 100), window: window) == nil)  // k = 10
        let tiny = ScaleRect(x: 0, y: 0, w: 200, h: 200)
        #expect(ContentScale.windowRoot(ScaleRect(x: 0, y: 0, w: 1000, h: 800), window: tiny) == nil)  // k = 0.2
    }

    @Test func framesTooSmallToCompareAreRejected() {
        let window = ScaleRect(x: 0, y: 0, w: 1000, h: 800)
        #expect(ContentScale.windowRoot(ScaleRect(x: 0, y: 0, w: 50, h: 50), window: window) == nil)
        #expect(ContentScale.windowRoot(ScaleRect(x: 0, y: 0, w: 1000, h: 800),
                                       window: ScaleRect(x: 0, y: 0, w: 100, h: 100)) == nil)
    }

    @Test func contentRootMayStartBelowTheWindowTop() {
        let k = 1.1
        // A native title bar of 30 pt still leaves the content root aligned.
        let f = ScaleRect(x: 0, y: 60 / k, w: 3440 / k, h: 1298 / k)
        #expect(ContentScale.windowRoot(f, window: feishuWindow) != nil)
        // A title bar taller than the allowance is not a content root.
        let tooLow = ScaleRect(x: 0, y: 95 / k, w: 3440 / k, h: 1263 / k)
        #expect(ContentScale.windowRoot(tooLow, window: feishuWindow) == nil)
    }

    @Test func misalignedEdgesBreakTheProof() {
        #expect(ContentScale.windowRoot(ScaleRect(x: 10, y: 27, w: 3127, h: 1207),
                                       window: feishuWindow) == nil)  // left edge off
        #expect(ContentScale.windowRoot(ScaleRect(x: 0, y: 27, w: 3127, h: 1197),
                                       window: feishuWindow) == nil)  // bottom edge off
        // Inside the tolerance the content still lines up.
        #expect(ContentScale.windowRoot(ScaleRect(x: 1, y: 27, w: 3127, h: 1207),
                                       window: feishuWindow) != nil)
    }

    @Test func zoomedOutContentIsProvenToo() {
        // At 80% zoom the reported content is larger than the window it lives in.
        let window = ScaleRect(x: 0, y: 0, w: 1000, h: 800)
        let content = ScaleRect(x: 0, y: 0, w: 1250, h: 1000)
        guard let k = ContentScale.windowRoot(content, window: window) else {
            Issue.record("a zoomed-out content root must prove its scale")
            return
        }
        #expect(abs(k - 0.8) < 0.001)
    }

    @Test func aFlushWindowFallsBackToWeakEvidence() {
        guard let k = ContentScale.windowRoot(flushContent, window: flushWindow) else {
            Issue.record("a flush window with matching geometry must still prove its scale")
            return
        }
        #expect(abs(k - 1.1) < 0.001)
    }

    @Test func siblingInTheGutterRefutesAFlushWindowRoot() {
        // An inspector column beside the content: the candidate is one pane,
        // not the whole window.
        let inspector = ScaleRect(x: 1850, y: 100, w: 100, h: 200)
        #expect(ContentScale.windowRoot(flushContent, window: flushWindow, siblings: { [inspector] }) == nil)
        // Without a native view in the gutter the scale survives.
        #expect(ContentScale.windowRoot(flushContent, window: flushWindow) != nil)
    }

    @Test func weakEvidenceOnlyAppliesNearTheWindowRoot() {
        #expect(ContentScale.windowRoot(flushContent, window: flushWindow, depth: 2) != nil)
        #expect(ContentScale.windowRoot(flushContent, window: flushWindow, depth: 3) == nil)
    }

    @Test func weakEvidenceNeedsFivePercentDeviation() {
        let barely = ScaleRect(x: 0, y: 0, w: 2000 / 1.03, h: 1000 / 1.03)
        #expect(ContentScale.windowRoot(barely, window: flushWindow) == nil)
        let enough = ScaleRect(x: 0, y: 0, w: 2000 / 1.06, h: 1000 / 1.06)
        guard let k = ContentScale.windowRoot(enough, window: flushWindow) else {
            Issue.record("a 6% deviation is enough weak evidence")
            return
        }
        #expect(abs(k - 1.06) < 0.001)
    }

    @Test func siblingsAreOnlyConsultedWhenTheEvidenceIsWeak() {
        var calls = 0
        let k = ContentScale.windowRoot(feishuContent, window: feishuWindow) {
            calls += 1
            return []
        }
        #expect(k != nil)
        #expect(calls == 0)  // the overhang already proved the scale
    }

    @Test func embeddedWebAreaProvesItsHostScale() {
        let host = ScaleRect(x: 492, y: 44, w: 1211, h: 978)
        let web = ScaleRect(x: 393, y: 34, w: 970, h: 784)
        guard let k = ContentScale.embedded(web: web, host: host) else {
            Issue.record("an embedded web area must prove its scale")
            return
        }
        #expect(abs(k - 1.248) < 0.01)
        // Scaled, the web area's top-left corner sits on its native host.
        let mapped = web.scaled(k)
        #expect(abs(mapped.x - host.x) <= ContentScale.tolerance(at: host.x))
        #expect(abs(mapped.y - host.y) <= ContentScale.tolerance(at: host.y))
        #expect(abs(mapped.bottom - host.bottom) <= ContentScale.tolerance(at: host.bottom))
    }

    @Test func embeddedWebAreaMustLineUpWithItsHost() {
        let host = ScaleRect(x: 492, y: 44, w: 1211, h: 978)
        #expect(ContentScale.embedded(web: ScaleRect(x: 500, y: 34, w: 970, h: 784), host: host) == nil)  // left
        #expect(ContentScale.embedded(web: ScaleRect(x: 393, y: 34, w: 970, h: 900), host: host) == nil)  // bottom
        // A host too small to compare proves nothing.
        #expect(ContentScale.embedded(web: ScaleRect(x: 393, y: 34, w: 970, h: 784),
                                     host: ScaleRect(x: 492, y: 44, w: 199, h: 978)) == nil)
    }

    @Test func overhangNeedsMoreThanOneAndAHalfPoints() {
        let container = ScaleRect(x: 0, y: 0, w: 100, h: 100)
        #expect(!ContentScale.sticksOut(ScaleRect(x: 0, y: 0, w: 100, h: 100), of: container))
        #expect(!ContentScale.sticksOut(ScaleRect(x: -1.5, y: 0, w: 100, h: 100), of: container))  // exactly the allowance
        #expect(ContentScale.sticksOut(ScaleRect(x: -1.6, y: 0, w: 100, h: 100), of: container))  // left
        #expect(ContentScale.sticksOut(ScaleRect(x: 0, y: -1.6, w: 100, h: 100), of: container))  // top
        #expect(ContentScale.sticksOut(ScaleRect(x: 0, y: 0, w: 101.6, h: 100), of: container))  // right
        #expect(ContentScale.sticksOut(ScaleRect(x: 0, y: 0, w: 100, h: 101.6), of: container))  // bottom
    }

    @Test func gutterOccupancyIgnoresTinyViewsAndAncestors() {
        let window = ScaleRect(x: 0, y: 0, w: 1200, h: 900)
        let candidate = ScaleRect(x: 0, y: 0, w: 1000, h: 800)
        #expect(ContentScale.gutterOccupied(candidate: candidate, window: window,
                                             siblings: [ScaleRect(x: 1000, y: 0, w: 50, h: 50)]))
        // A traffic-light-sized view does not fill the gutter.
        #expect(!ContentScale.gutterOccupied(candidate: candidate, window: window,
                                              siblings: [ScaleRect(x: 1000, y: 0, w: 10, h: 10)]))
        // An ancestor that encloses the candidate says nothing about the gutters.
        #expect(!ContentScale.gutterOccupied(candidate: candidate, window: window, siblings: [window]))
        // The bottom strip counts as a gutter too.
        #expect(ContentScale.gutterOccupied(candidate: candidate, window: window,
                                             siblings: [ScaleRect(x: 0, y: 800, w: 1200, h: 50)]))
    }

    @Test func toleranceGrowsWithTheCoordinate() {
        #expect(ContentScale.tolerance(at: 0) == 2.5)
        #expect(abs(ContentScale.tolerance(at: 100) - 2.6) < 1e-9)
        #expect(abs(ContentScale.tolerance(at: 1000) - 3.5) < 1e-9)
        #expect(abs(ContentScale.tolerance(at: -500) - 3.0) < 1e-9)
    }

    @Test func scaledMultipliesOriginAndSize() {
        let r = ScaleRect(x: 10, y: 20, w: 30, h: 40)
        #expect(r.scaled(2) == ScaleRect(x: 20, y: 40, w: 60, h: 80))
        #expect(r.scaled(0.5) == ScaleRect(x: 5, y: 10, w: 15, h: 20))
        let zoomed = r.scaled(1.1)
        #expect(abs(zoomed.x - 11) < 1e-9 && abs(zoomed.y - 22) < 1e-9)
        #expect(abs(zoomed.w - 33) < 1e-9 && abs(zoomed.h - 44) < 1e-9)
        // The origin moves with the size: zoomed content shrinks towards (0, 0).
        #expect(abs(zoomed.x / zoomed.w - r.x / r.w) < 1e-12)
    }

    @Test func rectanglesKnowWhenTheyAreEmptyOrBroken() {
        #expect(!ScaleRect(x: 0, y: 0, w: 10, h: 10).isEmpty)
        #expect(ScaleRect(x: 0, y: 0, w: 0, h: 10).isEmpty)
        #expect(ScaleRect(x: 0, y: 0, w: 10, h: -1).isEmpty)
        #expect(ScaleRect(x: 0, y: 0, w: 10, h: 10).isFiniteRect)
        #expect(!ScaleRect(x: .nan, y: 0, w: 10, h: 10).isFiniteRect)
        #expect(!ScaleRect(x: 0, y: 0, w: .infinity, h: 10).isFiniteRect)
        #expect(ScaleRect(x: 0, y: 0, w: 10, h: 10).right == 10)
        #expect(ScaleRect(x: 0, y: 0, w: 10, h: 10).bottom == 10)
    }
}
