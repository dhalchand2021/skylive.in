import Foundation
import Testing
@testable import FreefallClient

/// Whole screen: which app the element table and the focus read come from.
@Suite struct WorkingAppTests {
    let me: pid_t = 1, editor: pid_t = 10, calculator: pid_t = 20, safari: pid_t = 30

    @Test func theAppJustActedInEvenWhenItIsBehind() {
        // Background opened Calculator behind the editor: keep reading Calculator.
        #expect(ClientSession.workingApp(lastPID: calculator, actedAgo: 2, front: editor, frontAtAction: editor, me: me) == calculator)
        // Or it came to the front.
        #expect(ClientSession.workingApp(lastPID: calculator, actedAgo: 2, front: calculator, frontAtAction: calculator, me: me) == calculator)
    }

    @Test func followsTheUserToAnotherApp() {
        // The user brought Safari forward after the last action in Calculator.
        #expect(ClientSession.workingApp(lastPID: calculator, actedAgo: 2, front: safari, frontAtAction: editor, me: me) == nil)
    }

    @Test func freefallsOwnWindowDoesNotCountAsASwitch() {
        #expect(ClientSession.workingApp(lastPID: calculator, actedAgo: 2, front: me, frontAtAction: editor, me: me) == calculator)
        #expect(ClientSession.workingApp(lastPID: me, actedAgo: 2, front: editor, frontAtAction: editor, me: me) == nil)
    }

    @Test func expiresAfterThirtySecondsOrWithoutAnAction() {
        #expect(ClientSession.workingApp(lastPID: calculator, actedAgo: 31, front: editor, frontAtAction: editor, me: me) == nil)
        #expect(ClientSession.workingApp(lastPID: nil, actedAgo: 2, front: editor, frontAtAction: editor, me: me) == nil)
        #expect(ClientSession.workingApp(lastPID: calculator, actedAgo: .infinity, front: editor, frontAtAction: nil, me: me) == nil)
    }
}
