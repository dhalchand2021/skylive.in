import Foundation
import Testing
@testable import FreefallCore

@Suite struct DiagnosticReportTests {
    /// A finished task's summary is model text about the screen and never goes
    /// into the report, whatever line endings the log uses.
    @Test func aCRLFLogKeepsOnlyTheAllowedLines() {
        let log = "freefall 0.3.0 brain listening\r\ntask 3 done: the inbox shows a mail from Alice about the merger\r\n"
        let kept = DiagnosticReport.safeLines(log, secrets: [], home: "")
        #expect(!kept.lines.joined().contains("merger"))
        #expect(kept.lines == ["freefall 0.3.0 brain listening", "task 3 done"])
    }

    @Test func anLFLogIsReadTheSameWay() {
        let log = "freefall 0.3.0 brain listening\ntask 3 done: the inbox shows a mail from Alice about the merger\n"
        let kept = DiagnosticReport.safeLines(log, secrets: [], home: "")
        #expect(kept.lines == ["freefall 0.3.0 brain listening", "task 3 done"])
    }
}
