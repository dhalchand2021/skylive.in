import AppKit
import CoreGraphics
import FreefallCore
import SwiftUI

/// Full-screen selection & markup panel for "Ask about a part of the screen".
/// Uses the same `sharingType = .none` panel rules as `OverlayPanel`, so it
/// never appears in any screen capture itself.
public final class SelectionOverlayPanel: NSPanel {
    public let display: DisplayGeometry
    public var onCancel: (() -> Void)?

    public init(display: DisplayGeometry, mainHeight: Double) {
        self.display = display
        let frame = OverlayGeometry.appKitFrame(of: display, mainHeight: mainHeight)
        super.init(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .screenSaver
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        ignoresMouseEvents = false
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = false
        isMovable = false
        collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
        setFrame(frame, display: false)
    }

    public override var canBecomeKey: Bool { true }
    public override var canBecomeMain: Bool { false }

    public override func cancelOperation(_ sender: Any?) {
        onCancel?()
    }
}

/// Interactive state machine for selecting, marking up, blurring and asking
/// about a screen area. Main-thread only; unit-tested without showing a window.
public final class RegionSelectionModel: ObservableObject {
    public enum Phase: Equatable { case selecting, editing }
    public enum Tool: Equatable { case pen, blur }
    public enum EditKind: Equatable { case pen, blur }

    public static let defaultQuestion = "What is in this selected area?"

    public let display: DisplayGeometry
    public let image: CGImage
    public let windows: [RegionWindow]
    public let privateTargetApp: String?
    public let targetWindows: [CGRect]
    public let maxEdge: Int
    public let jpegQuality: Double

    @Published public private(set) var phase: Phase = .selecting
    @Published public private(set) var hoveredWindow: RegionWindow?
    @Published public private(set) var dragOrigin: CGPoint?
    @Published public private(set) var dragCurrent: CGPoint?
    @Published public private(set) var selection: DisplayGeometry?
    @Published public var tool: Tool = .pen
    @Published public private(set) var penStrokes: [RegionPenStroke] = []
    @Published public private(set) var activeStroke: [CGPoint] = []
    @Published public private(set) var blurRects: [CGRect] = []
    @Published public private(set) var activeBlurRect: CGRect?
    @Published public var question: String = ""
    @Published public private(set) var notice: String?

    private var blurStart: CGPoint?
    private var editOrder: [EditKind] = []

    public var onAsk: ((String, RegionCrop.Rendered) -> Void)?
    public var onCancel: (() -> Void)?

    public init(capture: FrozenDisplayCapture, maxEdge: Int = 1280, jpegQuality: Double = 0.78) {
        self.display = capture.display
        self.image = capture.image
        self.windows = capture.windows
        self.privateTargetApp = capture.privateTargetApp
        self.targetWindows = capture.targetWindows
        self.maxEdge = maxEdge
        self.jpegQuality = jpegQuality
    }

    public var canUndo: Bool { !editOrder.isEmpty }

    /// Convert display-local point (top-left origin) to Quartz global points.
    public func toGlobal(_ local: CGPoint) -> CGPoint {
        CGPoint(x: display.x + Double(local.x), y: display.y + Double(local.y))
    }

    /// Convert Quartz global rect to display-local coordinates (top-left origin).
    public func toLocal(_ global: CGRect) -> CGRect {
        global.offsetBy(dx: -display.x, dy: -display.y)
    }

    /// Convert Quartz global point to display-local coordinates (top-left origin).
    public func toLocal(_ global: CGPoint) -> CGPoint {
        CGPoint(x: Double(global.x) - display.x, y: Double(global.y) - display.y)
    }

    /// Current live selection preview in display-local coordinates, if any.
    public var activeSelectionLocalRect: CGRect? {
        if let sel = selection { return toLocal(sel.bounds) }
        if let a = dragOrigin, let b = dragCurrent {
            let r = CGRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(b.x - a.x), height: abs(b.y - a.y))
            return r.width >= 2 && r.height >= 2 ? r : nil
        }
        return nil
    }

    public func hover(at localPoint: CGPoint) {
        guard phase == .selecting, dragOrigin == nil else { return }
        hoveredWindow = RegionSelectionLogic.windowAt(toGlobal(localPoint), in: windows)
    }

