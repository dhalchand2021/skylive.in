import AppKit
import FreefallClient

/// Offline integration test. No global input monitor, live agent, accessibility
/// prompt or real procedure library is used in the exercise.
enum MimicTest {
    static func run(_ out: URL) {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let suite = "ai.korev.vox.test." + UUID().uuidString
        let store = UserDefaults(suiteName:suite)!
        store.set("Demo",forKey:"provider")
        AppState.store = store
        AppState.memoryDirectory = out.appendingPathComponent("memory")
        HistoryStore.enabled = false
        KeychainStore.service = suite
        let dir = out.appendingPathComponent(UUID().uuidString)
        let m = Mimic(testDirectory:dir)
        m.start(.observing)
        for key in ["+1","+5","×2"] { m.practice(key) }
        m.stop("Fin")
        guard m.count == 12, m.steps.count == 3, !AppState.shared.mimicActive else { exit(2) }
        m.name = "Mon premier calcul"
        m.save()
        let copy = Mimic(testDirectory:dir)
        copy.readLibrary()
        guard let r = copy.library.first, r.steps == m.steps, r.valid,
              !r.steps[0].matches(r.steps[1]) else { exit(3) }
        copy.load(r)
        copy.start(.playing)
        copy.stop("Test interruption")
        DispatchQueue.main.asyncAfter(deadline:.now()+0.85) {
            guard copy.index == 0, copy.count == 0, !copy.busy else { exit(4) }
            copy.start(.playing)
            DispatchQueue.main.asyncAfter(deadline:.now()+2.6) {
                guard copy.count == 12, !copy.busy, copy.index == 3 else { exit(5) }
                let w = SelfTest.window(MimicView(m:copy))
                DispatchQueue.main.asyncAfter(deadline:.now()+0.45) {
                    SelfTest.png(w,to:out.appendingPathComponent("MIMIC.png"))
                    copy.persist([])
                    m.readLibrary()
                    guard m.library.isEmpty else { exit(6) }
                    store.removePersistentDomain(forName:suite)
                    print("MIMIC OK · 3 steps · 12 · saved, reloaded, cancelled, replayed, deleted")
                    exit(0)
                }
            }
        }
        app.run()
    }
}
