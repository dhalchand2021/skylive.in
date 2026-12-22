import AppKit
import FreefallClient
import FreefallCore
import SwiftUI

/// Settings > Displays (#2620): the connected screens, read again only when
/// macOS says they changed (no polling).
final class DisplaysModel: ObservableObject {
    struct Screen: Identifiable, Equatable {
        let id: UInt32
        let key: String
        let name: String
        let geometry: DisplayGeometry
        let isMain: Bool
    }

    @Published private(set) var screens: [Screen] = []
    private var observer: NSObjectProtocol?

    init() {
        refresh()
        observer = NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
        ) { [weak self] _ in self?.refresh() }
    }

    deinit { if let observer { NotificationCenter.default.removeObserver(observer) } }

    func refresh() {
        let main = CGMainDisplayID()
        screens = Displays.all().map {
            Screen(id: $0.id, key: Displays.key(for: $0.id), name: Displays.name(for: $0.id), geometry: $0, isMain: $0.id == main)
        }
    }

    /// The key of the display under the pointer, else the main one.
    var pointerKey: String? {
        Displays.containing(Displays.pointer).map { Displays.key(for: $0.id) } ?? screens.first?.key
    }
}

/// The displays drawn to scale, as arranged in System Settings. Click one to
/// have Freefall watch it; `watched` nil means it follows the pointer.
struct DisplayMapView: View {
    let screens: [DisplaysModel.Screen]
    let watched: String?
    let pick: (String) -> Void
    @State private var hovered: String?

    var body: some View {
        GeometryReader { geo in
            let rects = DisplayMap.layout(screens.map(\.geometry), in: geo.size)
            ZStack(alignment: .topLeading) {
                ForEach(screens) { s in
                    if let r = rects[s.id] {
                        tile(s, on: watched == s.key, hover: hovered == s.key)
                            .frame(width: r.width, height: r.height)
                            .offset(x: r.minX, y: r.minY)
                    }
                }
            }
        }
        .animation(.snappy(duration: 0.2), value: watched)
        .animation(.easeOut(duration: 0.12), value: hovered)
    }

    func tile(_ s: DisplaysModel.Screen, on: Bool, hover: Bool) -> some View {
        Button { pick(s.key) } label: {
            ZStack(alignment: .top) {
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(on ? P.canopySoft : P.surfaceSunken)
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .strokeBorder(on ? P.canopy : (hover ? P.ink3 : P.hairlineStrong), lineWidth: on ? 2 : 1)
                if s.isMain {  // the menu bar, as System Settings draws it
                    Capsule().fill(P.hairlineStrong).frame(height: 3).padding(.horizontal, 6).padding(.top, 4)
                }
                VStack(spacing: 2) {
                    Spacer(minLength: 0)
                    if on { Image(systemName: "eye.fill").font(T.caption).foregroundStyle(P.canopy) }
                    Text(s.name).font(T.caption.weight(.semibold)).foregroundStyle(P.ink).lineLimit(1)
                    Text(DisplayMap.sizeLabel(s.geometry)).font(T.caption.monospacedDigit()).foregroundStyle(P.ink3)
                    Spacer(minLength: 0)
                }
                .padding(4)
                .minimumScaleFactor(0.6)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 ? s.key : (hovered == s.key ? nil : hovered) }
        .help(on ? "Freefall watches this display" : "Watch \(s.name)")
        .accessibilityLabel("\(s.name), \(DisplayMap.sizeLabel(s.geometry))")
        .accessibilityValue(on ? "Watched" : "")
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}
