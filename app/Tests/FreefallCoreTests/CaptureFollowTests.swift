import Testing
@testable import FreefallCore

/// Background on the whole screen follows an app opened behind other windows
/// (a click meant for TextEdit once fell on the browser window in front).
@Suite struct CaptureFollowTests {
    @Test func followsAnOpenedAppBehindTheFrontWindow() {
        #expect(CaptureFollow.shouldFollow(mode: .background, capture: .screen, sharedApp: nil, openedPID: 42, frontmostPID: 7))
    }

    @Test func doesNotFollowTheAppInFront() {
        #expect(!CaptureFollow.shouldFollow(mode: .background, capture: .screen, sharedApp: nil, openedPID: 42, frontmostPID: 42))
    }

    @Test func onlyBackgroundModeOnTheWholeScreen() {
        for mode in [InputMode.drive, .dryRun, .guide] {
            #expect(!CaptureFollow.shouldFollow(mode: mode, capture: .screen, sharedApp: nil, openedPID: 42, frontmostPID: 7))
        }
        // Private mode keeps the user's shared app.
        #expect(!CaptureFollow.shouldFollow(mode: .background, capture: .app, sharedApp: "Notes", openedPID: 42, frontmostPID: 7))
        #expect(!CaptureFollow.shouldFollow(mode: .background, capture: .screen, sharedApp: "Notes", openedPID: 42, frontmostPID: 7))
        #expect(!CaptureFollow.shouldFollow(mode: .background, capture: .screen, sharedApp: nil, openedPID: nil, frontmostPID: 7))
    }

    @Test func endsWhenTheBrainIsIdleAgain() {
        #expect(CaptureFollow.ends(label: "Listening"))
        for label in ["Thinking", "Working", "Waiting for you", "Paused"] { #expect(!CaptureFollow.ends(label: label)) }
    }

    @Test func pointerLinesFromTheOldViewAreStale() {
        #expect(CaptureFollow.predates(frameSeq: 10, followFrom: 10))
        #expect(CaptureFollow.predates(frameSeq: 3, followFrom: 10))
        #expect(CaptureFollow.predates(frameSeq: nil, followFrom: 10))
        #expect(!CaptureFollow.predates(frameSeq: 11, followFrom: 10))
        #expect(!CaptureFollow.predates(frameSeq: 3, followFrom: nil))  // not following
    }
}
