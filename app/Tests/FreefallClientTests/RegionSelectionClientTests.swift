import AppKit
import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Client & end-to-end tests for "Ask about a part of the screen":
/// - selection overlay uses `sharingType = .none` panel rules
/// - Esc cancels with nothing sent
/// - drag-select, click-a-window, pen, blur, undo and Private mode refusal
/// - ClientSession sends only the crop (no full-screen frame) and maps
///   point, circle and Background click back to the real screen (Retina and non-Retina)
/// - End-to-end against the real local Python brain with a scripted fake model
///   pointing at FixtureApp's Search button area.
@MainActor @Suite(.serialized) struct RegionSelectionClientTests {
    nonisolated static let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().path
    nonisolated static let venvPython = root + "/.venv/bin/python"
    nonisolated static var hasVenv: Bool { FileManager.default.isExecutableFile(atPath: venvPython) }

    func makeImage(width: Int, height: Int, pixel: (Int, Int) -> (UInt8, UInt8, UInt8) = { _, _ in (240, 240, 240) }) throws -> CGImage {
        var bytes = [UInt8](repeating: 255, count: width * height * 4)
        for y in 0..<height {
            let row = y * width * 4
            for x in 0..<width {
                let (r, g, b) = pixel(x, y)
                let o = row + x * 4
                bytes[o] = r; bytes[o + 1] = g; bytes[o + 2] = b; bytes[o + 3] = 255
            }
        }
        let space = try #require(CGColorSpace(name: CGColorSpace.sRGB))
        let cg: CGImage? = bytes.withUnsafeMutableBytes { buf in
            guard let base = buf.baseAddress,
                  let ctx = CGContext(data: base, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: width * 4, space: space,
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
            return ctx.makeImage()
        }
        return try #require(cg)
    }

    func waitUntil(_ cond: () -> Bool, timeout: Double = 8) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond() && Date() < end {
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
    }

    func freePort() -> Int {
        for _ in 0..<20 {
            let p = Int.random(in: 21000...41000)
            if !BrainProcess.listening(host: "127.0.0.1", port: p) { return p }
        }
        return 29876
    }

    // MARK: - Panel privacy & overlay model

    @Test func selectionPanelUsesSameSharingNoneRulesAsCompanion() {
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        let panel = SelectionOverlayPanel(display: display, mainHeight: 900)
        #expect(panel.sharingType == .none)
        #expect(panel.level == .screenSaver)
        #expect(panel.collectionBehavior.contains(.canJoinAllSpaces))
        #expect(panel.collectionBehavior.contains(.fullScreenAuxiliary))
        #expect(panel.collectionBehavior.contains(.ignoresCycle))
        #expect(panel.canBecomeKey && !panel.canBecomeMain)
        var cancelled = false
        panel.onCancel = { cancelled = true }
        panel.cancelOperation(nil)
        #expect(cancelled)
    }

    @Test func cancelLeavesEditorWithNothingSent() throws {
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 800, heightPt: 600, scale: 1)
        let capture = FrozenDisplayCapture(image: try makeImage(width: 800, height: 600), display: display, windows: [])
        let model = RegionSelectionModel(capture: capture)
        var asked = false
        var cancelled = false
        model.onAsk = { _, _ in asked = true }
        model.onCancel = { cancelled = true }

        // Select an area, draw a pen stroke, then cancel (Esc).
        model.pointerDown(at: CGPoint(x: 100, y: 100))
        model.pointerDragged(to: CGPoint(x: 300, y: 250))
        model.pointerUp(at: CGPoint(x: 300, y: 250))
        #expect(model.phase == .editing)
        model.pointerDown(at: CGPoint(x: 140, y: 140))
        model.pointerDragged(to: CGPoint(x: 200, y: 160))
        model.pointerUp(at: CGPoint(x: 200, y: 160))
        #expect(model.penStrokes.count == 1)

        model.cancel()
        #expect(cancelled && !asked)
    }

