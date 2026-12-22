import AppKit

/// The floating box has a single text editor. A second delivery of the same
/// key-down must not reach that editor again. Keep native key repeats and
/// distinct presses, even when they produce identical characters.
final class CommandPanel: NSPanel {
    private var lastDown: (code: UInt16, time: TimeInterval)?
    private var held = Set<UInt16>()

    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown, let editor = firstResponder as? NSTextView, editor.isFieldEditor {
            if lastDown?.code == event.keyCode, lastDown?.time == event.timestamp { return }
            // A second non-repeat down can also arrive with a new timestamp
            // before key-up. No timing threshold: two quick taps still count.
            if !held.insert(event.keyCode).inserted && !event.isARepeat { return }
            lastDown = (event.keyCode, event.timestamp)
        } else if event.type == .keyUp {
            held.remove(event.keyCode)
        }
        super.sendEvent(event)
    }

    override func resignKey() {
        lastDown = nil
        held.removeAll()
        super.resignKey()
    }
}
