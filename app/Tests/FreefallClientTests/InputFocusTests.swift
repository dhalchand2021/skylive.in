import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Drive mode checks keyboard focus before 'type' (InputFocus.swift).
@Suite struct InputFocusTests {
    static let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
    /// Brave's address bar and YouTube's search box, as AX reports them.
    static let addressBar = CGRect(x: 100, y: 40, width: 800, height: 28)
    static let searchBox = CGRect(x: 300, y: 120, width: 400, height: 36)

    final class Field {
        var value = ""
        var input: FocusedInput
        init(role: String = "AXTextField", editable: Bool = true, frame: CGRect, name: String = "Search", secure: Bool = false) {
            input = FocusedInput(role: role, editable: editable, isSecure: secure, frame: frame, name: name)
            input.readValue = { [unowned self] in self.value }
        }
    }

    func executor(_ poster: RecordingPoster, focus: @escaping () -> FocusRead) -> Executor {
        let ex = Executor(mode: .drive, poster: poster)
        ex.frontmostPID = { 42 }
        ex.readFocus = { _ in focus() }
        ex.focusSleep = { _ in }
        return ex
    }

    func typed(_ poster: RecordingPoster) -> Bool { poster.log.contains { $0.0.kind == .unicode || $0.0.kind == .keyDown } }
    func clicks(_ poster: RecordingPoster) -> Int { poster.log.filter { $0.0.kind == .mouseDown }.count }

    @Test func typesIntoTheFieldUnderTheClick() {
        let poster = RecordingPoster()
        let box = Field(frame: Self.searchBox)
        let ex = executor(poster) { .element(box.input) }
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        poster.clear()
        box.value = ""
        ex.typeLandWait = 0  // the recording poster never changes the value: checked apart below
        let out = ex.execute(.type(text: "Geo"), mapping: Self.m)
        #expect(typed(poster))
        #expect(out.observed["focus_verified"] == "true" && out.observed["focus_role"] == "AXTextField")
        #expect(out.observed["value"] == nil)  // the value never goes in the focus report
    }