    public func pointerDown(at localPoint: CGPoint) {
        notice = nil
        switch phase {
        case .selecting:
            dragOrigin = localPoint
            dragCurrent = localPoint
        case .editing:
            guard let sel = selection else { return }
            let g = toGlobal(localPoint)
            guard sel.bounds.contains(g) else { return }
            switch tool {
            case .pen:
                activeStroke = [g]
            case .blur:
                blurStart = g
                activeBlurRect = CGRect(origin: g, size: .zero)
            }
        }
    }

    public func pointerDragged(to localPoint: CGPoint) {
        switch phase {
        case .selecting:
            if dragOrigin == nil { dragOrigin = localPoint }
            dragCurrent = localPoint
        case .editing:
            guard let sel = selection else { return }
            let clamped = clampToSelection(toGlobal(localPoint), sel)
            switch tool {
            case .pen:
                guard !activeStroke.isEmpty else { return }
                if activeStroke.last != clamped { activeStroke.append(clamped) }
            case .blur:
                guard let start = blurStart else { return }
                activeBlurRect = CGRect(x: min(start.x, clamped.x), y: min(start.y, clamped.y),
                                        width: abs(clamped.x - start.x), height: abs(clamped.y - start.y))
            }
        }
    }

    public func pointerUp(at localPoint: CGPoint) {
        switch phase {
        case .selecting:
            let start = toGlobal(dragOrigin ?? localPoint)
            let end = toGlobal(localPoint)
            dragOrigin = nil
            dragCurrent = nil
            switch RegionSelectionLogic.resolvePointerGesture(
                start: start, end: end, windows: windows, on: display,
                privateTargetApp: privateTargetApp, targetWindows: targetWindows
            ) {
            case .success(let region):
                selection = region
                hoveredWindow = nil
                notice = nil
                phase = .editing
            case .failure(let err):
                notice = err.message
            }
        case .editing:
            guard let sel = selection else { return }
            let clamped = clampToSelection(toGlobal(localPoint), sel)
            switch tool {
            case .pen:
                if !activeStroke.isEmpty {
                    activeStroke.append(clamped)
                    penStrokes.append(RegionPenStroke(points: activeStroke))
                    editOrder.append(.pen)
                    activeStroke = []
                }
            case .blur:
                if let start = blurStart {
                    let r = CGRect(x: min(start.x, clamped.x), y: min(start.y, clamped.y),
                                   width: abs(clamped.x - start.x), height: abs(clamped.y - start.y))
                    if r.width >= 4 && r.height >= 4 {
                        blurRects.append(r)
                        editOrder.append(.blur)
                    }
                }
                blurStart = nil
                activeBlurRect = nil
            }
        }
    }

    public func undo() {
        guard let last = editOrder.popLast() else { return }
        switch last {
        case .pen:
            if !penStrokes.isEmpty { penStrokes.removeLast() }
        case .blur:
            if !blurRects.isEmpty { blurRects.removeLast() }
        }
    }

    public func reselect() {
        phase = .selecting
        selection = nil
        penStrokes.removeAll()
        activeStroke.removeAll()
        blurRects.removeAll()
        activeBlurRect = nil
        blurStart = nil
        editOrder.removeAll()
        notice = nil
    }

    public func cancel() {
        onCancel?()
    }

    /// Crop, apply blur boxes and pen marks on this Mac, and hand the result
    /// to `onAsk`. Returns `.failure` without calling `onAsk` if invalid.
    @discardableResult
    public func ask() -> Result<(text: String, crop: RegionCrop.Rendered), RegionSelectionError> {
        guard let sel = selection else {
            let err = RegionSelectionError.tooSmall
            notice = err.message
            return .failure(err)
        }
        do {
            let rendered = try RegionCrop.render(
                image: image,
                display: display,
                selection: sel.bounds,
                blurRects: blurRects,
                penStrokes: penStrokes,
                privateTargetApp: privateTargetApp,
                targetWindows: targetWindows,
                maxEdge: maxEdge,
                quality: jpegQuality
            )
            let trimmed = question.trimmingCharacters(in: .whitespacesAndNewlines)
            let text = trimmed.isEmpty ? Self.defaultQuestion : trimmed
            onAsk?(text, rendered)
            return .success((text, rendered))
        } catch let err as RegionSelectionError {
            notice = err.message
            return .failure(err)
        } catch {
            let err = RegionSelectionError.encodingFailed
            notice = err.message
            return .failure(err)
        }
    }