    @Test func modelSupportsDragClickWindowPenBlurUndoAndPrivateRefusal() throws {
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 700, scale: 1)
        let targetFrame = CGRect(x: 500, y: 300, width: 420, height: 340)
        let otherFrame = CGRect(x: 40, y: 40, width: 300, height: 240)
        let capture = FrozenDisplayCapture(
            image: try makeImage(width: 1000, height: 700),
            display: display,
            windows: [
                RegionWindow(id: 1, pid: 10, owner: "FixtureApp", frame: targetFrame, isTarget: true),
                RegionWindow(id: 2, pid: 20, owner: "Mail", frame: otherFrame, isTarget: false),
            ],
            privateTargetApp: "FixtureApp",
            targetWindows: [targetFrame]
        )
        let model = RegionSelectionModel(capture: capture)
        var sent: (String, RegionCrop.Rendered)?
        model.onAsk = { sent = ($0, $1) }

        // Clicking Mail (outside target app) is refused with a plain message.
        model.hover(at: CGPoint(x: 100, y: 100))
        #expect(model.hoveredWindow?.owner == "Mail")
        model.pointerDown(at: CGPoint(x: 100, y: 100))
        model.pointerUp(at: CGPoint(x: 100, y: 100))
        #expect(model.phase == .selecting)
        #expect(model.notice?.contains("FixtureApp") == true)
        #expect(sent == nil)

        // Clicking FixtureApp selects it whole.
        model.pointerDown(at: CGPoint(x: 600, y: 400))
        model.pointerUp(at: CGPoint(x: 600, y: 400))
        #expect(model.phase == .editing && model.selection?.bounds == targetFrame)
        #expect(model.notice == nil)

        // Dragging outside the selection with pen selected must not draw a border stroke.
        model.tool = .pen
        model.pointerDown(at: CGPoint(x: 100, y: 100))
        model.pointerDragged(to: CGPoint(x: 150, y: 120))
        model.pointerUp(at: CGPoint(x: 150, y: 120))
        #expect(model.penStrokes.isEmpty)

        // Draw a pen stroke, switch to blur, draw a blur box, undo removes blur then pen.
        model.pointerDown(at: CGPoint(x: 540, y: 340))
        model.pointerDragged(to: CGPoint(x: 620, y: 360))
        model.pointerUp(at: CGPoint(x: 620, y: 360))
        model.tool = .blur
        model.pointerDown(at: CGPoint(x: 700, y: 400))
        model.pointerDragged(to: CGPoint(x: 800, y: 460))
        model.pointerUp(at: CGPoint(x: 800, y: 460))
        #expect(model.penStrokes.count == 1 && model.blurRects.count == 1 && model.canUndo)
        model.undo()
        #expect(model.penStrokes.count == 1 && model.blurRects.isEmpty)

