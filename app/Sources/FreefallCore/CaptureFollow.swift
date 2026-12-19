import Foundation

/// Background mode on the whole screen: an app the agent opens stays behind
/// the window in front (Background never brings it forward), so the frame
/// shows the front window and not the app the agent works in. A click the
/// model wrote for that app then landed on whatever was in front at that
/// point (seen live: a click meant for TextEdit fell on the browser window
/// in front). Following fixes both halves: capture shows only the opened app's
/// windows, masked like Private mode, and pointer input goes to that app,
/// until the task ends or the agent opens another app.
public enum CaptureFollow {
    /// Follow the app an `open` just reached: Background mode, whole-screen
    /// capture, no shared app of the user's (Private mode keeps its own
    /// rules), and the app is not the one in front (in front, the whole
    /// screen already shows it).
    public static func shouldFollow(mode: InputMode, capture: CaptureMode, sharedApp: String?,
                                    openedPID: Int32?, frontmostPID: Int32?) -> Bool {
        guard mode == .background, capture == .screen, sharedApp == nil, let opened = openedPID else { return false }
        return opened != frontmostPID
    }

    /// The brain's label after a task: back to the whole screen.
    public static func ends(label: String) -> Bool { label == "Listening" }

    /// A pointer command written against a frame from before the switch
    /// (`followFrom`: the last frame seq of the old view) aims at the old
    /// view's coordinates: refuse it, the model replans on the new view.
    public static func predates(frameSeq: UInt32?, followFrom: UInt32?) -> Bool {
        guard let from = followFrom else { return false }
        guard let seq = frameSeq else { return true }  // unknown frame: assume the old view
        return seq <= from
    }
}