    @Test func clickReportsTheTextInputItFocused() {
        let box = Field(frame: Self.searchBox, name: "Search")
        let ex = executor(RecordingPoster()) { .element(box.input) }
        let out = ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m)
        #expect(out.observed["focus_editable"] == "true" && out.observed["focus_name"] == "Search")
        let button = Field(role: "AXButton", editable: false, frame: Self.searchBox, name: "Send")
        let ex2 = executor(RecordingPoster()) { .element(button.input) }
        #expect(ex2.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).observed["focus_editable"] == nil)
    }

    @Test func keyPressReportsTheTextInputItFocused() {
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let ex = executor(RecordingPoster()) { .element(bar.input) }
        let out = ex.execute(.press(keys: ["cmd", "l"]), mapping: Self.m)
        #expect(out.observed["focus_editable"] == "true" && out.observed["focus_name"] == "Address and search bar")
        #expect(ex.execute(.press(keys: ["shift"]), mapping: Self.m).observed["focus_role"] == nil)  // a lone modifier
    }

    @Test func refusesToTypeWhenFocusIsNotATextField() {
        let poster = RecordingPoster()
        let button = Field(role: "AXButton", editable: false, frame: Self.searchBox, name: "Upload")
        let ex = executor(poster) { .element(button.input) }
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("button \"Upload\"") == true)
        #expect(!typed(poster))
    }

    @Test func refusesWhenNothingHasFocus() {
        let poster = RecordingPoster()
        let ex = executor(poster) { .nothing }
        let out = ex.execute(.type(text: "hello"), mapping: Self.m)
        #expect(out.error?.hasPrefix("input_not_focused") == true && !typed(poster))
    }

    /// The YouTube case: the click on the search box did not take, and the
    /// address bar still has focus. The field is clicked again once; typing
    /// waits until the search box has focus.
    @Test func clicksAgainWhenFocusStayedInAnotherField() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let box = Field(frame: Self.searchBox)
        var current = bar
        let ex = executor(poster) { .element(current.input) }
        ex.typeLandWait = 0
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        #expect(clicks(poster) == 1)
        var reads = 0
        ex.readFocus = { _ in
            reads += 1
            if self.clicks(poster) >= 2 { current = box }  // the second click took
            return .element(current.input)
        }
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(out.ok && clicks(poster) == 2 && typed(poster))
        #expect(reads > 1)
    }

    @Test func failsWhenTheFieldNeverTakesFocus() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        let ex = executor(poster) { .element(bar.input) }
        #expect(ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m).ok)
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("input_not_focused") == true)
        #expect(out.error?.contains("even after clicking it again") == true)
        #expect(clicks(poster) == 2 && !typed(poster))  // one retry only, nothing typed
    }

    /// A wait between the click and the text keeps the click's point.
    @Test func waitKeepsTheClickPoint() {
        let poster = RecordingPoster()
        let bar = Field(frame: Self.addressBar)
        let ex = executor(poster) { .element(bar.input) }
        _ = ex.execute(.click(x: 500, y: 138, button: .left, count: 1), mapping: Self.m)
        _ = ex.execute(.wait(ms: 0), mapping: Self.m)
        #expect(ex.lastClickForFocus != nil)
        _ = ex.execute(.press(keys: ["cmd", "l"]), mapping: Self.m)  // moves focus: the point no longer counts
        #expect(ex.lastClickForFocus == nil)
        ex.typeLandWait = 0
        #expect(ex.execute(.type(text: "youtube.com"), mapping: Self.m).ok)  // the address bar is a text field
    }

    @Test func typesAsBeforeWhenTheAppDoesNotAnswerAccessibility() {
        let poster = RecordingPoster()
        let ex = executor(poster) { .unreadable }
        let out = ex.execute(.type(text: "hello world"), mapping: Self.m)
        #expect(out.ok && typed(poster) && out.observed["focus_verified"] == nil)
    }

    @Test func reportsTextThatDidNotLand() {
        let poster = RecordingPoster()
        let box = Field(frame: Self.searchBox)
        let ex = executor(poster) { .element(box.input) }
        let out = ex.execute(.type(text: "Geo News"), mapping: Self.m)
        #expect(!out.ok && out.error?.hasPrefix("typed_text_not_seen") == true)
        #expect(typed(poster))
    }

    @Test func acceptsTextThatLanded() {
        let box = Field(frame: Self.searchBox)
        let ex = executor(RecordingPoster()) { .element(box.input) }
        var polls = 0
        box.input.readValue = { polls += 1; return polls > 2 ? "Geo News" : "" }
        #expect(ex.execute(.type(text: "Geo News"), mapping: Self.m).ok)
    }

    /// Cmd+L selects the whole address; typing replaces it.
    @Test func acceptsTextThatReplacedASelection() {
        let bar = Field(frame: Self.addressBar, name: "Address and search bar")
        bar.value = "https://www.youtube.com/"
        let ex = executor(RecordingPoster()) { .element(bar.input) }
        var polls = 0
        bar.input.readValue = { polls += 1; return polls > 1 ? "youtube.com" : "https://www.youtube.com/" }
        #expect(ex.execute(.type(text: "youtube.com"), mapping: Self.m).ok)
    }

    @Test func passwordFieldsAreNotReadBack() {
        let poster = RecordingPoster()
        let pw = Field(frame: Self.searchBox, name: "Password", secure: true)
        let ex = executor(poster) { .element(pw.input) }
        let out = ex.execute(.type(text: "x"), mapping: Self.m)
        #expect(out.ok && out.observed["focus_secure"] == "true" && out.observed["focus_editable"] == "false")
    }

    @Test func whichTextIsChecked() {
        #expect(Executor.typesText("Geo News") && !Executor.typesText("\n") && !Executor.typesText("\t"))
        #expect(Executor.checksLanding("Geo News") && !Executor.checksLanding("Geo News\n"))
        #expect(!Executor.checksLanding(String(repeating: "a", count: 501)))
        let f = FocusedInput(role: "AXTextField", editable: true, frame: CGRect(x: 0, y: 0, width: 10, height: 10))
        #expect(f.holds(CGPoint(x: 30, y: 5)) && !f.holds(CGPoint(x: 40, y: 5)))
        #expect(FocusedInput(role: "AXTextArea", editable: true).holds(CGPoint(x: 999, y: 999)))  // no frame: cannot tell
    }
}