    private func clampToSelection(_ p: CGPoint, _ sel: DisplayGeometry) -> CGPoint {
        let b = sel.bounds
        return CGPoint(x: min(max(p.x, b.minX), b.maxX), y: min(max(p.y, b.minY), b.maxY))
    }
}

/// SwiftUI view for the frozen-screen selection and markup overlay.
/// Uses `@ViewState` (never bare `@State`, see Makefile `ci-swift-lint`).
struct RegionSelectionView: View {
    @ObservedObject var model: RegionSelectionModel
    @ViewState private var toolbarSize = CGSize(width: 470, height: 42)
    @FocusState private var questionFocused: Bool

    var displaySize: CGSize { CGSize(width: model.display.widthPt, height: model.display.heightPt) }

    var body: some View {
        let frozenImage = Image(decorative: model.image, scale: model.display.scale, orientation: .up)
        let selectionRect = model.activeSelectionLocalRect
        let allBlurs: [CGRect] = model.blurRects.map(model.toLocal) + (model.activeBlurRect.map { [model.toLocal($0)] } ?? [])

        ZStack(alignment: .topLeading) {
            // 1. Frozen frame of the display under the pointer.
            frozenImage
                .resizable()
                .frame(width: displaySize.width, height: displaySize.height)
                .allowsHitTesting(false)

            // 2. Live blur preview strictly inside drawn blur boxes.
            if !allBlurs.isEmpty {
                frozenImage
                    .resizable()
                    .frame(width: displaySize.width, height: displaySize.height)
                    .blur(radius: 16, opaque: true)
                    .mask {
                        Canvas { ctx, _ in
                            for r in allBlurs where r.width >= 2 && r.height >= 2 {
                                ctx.fill(Path(r), with: .color(.white))
                            }
                        }
                    }
                    .allowsHitTesting(false)
            }

            // 3. Dimmed scrim outside the selection, window highlight, blur box frames, and pen marks.
            Canvas { ctx, size in
                let full = CGRect(origin: .zero, size: size)
                if let sel = selectionRect {
                    var scrim = Path()
                    scrim.addRect(full)
                    scrim.addRect(sel)
                    ctx.fill(scrim, with: .color(.black.opacity(0.45)), style: FillStyle(eoFill: true))
                    ctx.stroke(Path(sel), with: .color(Theme.Palette.canopy), lineWidth: 2)
                } else {
                    ctx.fill(Path(full), with: .color(.black.opacity(0.24)))
                    if let hovered = model.hoveredWindow {
                        let r = model.toLocal(hovered.frame)
                        let valid = hovered.isTarget || model.privateTargetApp == nil
                        let color = valid ? Theme.Palette.canopy : Theme.Palette.ink3
                        ctx.fill(Path(r), with: .color(color.opacity(valid ? 0.14 : 0.10)))
                        ctx.stroke(Path(r), with: .color(color), lineWidth: 2.5)
                    }
                }

                // Subtle outline on blur boxes so the user sees what is redacted.
                for r in allBlurs where r.width >= 2 && r.height >= 2 {
                    ctx.stroke(Path(roundedRect: r, cornerRadius: 3),
                               with: .color(.white.opacity(0.65)),
                               style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
                }

                // Pen strokes (committed + active).
                for stroke in model.penStrokes {
                    drawStroke(stroke.points.map(model.toLocal), width: stroke.lineWidth,
                               color: Color(red: stroke.red, green: stroke.green, blue: stroke.blue, opacity: stroke.alpha),
                               in: &ctx)
                }
                if !model.activeStroke.isEmpty {
                    drawStroke(model.activeStroke.map(model.toLocal), width: 4.0,
                               color: Color(red: 1.0, green: 0.23, blue: 0.19),
                               in: &ctx)
                }
            }
            .allowsHitTesting(false)

            // 4. Interactive drag / click / hover layer across the display.
            Color.clear
                .contentShape(Rectangle())
                .onContinuousHover { phase in
                    if case .active(let pt) = phase { model.hover(at: pt) }
                }
                .gesture(
                    DragGesture(minimumDistance: 0, coordinateSpace: .local)
                        .onChanged { v in
                            if model.phase == .selecting && model.dragOrigin == nil {
                                model.pointerDown(at: v.startLocation)
                            } else if model.phase == .editing && model.activeStroke.isEmpty && model.activeBlurRect == nil {
                                model.pointerDown(at: v.startLocation)
                            }
                            model.pointerDragged(to: v.location)
                        }
                        .onEnded { v in
                            if model.phase == .selecting && model.dragOrigin == nil {
                                model.pointerDown(at: v.startLocation)
                            }
                            model.pointerUp(at: v.location)
                        }
                )

            // 5. Hovered window tag during window selection.
            if model.phase == .selecting, let hovered = model.hoveredWindow, model.dragOrigin == nil {
                let r = model.toLocal(hovered.frame)
                let label = hovered.isTarget || model.privateTargetApp == nil
                    ? hovered.displayName
                    : "\(hovered.displayName) (outside \(model.privateTargetApp ?? "target"))"
                Text(label)
                    .font(Theme.Typography.caption)
                    .foregroundStyle(.white)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(Capsule().fill((hovered.isTarget || model.privateTargetApp == nil ? Theme.Palette.canopy : Theme.Palette.ink2).opacity(0.92)))
                    .position(x: min(max(80, r.midX), displaySize.width - 80),
                              y: max(68, r.minY + 18))
                    .allowsHitTesting(false)
            }

            // 6. Top safety & instruction banner (always states only the selection leaves the Mac).
            topBanner
                .frame(maxWidth: .infinity)
                .padding(.top, 16)
                .allowsHitTesting(false)

            // 7. Floating toolbar attached to the selection once selected.
            if model.phase == .editing, let sel = model.selection {
                let selLocal = model.toLocal(sel.bounds)
                let origin = RegionSelectionLogic.toolbarOrigin(for: selLocal, toolbarSize: toolbarSize, in: displaySize)
                toolbar
                    .background(GeometryReader { g in
                        Color.clear
                            .onAppear { toolbarSize = g.size }
                            .onChange(of: g.size) { _, newSize in toolbarSize = newSize }
                    })
                    .offset(x: origin.x, y: origin.y)
            }
        }
        .frame(width: displaySize.width, height: displaySize.height)
        .onChange(of: model.phase) { _, newPhase in
            if newPhase == .editing {
                DispatchQueue.main.async { questionFocused = true }
            }
        }
    }

    private var topBanner: some View {
        VStack(spacing: 6) {
            HStack(spacing: 8) {
                Image(systemName: "lock.shield.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Theme.Palette.canopy)
                Text(bannerText)
                    .font(Theme.Typography.callout)
                    .foregroundStyle(Theme.Palette.ink)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 7)
            .floatingSurface(Capsule(), material: .regularMaterial)

            if let notice = model.notice {
                HStack(spacing: 6) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(.white)
                    Text(notice)
                        .font(Theme.Typography.callout)
                        .foregroundStyle(.white)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(Capsule().fill(Theme.Palette.cutaway))
                .shadow(color: .black.opacity(0.2), radius: 6, y: 3)
            }
        }
    }

    private var bannerText: String {
        let safety = "Only your selection leaves your Mac for this request."
        if let app = model.privateTargetApp {
            return model.phase == .selecting
                ? "Private mode (\(app)): drag inside \(app) or click its window · \(safety) · Esc cancels"
                : "Private mode (\(app)): mark up or blur, then Ask · \(safety) · Esc cancels"
        }
        return model.phase == .selecting
            ? "Drag an area or click a window · \(safety) · Esc cancels"
            : "Draw with Pen, hide parts with Blur, then Ask · \(safety) · Esc cancels"
    }

    private var toolbar: some View {
        HStack(spacing: 6) {
            toolButton(title: "Pen", icon: "pencil.tip", active: model.tool == .pen) {
                model.tool = .pen
            }
            toolButton(title: "Blur", icon: "eye.slash", active: model.tool == .blur) {
                model.tool = .blur
            }
            if model.canUndo {
                Button { model.undo() } label: {
                    Image(systemName: "arrow.uturn.backward")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(Theme.Palette.ink)
                        .frame(width: 26, height: 26)
                        .background(RoundedRectangle(cornerRadius: Theme.Radius.button).fill(Theme.Palette.surfaceSunken))
                }
                .buttonStyle(.plain)
                .help("Undo last mark or blur")
                .accessibilityLabel("Undo")
            }

            Divider().frame(height: 18)

            TextField("Ask about this area…", text: $model.question)
                .textFieldStyle(.plain)
                .font(Theme.Typography.body)
                .foregroundStyle(Theme.Palette.ink)
                .focused($questionFocused)
                .frame(width: 210)
                .padding(.horizontal, 8)
                .frame(height: 26)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(Theme.Palette.surfaceSunken))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field).stroke(Theme.Palette.hairlineStrong, lineWidth: 0.5))
                .onSubmit { model.ask() }

            Button { model.ask() } label: {
                Text("Ask")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 12)
                    .frame(height: 26)
                    .background(RoundedRectangle(cornerRadius: Theme.Radius.button)
                        .fill(LinearGradient(colors: [Theme.Palette.canopyHi, Theme.Palette.canopy], startPoint: .top, endPoint: .bottom)))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Ask about selected area")

            Button { model.cancel() } label: {
                Text("Cancel")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Theme.Palette.ink2)
                    .padding(.horizontal, 8)
                    .frame(height: 26)
                    .background(RoundedRectangle(cornerRadius: Theme.Radius.button).fill(Theme.Palette.surfaceSunken))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Cancel selection")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .floatingSurface(RoundedRectangle(cornerRadius: Theme.Radius.card), material: .regularMaterial)
    }

