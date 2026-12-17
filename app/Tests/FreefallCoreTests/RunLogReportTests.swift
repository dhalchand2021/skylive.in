import FreefallCore
import Testing

@Suite struct RunLogReportTests {
    let hint = "Run log may be incomplete. Check free disk space and write permissions for the log folder."

    @Test(arguments: ["run log stopped: cannot write ", "run log may be incomplete: cannot close "], ["\n", "\r\n"])
    func theReportKeepsOnlyTheHint(prefix: String, newline: String) {
        let warning = prefix + "private folder/run.jsonl: private OS message"
        let log = ["brain listening", warning, "task 7 done: private summary"].joined(separator: newline)
        let result = DiagnosticReport.safeLines(log, secrets: [])
        #expect(result.lines == ["brain listening", hint, "task 7 done"])
        #expect(result.left == 0)
    }

    @Test(arguments: ["", "    ", "\t"])
    func aWarningCannotBeCopiedByTracebackHandling(indent: String) {
        let result = DiagnosticReport.safeLines("""
            Traceback (most recent call last):
            \(indent)run log stopped: cannot write private-folder/run.jsonl: private OS message
            task 8 done: private summary
            """, secrets: [])
        #expect(result.lines == ["Traceback (most recent call last):", hint, "task 8 done"])
    }

    @Test(arguments: ["", "  ", "\t "])
    func aWarningAfterACarriageReturnReplacesTheWholeLine(indent: String) {
        let log = "provider ready\r\(indent)run log may be incomplete: cannot close private.jsonl: private reason"
        #expect(DiagnosticReport.safeLines(log, secrets: []).lines == [hint])
    }

    @Test func similarLinesStayOut() {
        let result = DiagnosticReport.safeLines("""
            run log stopped: cannot write
            run log may be incomplete: cannot close
            run log stopped: cannot read private.jsonl
              run log stopped: cannot write private.jsonl
            task 1 done: run log stopped: cannot write private.jsonl
            """, secrets: [])
        #expect(result.lines == ["task 1 done"] && result.left == 4)
    }

    @Test func theHintCountsTowardsTheLimit() {
        let result = DiagnosticReport.safeLines("""
            brain listening
            run log stopped: cannot write private.jsonl: private reason
            task 9 done: private summary
            """, secrets: [], limit: 2)
        #expect(result.lines == [hint, "task 9 done"])
        #expect(result.left == 1)
    }
}
