import AppKit
import FreefallClient
import FreefallCore
import SwiftUI

struct MimicStep: Codable, Equatable {
    let role, label, identifier, previous: String
    let x, y: Double
    let delay: Double

    func matches(_ other: Self) -> Bool {
        role == other.role && label == other.label && identifier == other.identifier &&
        previous == other.previous && abs(x - other.x) < 3 && abs(y - other.y) < 3
    }
}

struct MimicRecipe: Codable, Identifiable {
    let id: UUID
    let name, bundle, app: String
    let steps: [MimicStep]
    var valid: Bool {
        !name.isEmpty && !bundle.isEmpty && (1...60).contains(steps.count) &&
        steps.allSatisfy { !$0.label.isEmpty && $0.x.isFinite && $0.y.isFinite &&
            (0.6...5).contains($0.delay) && ["AXButton","AXCheckBox","AXRadioButton","exercise"].contains($0.role) }
    }
}

final class Mimic: NSObject, ObservableObject, NSWindowDelegate {
    static let shared = Mimic()
    static let practice = "vox:practice"
    static let keys = ["+1", "+5", "×2", "Remise à zéro"]
    @Published var choices: [NSRunningApplication] = []
    @Published var bundle = practice
    @Published var name = ""
    @Published var steps: [MimicStep] = []
    @Published var library: [MimicRecipe] = []
    @Published var message = "Essayez +1, +5 et ×2, puis arrêtez et enregistrez."
    @Published var phase = Phase.idle
    @Published var index = 0
    @Published var count = 0
    @Published var confirm = false
    @Published var selected: UUID?
    enum Phase { case idle, observing, playing }
    var busy: Bool { phase != .idle }
    var exercise: Bool { bundle == Self.practice }
    var target: NSRunningApplication?
    var applicationName: String { exercise ? "Atelier de test" : choices.first { $0.bundleIdentifier == bundle }?.localizedName ?? bundle }
    var automatic: Bool {
        if exercise { return true }
        guard bundle == "com.apple.calculator" else { return false }
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: bundle)
        return apps.count == 1 && apps.first?.bundleURL?.standardizedFileURL.path == "/System/Applications/Calculator.app"
    }
    private var panel: NSPanel?
    private var monitor: Any?
    private var local: Any?
    private var watch: Timer?
    private var work: DispatchWorkItem?
    private var generation = UUID()
    private var last = 0.0
    private var deadline = 0.0
    private var autoRun = false
    private var ready = false
    private var lastAction = 0.0
    private var pressed: (MimicStep, CGPoint)?
    private let testDirectory: URL?
    init(testDirectory: URL? = nil) {
        self.testDirectory = testDirectory
        super.init()
    }
    private var directory: URL {
        if let testDirectory { return testDirectory }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("KOREV Vox/MIMIC", isDirectory: true)
    }
    private var file: URL { directory.appendingPathComponent("procedures.json") }
    private var readable = true

    func show() {
        if let panel, panel.isVisible { panel.orderFrontRegardless(); return }
        refresh()
        readLibrary()
        present()
    }
    func readLibrary() {
        if FileManager.default.fileExists(atPath: file.path) {
            do {
                let saved = try JSONDecoder().decode([MimicRecipe].self, from: Data(contentsOf: file))
                guard saved.allSatisfy({ $0.valid }) else { throw CocoaError(.fileReadCorruptFile) }
                library = saved
            } catch { readable = false; message = "Bibliothèque illisible. Le fichier existant est protégé." }
        }
    }
    private func present() {
        let p = NSPanel(contentRect: NSRect(x: 0,y: 0,width: 410,height: 610),
                        styleMask: [.titled,.closable,.nonactivatingPanel], backing: .buffered, defer: false)
        p.title = "KOREV Vox · MIMIC"
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.isFloatingPanel = true
        p.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
        p.delegate = self
        p.contentView = NSHostingView(rootView: MimicView(m: self))
        if let f = NSScreen.main?.visibleFrame { p.setFrameTopLeftPoint(NSPoint(x:f.maxX-430,y:f.maxY-20)) }
        panel = p
        p.makeKeyAndOrderFront(nil)
    }
    func windowDidMiniaturize(_ notification: Notification) { stop("Fenêtre réduite.") }
    func windowWillClose(_ notification: Notification) { stop("Session fermée.") }
    func refresh() {
        var ids = Set<String>()
        choices = NSWorkspace.shared.runningApplications.filter {
            guard $0.activationPolicy == .regular, !$0.isTerminated, let id = $0.bundleIdentifier,
                  id != Bundle.main.bundleIdentifier else { return false }
            return ids.insert(id).inserted
        }.sorted { ($0.localizedName ?? "") < ($1.localizedName ?? "") }
    }
    func persist(_ list: [MimicRecipe]) {
        guard readable else { message = "Écriture bloquée pour préserver le fichier existant."; return }
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            try JSONEncoder().encode(list).write(to: file, options: .atomic)
            library = list
            message = "Bibliothèque locale mise à jour."
        } catch { message = "Échec de l’enregistrement local." }
    }
    func save() {
        let title = String(name.trimmingCharacters(in: .whitespacesAndNewlines).prefix(80))
        let entry = MimicRecipe(id: UUID(), name: title, bundle: bundle, app: applicationName, steps: steps)
        guard !busy, entry.valid else { return }
        persist([entry]+library)
        if library.first?.id == entry.id { selected = entry.id }
    }
    func load(_ entry: MimicRecipe) {
        guard !busy else { return }
        refresh()
        bundle = entry.bundle; steps = entry.steps; name = entry.name; index = 0; selected = entry.id
        message = "Vérifiez les étapes et replacez l’application dans son état initial."
    }
    func clear() {
        guard !busy else { return }
        selected = nil; steps = []; name = ""; count = 0; index = 0
        message = "Choisissez une application puis lancez l’observation."
    }
    func start(_ mode: Phase) {
        guard !busy, mode != .idle, mode != .playing || !steps.isEmpty else { return }
        if !exercise {
            guard AXIsProcessTrusted() else {
                message = "Autorisez KOREV Vox dans Réglages système → Confidentialité et sécurité → Accessibilité, puis réessayez."
                AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
                return
            }
            let running = NSRunningApplication.runningApplications(withBundleIdentifier: bundle)
            guard running.count == 1, let app = running.first, !app.isTerminated,
                  app.processIdentifier != ProcessInfo.processInfo.processIdentifier else {
                message = "Ouvrez une seule instance de l’application choisie."; return
            }
            target = app
        }
        guard AppState.shared.pauseForMimic() else { message = "Terminez la tâche ou la session vocale en cours."; return }
        autoRun = automatic
        phase = mode; index = 0; count = 0; ready = exercise; lastAction = 0
        if mode == .observing { steps = []; selected = nil }
        let now = ProcessInfo.processInfo.systemUptime
        last = now; deadline = now + 300
        message = mode == .observing ? "Observation active · Échap pour arrêter." : "Lecture en cours · Échap pour arrêter."
        local = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            if e.keyCode == 53 { self?.stop("Arrêt demandé."); return nil }
            if self?.exercise == false { self?.stop("Arrêt au clavier.") }
            return e
        }
        if !exercise {
            guard let app = target else { stop("Application indisponible."); return }
            panel?.resignKey()
            guard app.isActive || app.activate(options: []) else { stop("Placez l’application au premier plan."); return }
            monitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown,.leftMouseUp,.leftMouseDragged,
                .rightMouseDown,.otherMouseDown,.scrollWheel,.keyDown]) { [weak self] e in self?.receive(e) }
            guard monitor != nil else { stop("Observation indisponible. Vérifiez les autorisations."); return }
        }
        watch = Timer.scheduledTimer(withTimeInterval: 0.15, repeats: true) { [weak self] _ in
            guard let self, self.busy else { return }
            if let p = self.panel, !p.isVisible || NSApp.isHidden {
                self.stop("Fenêtre MIMIC masquée."); return
            }
            if ProcessInfo.processInfo.systemUptime >= self.deadline { self.stop("Fin de session après 5 minutes."); return }
            if !self.exercise {
                if self.front { self.ready = true }
                else if self.ready || ProcessInfo.processInfo.systemUptime - self.last > 3 {
                    self.stop("Application au premier plan modifiée.")
                }
            }
        }
        if mode == .playing { schedule() }
    }
    private var front: Bool {
        guard let app = target, !app.isTerminated, app.bundleIdentifier == bundle else { return false }
        return NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier
    }
    func stop(_ text: String) {
        guard busy else { return }
        generation = UUID(); work?.cancel(); work = nil
        watch?.invalidate(); watch = nil
        if let monitor { NSEvent.removeMonitor(monitor) }
        if let local { NSEvent.removeMonitor(local) }
        monitor = nil; local = nil; pressed = nil; target = nil
        phase = .idle; message = text
        AppState.shared.mimicActive = false
    }
    private func append(_ step: MimicStep) {
        steps.append(step); last = ProcessInfo.processInfo.systemUptime
        if steps.count == 60 { stop("Limite de 60 étapes atteinte.") }
    }
    private var interval: Double { min(5,max(0.6,ProcessInfo.processInfo.systemUptime-last)) }
    func practice(_ label: String) {
        guard exercise, Self.keys.contains(label), phase != .playing else { return }
        if phase == .observing {
            append(MimicStep(role:"exercise",label:label,identifier:"",previous:"",x:0,y:0,delay:interval))
        }
        calculate(label)
    }
    private func calculate(_ label: String) {
        switch label {
        case "+1": count += 1
        case "+5": count += 5
        case "×2": count = min(count*2,99999999)
        default: count = 0
        }
    }
    private func receive(_ e: NSEvent) {
        guard busy, !exercise else { return }
        if e.type == .keyDown { stop("Arrêt au clavier. Aucune saisie conservée."); return }
        guard front, phase == .observing else { stop("Intervention détectée. Lecture interrompue."); return }
        guard let cg = e.cgEvent, cg.getIntegerValueField(.eventSourceUserData) != Freefall.eventTag,
              e.modifierFlags.intersection([.command,.option,.control,.shift]).isEmpty else {
            stop("Geste non pris en charge."); return
        }
        let p = cg.location
        if e.type == .leftMouseDown, let (step,_) = resolve(at:p, expected:nil) {
            pressed = (step,p)
        } else if e.type == .leftMouseUp, let (step,origin) = pressed, hypot(origin.x-p.x,origin.y-p.y) < 5 {
            pressed = nil; append(step)
        } else { stop("Geste non reconnu. Seuls les clics simples sur des boutons nommés sont pris en charge.") }
    }
    // Never read a text field, clipboard, screenshot or keyboard character.
    private func resolve(at point: CGPoint?, expected: MimicStep?) -> (MimicStep, AXNode)? {
        guard front, let pid = target?.processIdentifier else { return nil }
        let app = AXNode.application(pid:pid)
        AXUIElementSetMessagingTimeout(app.element,0.3)
        guard let raw = app.attr(kAXFocusedWindowAttribute), CFGetTypeID(raw) == AXUIElementGetTypeID() else { return nil }
        let window = AXNode(raw as! AXUIElement)
        guard let frame = window.frame else { return nil }
        let p = point ?? CGPoint(x:frame.minX+(expected?.x ?? 0),y:frame.minY+(expected?.y ?? 0))
        guard frame.contains(p), var node = AXNode.systemWide.element(at:p) else { return nil }
        for _ in 0..<4 {
            guard node.pid == pid else { return nil }
            if ["AXButton","AXCheckBox","AXRadioButton"].contains(node.role) { break }
            guard ["AXStaticText","AXImage","AXGroup"].contains(node.role), let parent = node.parent else { return nil }
            node = parent
        }
        guard ["AXButton","AXCheckBox","AXRadioButton"].contains(node.role), node.enabled,
              node.actions.contains(kAXPressAction), let bounds = node.frame, bounds.contains(p),
              let owner = node.attr(kAXWindowAttribute), CFEqual(owner,raw) else { return nil }
        let label = (node.title.isEmpty ? node.label : node.title).trimmingCharacters(in:.whitespacesAndNewlines)
        guard !label.isEmpty, label.count <= 100, node.identifier.count <= 150 else { return nil }
        let step = MimicStep(role:node.role,label:label,identifier:node.identifier,
            previous:node.role == "AXButton" ? "" : (node.attr(kAXValueAttribute) as? NSNumber)?.stringValue ?? "",x:bounds.midX-frame.minX,y:bounds.midY-frame.minY,delay:interval)
        return (step,node)
    }
    private func schedule() {
        guard phase == .playing else { return }
        if index == steps.count { stop("Terminé · \(index) étapes reproduites."); return }
        if !autoRun { message = "Vérifiez la cible puis validez chaque action."; return }
        let token = generation
        let item = DispatchWorkItem { [weak self] in
            guard let self, self.generation == token else { return }
            self.next()
        }
        work = item
        DispatchQueue.main.asyncAfter(deadline:.now()+steps[index].delay,execute:item)
    }
    func next() {
        guard phase == .playing, steps.indices.contains(index) else { return }
        let now = ProcessInfo.processInfo.systemUptime
        guard now - lastAction >= 0.45 else { return }
        lastAction = now
        let step = steps[index]
        if exercise, step.role == "exercise", Self.keys.contains(step.label) { calculate(step.label) }
        else {
            guard front, let (actual,node) = resolve(at:nil,expected:step), step.matches(actual), front else {
                stop("Étape \(index+1) interrompue · bouton, fenêtre ou état différent."); return
            }
            guard node.perform(kAXPressAction) else { stop("Action refusée. Vérifiez l’état avant de reprendre."); return }
        }
        index += 1; schedule()
    }
}