    private func toolButton(title: String, icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 4) {
                Image(systemName: icon).font(.system(size: 11, weight: .semibold))
                Text(title).font(.system(size: 12, weight: active ? .semibold : .medium))
            }
            .foregroundStyle(active ? .white : Theme.Palette.ink)
            .padding(.horizontal, 9)
            .frame(height: 26)
            .background(RoundedRectangle(cornerRadius: Theme.Radius.button)
                .fill(active ? Theme.Palette.canopy : Theme.Palette.surfaceSunken))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func drawStroke(_ pts: [CGPoint], width: Double, color: Color, in ctx: inout GraphicsContext) {
        guard let first = pts.first else { return }
        if pts.count == 1 {
            let r = width * 0.5
            ctx.fill(Path(ellipseIn: CGRect(x: first.x - r, y: first.y - r, width: width, height: width)), with: .color(color))
            return
        }
        var path = Path()
        path.move(to: first)
        for p in pts.dropFirst() { path.addLine(to: p) }
        ctx.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: width, lineCap: .round, lineJoin: .round))
    }
}

/// Manages the lifecycle of the full-screen region-selection overlay panel.
public final class RegionSelectionController {
    public private(set) var panel: SelectionOverlayPanel?
    public private(set) var model: RegionSelectionModel?
    private var keyMonitor: Any?

