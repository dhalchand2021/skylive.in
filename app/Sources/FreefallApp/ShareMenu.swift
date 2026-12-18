import FreefallCore
import SwiftUI

/// The popover's "Private: TextEdit ▾" (or "Whole screen ▾"): what Freefall
/// shares, changed without opening Settings. It sets the same state as
/// Settings > Privacy, so a change during a session reconnects the same way.
struct ShareMenu: View {
    @ObservedObject var state: AppState
    @ObservedObject var picker = WindowPicker.popover
    /// Closes the popover, before the system picker opens.
    var close: () -> Void = {}

    static let label = "What Freefall shares"
    static let hint = "Choose the whole screen, or one app for Private mode."

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("Share").font(T.label).foregroundStyle(P.ink)
                Spacer()
                Menu { choices } label: { Text(state.shareTitle).font(T.label) }
                    .menuStyle(.borderlessButton)
                    .fixedSize()
                    .accessibilityLabel(Self.label)
                    .accessibilityValue(state.shareTitle)
                    .accessibilityHint(Self.hint)
            }
            if let note = picker.note {
                HStack(alignment: .top, spacing: 6) {
                    Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 10)).foregroundStyle(P.hold)
                    Text(note).font(T.caption).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    Button("OK") { picker.note = nil }.buttonStyle(LinkButton())
                }
            }
        }
    }

    @ViewBuilder var choices: some View {
        choice("Whole screen", on: state.captureMode == .screen) { state.captureMode = .screen }
        Section("Private mode: one app") {
            ForEach(SettingsView.appChoices(state.privateApp), id: \.self) { app in
                choice(app, on: state.captureMode == .app && state.privateApp == app) { state.sharePickedApp(app) }
            }
            if WindowPicker.isAvailable {
                Button(PickWindowButton.title) {
                    picker.presentFromPopover(close: close) { [weak state] in state?.sharePickedApp($0) }
                }
                    .accessibilityLabel(PickWindowButton.label).accessibilityHint(PickWindowButton.hint)
            }
        }
    }

    /// A menu row with a tick when it is the current choice.
    func choice(_ title: String, on: Bool, pick: @escaping () -> Void) -> some View {
        Toggle(title, isOn: Binding(get: { on }, set: { _ in pick() }))
    }
}
