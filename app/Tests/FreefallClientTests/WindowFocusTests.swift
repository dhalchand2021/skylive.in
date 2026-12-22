import Foundation
import FreefallCore
import Testing
@testable import FreefallClient

@Suite struct WindowFocusTests {
    @Test func ranksTitlesWithoutTakingFocusInDryRun() {
        var raised = ""
        let windows = ["notes.txt — Summer-Planting-Notes", "Summer Planning", "README — Other Project"].map { title in
            WindowFocus.Candidate(title: title) { _ in raised = title; return true }
        }
        func pick(_ text: String, _ mode: InputMode = .drive) -> ExecOutcome {
            WindowFocus.choose(WindowFocus.words(text), from: windows, mode: mode, clock: SessionClock())
        }
        #expect(pick("summer planting", .dryRun).ok && raised.isEmpty)
        #expect(pick("summer").error == "window_ambiguous" && raised.isEmpty)
        #expect(pick("totally unrelated").error == "window_not_found" && raised.isEmpty)
        #expect(pick("summer plating").ok && raised == windows[0].title)
        #expect(pick("summer planning").ok && raised == windows[1].title)
        #expect(pick("summer planting notes").observed == ["open": "window"])
    }

    @Test func stoppedLookupNeverRaisesItsWindow() {
        var raised = false
        let item = WindowFocus.Candidate(title: "Summer notes") { _ in raised = true; return true }
        let out = WindowFocus.choose(["summer"], from: [item], mode: .drive, clock: SessionClock(), isCurrent: { false })
        #expect(out.error == "stopped" && !raised)
    }

    @Test func eachSpokenWordNeedsItsOwnWordInTheTitle() {
        var raised = false
        let short = WindowFocus.Candidate(title: "Grant notes archive") { _ in raised = true; return true }
        for text in ["grant grant notes", "grand grant notes", "grand grand notes"] {
            let out = WindowFocus.choose(WindowFocus.words(text), from: [short], mode: .drive, clock: SessionClock())
            #expect(out.error == "window_not_found" && !raised)
        }
        // Reordered exact words and a one-letter transcription error still match.
        #expect(WindowFocus.score(["grand", "grant", "notes"], title: "Notes — Grant Brand") > 0)
        #expect(WindowFocus.score(["daily", "daill"], title: "Dails Dairy") > 0)
        #expect(WindowFocus.score(["daill", "daily"], title: "Dails Dairy") > 0)
    }

    @Test func stopDuringFocusVerificationEndsTheWait() {
        var current = true
        var reads = 0
        let item = WindowFocus.Candidate(title: "Summer notes") { isCurrent in
            WindowFocus.waitForFocus(isCurrent: isCurrent) {
                reads += 1
                current = false
                return false
            }
        }
        let out = WindowFocus.choose(["summer"], from: [item], mode: .drive, clock: SessionClock(), isCurrent: { current })
        #expect(reads == 1)
        #expect(out.error == "stopped" && !out.ok)
    }

    @Test func titleWordsSurviveWithoutAnAppHint() {
        var raised = ""
        let windows = ["Work", "Work in Progress", "Work in Progress Notes"].map { title in
            WindowFocus.Candidate(title: title) { _ in raised = title; return true }
        }
        let request = WindowFocus.scope("Work in Progress", appNames: [["preview"]])
        #expect(request.app == nil)
        #expect(request.query == ["work", "in", "progress"])
        let result = WindowFocus.choose(request.query, from: windows, mode: .drive, clock: SessionClock())
        #expect(result.ok && raised == "Work in Progress")
    }

    @Test func aSingleWordAppNameCanAlsoBePartOfTheTitle() {
        let apps = [["notes"], ["preview"]]
        let plain = WindowFocus.scope("Summer Notes", appNames: apps)
        #expect(plain.app == nil && plain.query == ["summer", "notes"])
        let scoped = WindowFocus.scope("Summer Notes in Preview", appNames: apps)
        #expect(scoped.app == ["preview"] && scoped.query == plain.query)
    }

    @Test func applicationHintsAreSeparateFromTitleWords() {
        let editor = ["visual", "studio", "code"]
        for phrase in ["reports VS Code", "reports in VSCode", "reports in Visual Studio Code"] {
            let result = WindowFocus.scope(phrase, appNames: [editor, ["code"]])
            #expect(result.query == ["reports"] && result.app == editor)
        }
        let missing = WindowFocus.scope("work in progress [in] Preview", appNames: [editor])
        #expect(missing.query == ["work", "in", "progress"] && missing.app == ["preview"])
        let suffix = WindowFocus.scope("work in progress VS Code", appNames: [editor])
        #expect(suffix.query == ["work", "in", "progress"] && suffix.app == editor)
        let scoped = WindowFocus.scope("work in progress in Preview", appNames: [["preview"]])
        #expect(scoped.query == ["work", "in", "progress"] && scoped.app == ["preview"])
    }

    @Test func modesThatCannotRaiseAWindowRefuseBeforeLookup() {
        for mode in [InputMode.guide, .background] {
            let e = Executor(mode: mode)
            let r = e.execute(.open(target: "[window] Summer notes"), mapping: nil)
            #expect(!r.ok && e.postedCount == 0)
        }
    }
}