    public var isOpen: Bool { panel != nil }

    public init() {}

    deinit {
        if let m = keyMonitor { NSEvent.removeMonitor(m) }
    }

    public func show(capture: FrozenDisplayCapture,
                     onAsk: @escaping (String, RegionCrop.Rendered) -> Void,
                     onCancel: @escaping () -> Void = {}) {
        close()
        let m = RegionSelectionModel(capture: capture)
        let mainH = CGDisplayBounds(CGMainDisplayID()).height
        let p = SelectionOverlayPanel(display: capture.display, mainHeight: mainH)
        let dismissAndCancel: () -> Void = { [weak self] in
            self?.close()
            onCancel()
        }
        m.onCancel = dismissAndCancel
        m.onAsk = { [weak self] text, rendered in
            self?.close()
            onAsk(text, rendered)
        }
        p.onCancel = dismissAndCancel
        p.contentView = FirstClickHostingView(rootView: RegionSelectionView(model: m))
        model = m
        panel = p
        OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)
        NSApp.activate(ignoringOtherApps: true)
        p.makeKeyAndOrderFront(nil)

        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard let self, self.panel != nil else { return e }
            if e.keyCode == Shortcut.escapeKeyCode {
                dismissAndCancel()
                return nil
            }
            let mods = e.modifierFlags.intersection(.deviceIndependentFlagsMask)
            if mods == .command, e.charactersIgnoringModifiers?.lowercased() == "z",
               let m = self.model, m.phase == .editing, m.question.isEmpty, m.canUndo {
                m.undo()
                return nil
            }
            return e
        }
    }

    public func close() {
        if let m = keyMonitor { NSEvent.removeMonitor(m); keyMonitor = nil }
        if let p = panel {
            p.orderOut(nil)
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)
        }
        panel = nil
        model = nil
    }
}
