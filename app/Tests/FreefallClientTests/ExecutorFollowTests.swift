import AppKit
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// While capture follows an app (CaptureFollow), Background input goes to
/// that app, never to the window in front at the point.
@Suite struct ExecutorFollowTests {
    let own = ProcessInfo.processInfo.processIdentifier

    func otherApp() -> pid_t? {
        NSWorkspace.shared.runningApplications.first { $0.processIdentifier != own && !$0.isTerminated }?.processIdentifier
    }

    @Test func backgroundInputGoesToTheFollowedApp() throws {
        let pid = try #require(otherApp())
        let e = Executor(mode: .background)
        e.followPID = pid
        #expect(e.targetPID(at: CGPoint(x: 5, y: 5)) == pid)
        #expect(e.targetPID(at: nil) == pid)
    }

    @Test func aFollowedAppThatQuitIsIgnored() {
        let e = Executor(mode: .background)
        e.followPID = 999_999
        #expect(e.targetPID(at: nil) != 999_999)
    }

    @Test func neverFollowsFreefallItself() {
        let e = Executor(mode: .background)
        e.followPID = own
        #expect(e.targetPID(at: nil) != own)
    }

    @Test func theUsersSharedAppStillWins() throws {
        let pid = try #require(otherApp())
        let e = Executor(mode: .background, targetApp: "no such app \(UUID())")
        e.followPID = pid
        #expect(e.targetPID(at: nil) == nil)  // Private mode's app only
    }
}
