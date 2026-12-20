import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

/// Regression: editing during check A, starting check B, then letting A
/// finish must leave B Checking. A stale completion is ignored entirely
/// and cannot clear or overwrite the newer request (#845).
@Test func staleKeyCheckCompletionLeavesTheNewerCheckActive() throws {
    var run = KeyCheckRun()
    let firstRequest = run.begin()
    let first = try #require(firstRequest)
    #expect(run.checking)
    let duplicate = run.begin()
    #expect(duplicate == nil)

    // Edit during check A: the in-flight request is retired.
    run.retire()
    #expect(!run.checking)
    #expect(run.phase == .idle)

    let secondRequest = run.begin()
    let second = try #require(secondRequest)
    #expect(run.checking)
    #expect(run.requestID == second)

    // Check A finishes after B has started: ignore it completely.
    #expect(!run.isCurrent(first))
    #expect(!run.finish(first, verdict: .valid))
    #expect(run.checking)
    #expect(run.phase == .checking)
    #expect(run.requestID == second)

    #expect(run.finish(second, verdict: .refused))
    #expect(run.phase == .done(.refused))
    #expect(!run.checking)
}

/// A late response after an edit, with no newer check started, must not
/// revive Checking or apply the old verdict.
@Test func staleKeyCheckCompletionAfterAnEditDoesNotApply() throws {
    var run = KeyCheckRun()
    let started = run.begin()
    let id = try #require(started)
    run.retire()
    #expect(!run.finish(id, verdict: .valid))
    #expect(run.phase == .idle)
    #expect(!run.checking)
}