        // Add blur back and Ask.
        model.pointerDown(at: CGPoint(x: 700, y: 400))
        model.pointerDragged(to: CGPoint(x: 800, y: 460))
        model.pointerUp(at: CGPoint(x: 800, y: 460))
        model.question = "why is Search disabled?"
        let result = model.ask()
        if case .success(let out) = result {
            #expect(out.text == "why is Search disabled?")
            #expect(out.crop.width == 420 && out.crop.height == 340)
        } else {
            Issue.record("expected ask() to succeed")
        }
        #expect(sent?.0 == "why is Search disabled?")
    }

    @Test func regionWindowsFiltersOwnAndOffscreenRowsAndMarksTarget() {
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        func row(_ pid: Int32, layer: Int, _ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat,
                 alpha: Double = 1, id: UInt32 = 1, owner: String = "App") -> [String: Any] {
            [
                kCGWindowOwnerPID as String: NSNumber(value: pid),
                kCGWindowLayer as String: NSNumber(value: layer),
                kCGWindowAlpha as String: NSNumber(value: alpha),
                kCGWindowNumber as String: NSNumber(value: id),
                kCGWindowOwnerName as String: owner,
                kCGWindowBounds as String: ["X": x, "Y": y, "Width": w, "Height": h] as [String: CGFloat],
            ]
        }
        let rows = [
            row(999, layer: 0, 0, 0, 500, 400, id: 1, owner: "Freefall"),       // own pid excluded
            row(500, layer: 3, 100, 100, 300, 200, id: 2, owner: "Panel"),      // non-layer-0 excluded
            row(500, layer: 0, 100, 100, 300, 200, alpha: 0, id: 3, owner: "Hidden"),
            row(500, layer: 0, 900, 500, 420, 340, id: 4, owner: "FixtureApp"),
            row(600, layer: 0, 50, 50, 400, 300, id: 5, owner: "Mail"),
        ]
        let list = ScreenCapturer.regionWindows(from: rows, on: display, ownPID: 999, targetPID: 500)
        #expect(list.map(\.owner) == ["FixtureApp", "Mail"])
        #expect(list[0].isTarget && !list[1].isTarget)
    }

    // MARK: - ClientSession mapping (Retina + non-Retina, Background + Guide)

    @Test func regionMappingSurvivesContinuousFramesAndMapsClickAndCircle() async throws {
        for scale in [1.0, 2.0] {
            let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: scale)
            // FixtureApp Search button area in global points.
            let sel = CGRect(x: 1000, y: 600, width: 220, height: 120)
            let buttonCenter = CGPoint(x: 1134, y: 654)
            let full = try makeImage(width: Int(display.widthPt * scale), height: Int(display.heightPt * scale))
            let rendered = try RegionCrop.render(image: full, display: display, selection: sel)

            var cfg = SessionConfig()
            cfg.mode = .dryRun
            cfg.inputTap = false
            cfg.captureEnabled = false
            let overlay = OverlayController()
            let session = ClientSession(config: cfg, overlay: overlay)
            session.drawLookup = { _, _, _ in (nil, []) }

            let seq = session.sendRegionRequest(text: "where is Search?", crop: rendered)
            // Simulate 80 full-screen frames arriving later: must NEVER evict regionMappings[seq].
            let fullMap = Mapping(shotW: 1280, shotH: 831, display: display)
            for i: UInt32 in 1...80 {
                session.frames[i] = fullMap
                if session.frames.count > 64, let oldest = session.frames.keys.min() { session.frames[oldest] = nil }
            }
            session.latest = fullMap

            let shot = try #require(rendered.mapping.toShot(Double(buttonCenter.x), Double(buttonCenter.y)))
            var marks: [GuideMark] = []
            var outcomes: [(WireCommand, ExecOutcome)] = []
            session.events.guide = { marks.append($0) }
            session.events.commandDone = { outcomes.append(($0, $1)) }

            session.queue = [
                WireCommand(cmdID: "p1", line: #"point \#(shot.x) \#(shot.y) "Search""#, frameSeq: seq, mode: "dry-run"),
                WireCommand(cmdID: "c1", line: "circle \(shot.x) \(shot.y) 20", frameSeq: seq, mode: "dry-run"),
                WireCommand(cmdID: "k1", line: "click \(shot.x) \(shot.y)", frameSeq: seq, mode: "dry-run"),
            ]
            session.pump()
            await waitUntil { outcomes.count == 3 }

            let pointMark = try #require(marks.first { $0.kind == "point" }?.point)
            #expect(abs(Double(pointMark.x) - Double(buttonCenter.x)) <= 1.0, "scale=\(scale)")
            #expect(abs(Double(pointMark.y) - Double(buttonCenter.y)) <= 1.0, "scale=\(scale)")

            let circleRect = try #require(marks.first { $0.kind == "circle" }?.rect)
            #expect(abs(Double(circleRect.midX) - Double(buttonCenter.x)) <= 1.0, "scale=\(scale)")
            #expect(abs(Double(circleRect.midY) - Double(buttonCenter.y)) <= 1.0, "scale=\(scale)")

            let clickOut = try #require(outcomes.first { $0.0.cmd_id == "k1" }?.1)
            let clickDownEvent = clickOut.planned.first { $0.kind == .mouseDown }
            let clickDown = try #require(clickDownEvent)
            #expect(abs((clickDown.x ?? 0) - Double(buttonCenter.x)) <= 1.0, "scale=\(scale)")
            #expect(abs((clickDown.y ?? 0) - Double(buttonCenter.y)) <= 1.0, "scale=\(scale)")

            // Background mode Executor (offline RecordingPoster, AX disabled) posts to exact global spot.
            let rec = RecordingPoster()
            let bg = Executor(mode: .background, targetApp: "com.apple.finder", poster: rec)
            bg.preferAX = false
            if Apps.find("com.apple.finder") != nil {
                let bgOut = bg.execute(.click(x: shot.x, y: shot.y, button: .left, count: 1), mapping: rendered.mapping)
                #expect(bgOut.ok && bgOut.via == "pid-events")
                let postedDown = try #require(rec.log.first { $0.0.kind == .mouseDown }?.0)
                #expect(abs((postedDown.x ?? 0) - Double(buttonCenter.x)) <= 1.0, "bg scale=\(scale)")
                #expect(abs((postedDown.y ?? 0) - Double(buttonCenter.y)) <= 1.0, "bg scale=\(scale)")
            }
        }
    }

    @MainActor
    @Test func pointerPreviewAndCommandUseSameCropMappingAfterNewerFullscreenFrame() async throws {
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        let cropRect = CGRect(x: 420, y: 260, width: 240, height: 140)
        let img = try makeImage(width: 2880, height: 1800) { _, _ in (220, 220, 220) }
        let rendered = try RegionCrop.render(image: img, display: display, selection: cropRect)

        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        cfg.flyToTargets = true
        let overlay = OverlayController()
        let session = ClientSession(config: cfg, overlay: overlay)

        // Register the offset crop, then record a newer full-screen frame so `latest` differs.
        let cropSeq = session.sendRegionRequest(text: "click this", crop: rendered)
        let fullMapping = Mapping(shotW: 1280, shotH: 800, display: display)
        session.frames[1] = fullMapping
        session.latest = fullMapping

        let shot = try #require(rendered.mapping.toShot(Double(cropRect.minX + 110), Double(cropRect.minY + 65)))
        let expectedGlobal = rendered.mapping.toGlobal(Double(shot.x), Double(shot.y))
        let wrongFullGlobal = fullMapping.toGlobal(Double(shot.x), Double(shot.y))
        #expect(abs(expectedGlobal.x - wrongFullGlobal.x) > 100)

        // 1. Pointer preview (computer.safety.started) uses the crop's frame_seq mapping.
        let targetObj: JSONValue = .object([
            "x": .number(Double(shot.x)),
            "y": .number(Double(shot.y)),
            "display": .number(1),
        ])
        let safetyEnv = Envelope(
            type: EventType.safetyStarted,
            session: "s-preview",
            ts: 1.0,
            data: .object([
                "cmd_id": .string("c1"),
                "frame_seq": .number(Double(cropSeq)),
                "target": targetObj,
            ])
        )
        session.handle(safetyEnv)
        let previewPoint = try #require(overlay.model.flight?.end)
        #expect(overlay.model.previewing)

        // 2. The command itself (pump) uses the exact same crop mapping.
        var done: ExecOutcome?
        session.events.commandDone = { _, out in done = out }
        session.queue = [
            WireCommand(cmdID: "c1", line: "click \(shot.x) \(shot.y)", frameSeq: cropSeq, mode: "dry-run")
        ]
        session.pump()
        let commandFlightPoint = try #require(overlay.model.flight?.end)
        await waitUntil { done != nil }

        let outcome = try #require(done)
        let commandCursor = try #require(outcome.cursor)
        let downEvent = outcome.planned.first { $0.kind == .mouseDown }
        let plannedDown = try #require(downEvent)

        // Preview and command land at the exact same global point inside the offset crop.
        #expect(abs(Double(previewPoint.x) - expectedGlobal.x) < 0.01)
        #expect(abs(Double(previewPoint.y) - expectedGlobal.y) < 0.01)
        #expect(previewPoint == commandFlightPoint)
        #expect(previewPoint == commandCursor)
        #expect(abs((plannedDown.x ?? 0) - Double(previewPoint.x)) <= 1.0)
        #expect(abs((plannedDown.y ?? 0) - Double(previewPoint.y)) <= 1.0)

        // 3. `ink.draw` (from `inspect` on the crop) also maps through `regionMappings`.
        let inkEnv = Envelope(
            type: EventType.inkDraw,
            session: "s-preview",
            ts: 1.5,
            data: .object([
                "shape": .string("rect"),
                "frame_seq": .number(Double(cropSeq)),
                "params": .object(["x": .number(Double(shot.x)), "y": .number(Double(shot.y)), "w": .number(40), "h": .number(20)]),
            ])
        )
        session.handle(inkEnv)
        let drawn = try #require(overlay.model.ink.last)
        #expect(abs(Double(drawn.rect.minX) - expectedGlobal.x) < 0.01)
        #expect(abs(Double(drawn.rect.minY) - expectedGlobal.y) < 0.01)
    }

    @Test func frozenCaptureFailsClosedOnSecureHoldAndRedactsPasswordFields() throws {
        // Fails closed when Accessibility is off or a focused password field has no bounds.
        let noAccess = ScreenCapturer.frozenSecureFields(
            scope: .screen(front: 42),
            verdict: { _ in .hold(.noAccess) },
            scan: { _ in SecureFieldMask.Scan(rects: []) }
        )
        if case .failure(.secureHold(let msg)) = noAccess {
            #expect(msg == SecureFieldMask.Hold.noAccess.overlayText)
        } else {
            Issue.record("expected secureHold when Accessibility is off")
        }

        let noBounds = ScreenCapturer.frozenSecureFields(
            scope: .app(42),
            verdict: { _ in .hold(.noBounds) },
            scan: { _ in SecureFieldMask.Scan(rects: []) }
        )
        if case .failure(.secureHold(let msg)) = noBounds {
            #expect(msg == SecureFieldMask.Hold.noBounds.overlayText)
        } else {
            Issue.record("expected secureHold when password field has no bounds")
        }

        // Combines focused + scanned secure fields and blacks them out on the frozen CGImage.
        let focusedRect = CGRect(x: 40, y: 50, width: 80, height: 24)
        let scannedRect = CGRect(x: 200, y: 120, width: 100, height: 24)
        let fieldsResult = ScreenCapturer.frozenSecureFields(
            scope: .app(42),
            verdict: { _ in .mask([focusedRect]) },
            scan: { _ in SecureFieldMask.Scan(rects: [scannedRect]) }
        )
        guard case .success(let fields) = fieldsResult else {
            Issue.record("expected mask rects")
            return
        }
        #expect(fields.contains(focusedRect) && fields.contains(scannedRect))

        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 400, heightPt: 300, scale: 1)
        let bright = try makeImage(width: 400, height: 300) { _, _ in (240, 230, 220) }
        // Fail closed when redaction rendering fails with non-empty secure fields.
        let renderFailed = ScreenCapturer.redactFrozenImage(
            bright, fields: fields, display: display, render: { _, _ in nil }
        )
        #expect(renderFailed == nil)

        let redacted = try #require(ScreenCapturer.redactFrozenImage(bright, fields: fields, display: display))

        // Render pixels to RGBA and verify both password rects are blacked out while outside stays bright.
        var rgba = [UInt8](repeating: 0, count: 400 * 300 * 4)
        let cs = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(data: &rgba, width: 400, height: 300, bitsPerComponent: 8, bytesPerRow: 400 * 4,
                                  space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            Issue.record("CGContext failed")
            return
        }
        ctx.draw(redacted, in: CGRect(x: 0, y: 0, width: 400, height: 300))
        func pixel(_ x: Int, _ y: Int) -> (UInt8, UInt8, UInt8) {
            let o = (y * 400 + x) * 4
            return (rgba[o], rgba[o + 1], rgba[o + 2])
        }
        let pFocused = pixel(80, 62)
        let pScanned = pixel(250, 132)
        let pOutside = pixel(15, 15)
        #expect(pFocused.0 == 0 && pFocused.1 == 0 && pFocused.2 == 0)
        #expect(pScanned.0 == 0 && pScanned.1 == 0 && pScanned.2 == 0)
        #expect(pOutside.0 > 200 && pOutside.1 > 200 && pOutside.2 > 200)
    }

    @Test func frozenSecureFieldsAsyncRetriesTransientWebHoldsAndFailsClosedOtherwise() async {
        // 1. Transient browser AXWebArea holds (.webFieldUnknown / .webPageHidden) retry and succeed once check finishes.
        let webRect = CGRect(x: 50, y: 60, width: 120, height: 24)
        var calls = 0
        let recovered = await ScreenCapturer.frozenSecureFieldsAsync(
            scope: .screen(front: 4242),
            verdict: { _ in
                calls += 1
                if calls == 1 { return .hold(.webFieldUnknown) }
                if calls == 2 { return .hold(.webPageHidden) }
                return .mask([webRect])
            },
            scan: { _ in SecureFieldMask.Scan(rects: [], capped: false) },
            maxAttempts: 5,
            retryDelayNs: 1_000_000
        )
        #expect(calls == 3)
        #expect(recovered == .success([webRect]))

        // 2. Permanent holds (.noAccess) fail closed immediately without retrying.
        var permanentCalls = 0
        let permanent = await ScreenCapturer.frozenSecureFieldsAsync(
            scope: .screen(front: 4242),
            verdict: { _ in
                permanentCalls += 1
                return .hold(.noAccess)
            },
            scan: { _ in SecureFieldMask.Scan(rects: [], capped: false) },
            maxAttempts: 5,
            retryDelayNs: 1_000_000
        )
        #expect(permanentCalls == 1)
        #expect(permanent == .failure(.secureHold(SecureFieldMask.Hold.noAccess.overlayText)))

        // 3. Persistent .webFieldUnknown still fails closed once retries are exhausted.
        var persistentCalls = 0
        let persistent = await ScreenCapturer.frozenSecureFieldsAsync(
            scope: .screen(front: 4242),
            verdict: { _ in
                persistentCalls += 1
                return .hold(.webFieldUnknown)
            },
            scan: { _ in SecureFieldMask.Scan(rects: [], capped: false) },
            maxAttempts: 3,
            retryDelayNs: 1_000_000
        )
        #expect(persistentCalls == 3)
        #expect(persistent == .failure(.secureHold(SecureFieldMask.Hold.webFieldUnknown.overlayText)))
    }

    // MARK: - End-to-end against the real Python brain with a scripted fake model

    @Test(.enabled(if: RegionSelectionClientTests.hasVenv))
    func endToEndRegionPointLandsOnFixtureAppSearchButton() async throws {

        // Model FixtureApp's bottom-right window layout (420x340 at (1052, 602) on a 1512x982 Retina display)
        // with its Search button at global (1360, 668, 68, 28) -> center (1394, 682).
        let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2)
        let fixtureWindow = CGRect(x: 1052, y: 602, width: 420, height: 340)
        let searchButton = CGRect(x: 1360, y: 668, width: 68, height: 28)
        let selection = CGRect(x: 1260, y: 630, width: 190, height: 110)

        let fullImage = try makeImage(width: 3024, height: 1964) { px, py in
            let gx = Double(px) / 2.0, gy = Double(py) / 2.0
            if searchButton.contains(CGPoint(x: gx, y: gy)) { return (40, 110, 240) }
            if fixtureWindow.contains(CGPoint(x: gx, y: gy)) { return (245, 245, 245) }
            return (30, 30, 30)
        }
        let capture = FrozenDisplayCapture(
            image: fullImage,
            display: display,
            windows: [RegionWindow(id: 7, pid: 1234, owner: "FixtureApp", frame: fixtureWindow, isTarget: true)],
            privateTargetApp: "FixtureApp",
            targetWindows: [fixtureWindow]
        )
        let model = RegionSelectionModel(capture: capture)
        // Drag-select around FixtureApp's Search button.
        model.pointerDown(at: CGPoint(x: selection.minX, y: selection.minY))
        model.pointerDragged(to: CGPoint(x: selection.maxX, y: selection.maxY))
        model.pointerUp(at: CGPoint(x: selection.maxX, y: selection.maxY))
        #expect(model.phase == .editing)

        // Draw a pen circle near the button and a blur box away from it.
        model.tool = .pen
        model.pointerDown(at: CGPoint(x: 1370, y: 680))
        model.pointerDragged(to: CGPoint(x: 1410, y: 680))
        model.pointerUp(at: CGPoint(x: 1410, y: 680))
        model.tool = .blur
        model.pointerDown(at: CGPoint(x: 1270, y: 640))
        model.pointerDragged(to: CGPoint(x: 1320, y: 670))
        model.pointerUp(at: CGPoint(x: 1320, y: 670))
        model.question = "which button starts the search?"

        let rendered: RegionCrop.Rendered
        switch model.ask() {
        case .success(let out): rendered = out.crop
        case .failure(let err):
            Issue.record("ask failed: \(err)")
            return
        }

        // Compute the crop pixel coordinates of FixtureApp's Search button center.
        let buttonShot = try #require(rendered.mapping.toShot(Double(searchButton.midX), Double(searchButton.midY)))

        // Write a fake model script answering `point X Y` and `circle X Y R` in crop pixels.
        let scriptURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("freefall-region-e2e-\(UUID().uuidString).txt")
        defer { try? FileManager.default.removeItem(at: scriptURL) }
        let script = """
        say "Press the Search button."
        point \(buttonShot.x) \(buttonShot.y) "Search"
        circle \(buttonShot.x) \(buttonShot.y) 24
        """
        try script.write(to: scriptURL, atomically: true, encoding: .utf8)

        // Keep tmpHome short so `$HOME/.freefall/control-<port>.sock` stays well
        // under macOS's 104-byte AF_UNIX sun_path limit.
        let baseTemp = FileManager.default.temporaryDirectory
        let tmpParent = baseTemp.path.count <= 64 ? baseTemp : URL(fileURLWithPath: "/tmp", isDirectory: true)
        let tmpHome = tmpParent.appendingPathComponent("ff-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try FileManager.default.createDirectory(at: tmpHome, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmpHome) }

        let port = freePort()
        let brain = BrainProcess()
        brain.install = BrainLaunch.Install(python: Self.venvPython, root: Self.root)
        brain.logURL = tmpHome.appendingPathComponent("brain.log")
        var env = ProcessInfo.processInfo.environment.filter {
            !$0.key.hasSuffix("_API_KEY") && !$0.key.hasPrefix("FREEFALL_")
        }
        env["HOME"] = tmpHome.path
        env["FREEFALL_DATA_DIR"] = tmpHome.appendingPathComponent(".freefall").path
        env["FREEFALL_FAKE_SCRIPT_FILE"] = scriptURL.path
        brain.baseEnvironment = env
        defer { brain.stop() }

        let started = brain.start(host: "127.0.0.1", port: port, providerSpec: "fake:region-e2e", keys: [:])
        #expect(started == .started, "brain failed to start: \(started)")

        var cfg = SessionConfig()
        let url = URL(string: "ws://127.0.0.1:\(port)/v1/session")!
        let own = try #require(brain.ownerConnection(for: url))
        cfg.brainURL = own.url
        cfg.ownerToken = own.token
        cfg.mode = .guide
        cfg.captureMode = .app
        cfg.targetApp = "FixtureApp"
        cfg.captureEnabled = false  // NO full-screen frames ever sent!
        cfg.inputTap = false
        cfg.flyToTargets = false

        let overlay = OverlayController()
        let session = ClientSession(config: cfg, overlay: overlay)
        session.drawLookup = { _, _, _ in (nil, []) }
        defer { session.close() }

        var connected = false
        var fullScreenFramesSent = 0
        var said: [String] = []
        var marks: [GuideMark] = []
        var taskDone = false
        session.events.connected = { _ in connected = true }
        session.events.frame = { _ in fullScreenFramesSent += 1 }
        session.events.say = { said.append($0) }
        session.events.guide = { marks.append($0) }
        session.events.task = { if $0.state == "done" { taskDone = true } }

        session.start()
        await waitUntil { connected }
        #expect(connected)

        // Send ONLY the cropped region request.
        session.sendRegionRequest(text: "which button starts the search?", crop: rendered)
        await waitUntil { taskDone }

        #expect(taskDone)
        #expect(fullScreenFramesSent == 0)
        #expect(said.contains("Press the Search button."))

        // Verify the Guide point and circle land squarely on FixtureApp's Search button on the real screen!
        let point = try #require(marks.first { $0.kind == "point" }?.point)
        #expect(searchButton.contains(point), "point \(point) missed Search button \(searchButton)")
        #expect(abs(Double(point.x) - Double(searchButton.midX)) <= 1.0)
        #expect(abs(Double(point.y) - Double(searchButton.midY)) <= 1.0)

        let circle = try #require(marks.first { $0.kind == "circle" }?.rect)
        #expect(searchButton.contains(CGPoint(x: circle.midX, y: circle.midY)), "circle center missed Search button")
        #expect(abs(Double(circle.width) - 24.0) <= 0.5)  // 24 px radius on 2x Retina = 12 pt radius = 24 pt diameter
        #expect(session.executor.postedCount == 0)  // Guide never acts
    }
}
