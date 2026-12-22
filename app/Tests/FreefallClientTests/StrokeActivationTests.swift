import Foundation
import FreefallCore
import Testing

@testable import FreefallClient

/// Drive mode brings the app that takes a stroke's press forward first:
/// Firefox took the press as "come forward" and the stroke drew nothing.
struct StrokeActivationTests {
    @Test func holdAndDragStartStrokes() {
        #expect(Executor.startsStroke(.holdMouse(button: .left)))
        #expect(Executor.startsStroke(.drag(x1: 1, y1: 2, x2: 3, y2: 4)))
        #expect(!Executor.startsStroke(.move(x: 1, y: 2)))
        #expect(!Executor.startsStroke(.releaseMouse))
    }

    /// Private mode: the shared app, brought forward, then the stroke goes on.
    func executor(front: @escaping () -> pid_t?) -> (Executor, () -> [pid_t]) {
        let e = Executor(mode: .drive)
        e.targetApp = "Shared"
        e.restrictClicksToTarget = true
        e.boundTarget = { ProcessIdentity(pid: 4242, startSec: 1, startUsec: 0) }
        e.frontmostPID = front
        e.frontmostWait = 0.05
        let lock = NSLock()
        var asked: [pid_t] = []
        e.activateApp = { pid in lock.withLock { asked.append(pid) } }
        return (e, { lock.withLock { asked } })
    }

    @Test func theSharedAppComesForwardBeforeThePress() {
        var front: pid_t = 1
        let (e, asked) = executor(front: { front })
        e.activateApp = { front = $0 }  // comes forward at once
        #expect(e.bringForward([]) == nil)
        #expect(front == 4242)
        _ = asked
    }

    @Test func noPressWhenTheAppStaysBehindOrTheUserStopped() {
        let (e, asked) = executor(front: { 1 })
        #expect(e.bringForward([]) == Executor.notForward)
        #expect(asked() == [4242])
        e.stillCurrent = { false }
        #expect(e.bringForward([]) == "stopped")
    }

    @Test func nothingToDoWhenTheAppIsAlreadyInFront() {
        let (e, asked) = executor(front: { 4242 })
        #expect(e.bringForward([]) == nil)
        #expect(asked().isEmpty)
    }
}
