import Foundation
import FreefallClient
@testable import FreefallCore
import Testing
@testable import FreefallApp

private let catalogOutput = #"{"vendor":"github-copilot","status":"signed-in","login":"example","models":[{"id":"first","name":"First"},{"id":"custom-copilot-model","name":"Second"}]}"#
private let shrunkCatalogOutput = #"{"vendor":"github-copilot","status":"signed-in","login":"example","models":[{"id":"first","name":"First"}]}"#
private let signedOutOutput = #"{"vendor":"github-copilot","status":"signed-out","login":"","models":[]}"#

@Suite struct GitHubCopilotStatusTests {
    @Test func malformedOrFailedCatalogCannotLookSignedIn() {
        #expect(GitHubCopilot.decode(exitCode: 1, output: catalogOutput).signIn == .unknown)
        #expect(GitHubCopilot.decode(exitCode: 0, output: catalogOutput + "private detail").signIn == .unknown)
        #expect(GitHubCopilot.decode(exitCode: 1, output: signedOutOutput).signIn == .signedOut)
    }

    @Test func checksTheBrainCommandWithoutSurfacingDiagnostics() {
        let result = GitHubCopilot.check(tool: { arguments in
            #expect(arguments == ["models", "--provider", "github-copilot", "--vision", "--json"])
            return BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c",
                "echo 'private diagnostic' >&2; echo '\(catalogOutput)'"])
        }, environment: [:], home: FileManager.default.temporaryDirectory.path)
        #expect(result.signIn == .signedIn && result.login == "example")
        #expect(result.models.map(\.name) == ["First", "Second"])
    }

    @Test func failuresNeverLookSignedInAndAStalledCheckEnds() {
        let home = FileManager.default.temporaryDirectory.path
        let missingBrain = GitHubCopilot.check(tool: { _ in throw CocoaError(.fileNoSuchFile) },
                                               environment: [:], home: home)
        #expect(missingBrain.signIn == .brainUnavailable)
        let failed = GitHubCopilot.check(tool: { _ in
            BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c", "printf 'signed-in\\n'; exit 1"])
        }, environment: [:], home: home)
        #expect(failed.signIn == .unknown)
        let stalled = GitHubCopilot.check(tool: { _ in
            BrainLaunch.Command(executable: "/bin/sleep", arguments: ["30"])
        }, environment: [:], home: home, timeout: 0.05)
        #expect(stalled.signIn == .unknown)
        #expect(GitHubCopilot.SignIn.signedOut.help?.contains("copilot login") == true)
        #expect(GitHubCopilot.SignIn.missing.help?.contains("Install GitHub Copilot CLI") == true)
        #expect(GitHubCopilot.SignIn.unknown.help?.contains("Check again") == true)
    }
}

@MainActor
@Suite struct GitHubCopilotModelTests {
    /// One settings suite per test, named after it: tests run in parallel, and
    /// a fixed name (unlike a UUID) leaves no new file behind on every run.
    private func suiteName(_ test: String) -> String { "ai.freefall.copilot-tests.\(test.prefix { $0 != "(" })" }

    private func store(_ test: String = #function) -> UserDefaults {
        UserDefaults().removePersistentDomain(forName: suiteName(test))
        return UserDefaults(suiteName: suiteName(test))!
    }

    private func forget(_ test: String = #function) { UserDefaults().removePersistentDomain(forName: suiteName(test)) }

    private func state(_ store: UserDefaults) -> AppState {
        let s = AppState(store: store)
        s.keyIsSaved = { _ in false }
        s.chatgptSignIn = .missing
        s.agentAccounts = [.codex: .missing, .claude: .missing, .antigravity: .missing]
        return s
    }

    private func finishCheck(_ state: AppState) async throws {
        for _ in 0..<200 where state.copilot.signIn == .checking {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        #expect(state.copilot.signIn != .checking)
    }

    @Test func signedInAndSignedOutRechecksDoNotSwitchOrRestartTheModel() async throws {
        let defaults = store()
        defer { forget() }
        defaults.set("Demo", forKey: "provider")
        defaults.set("demo", forKey: "model")
        let s = state(defaults)
        var applied = 0
        s.applyBrainSettings = { applied += 1 }
        s.copilotStatusTool = { _ in
            BrainLaunch.Command(executable: "/bin/echo", arguments: [catalogOutput])
        }
        s.checkGitHubCopilot()
        #expect(s.copilot.signIn == .checking)
        s.checkGitHubCopilot() // an in-flight recheck is ignored
        try await finishCheck(s)
        #expect(s.copilot.signIn == .signedIn)
        #expect(s.provider == "Demo" && s.model == "demo")
        #expect(applied == 0)
        #expect(s.session == nil)

        s.chooseModel(GitHubCopilot.providerName)
        s.model = "custom-copilot-model"
        #expect(applied == 1)
        s.copilotStatusTool = { _ in
            BrainLaunch.Command(executable: "/bin/sh", arguments: ["-c", "echo '\(signedOutOutput)'; exit 1"])
        }
        s.checkGitHubCopilot()
        try await finishCheck(s)
        #expect(s.copilot.signIn == .signedOut)
        #expect(s.provider == GitHubCopilot.providerName && s.model == "custom-copilot-model")
        #expect(applied == 1)
        #expect(s.session == nil)
        #expect(defaults.string(forKey: "provider") == GitHubCopilot.providerName)
    }

    @Test func anExplicitCopilotChoiceSurvivesRelaunchAndTheChatGPTToggle() {
        let defaults = store()
        defer { forget() }
        defaults.set("OpenAI", forKey: "provider")
        defaults.set("saved-openai-model", forKey: "model")
        let s = state(defaults)
        var applied = 0
        s.applyBrainSettings = { applied += 1 }
        s.chooseModel(GitHubCopilot.providerName)
        s.copilot = GitHubCopilot.decode(exitCode: 0, output: catalogOutput)
        #expect(s.model.isEmpty && s.selectedCopilotModel == nil, "Copilot has no preselected model: the user picks")
        #expect(s.copilotSummary.contains("@example"))
        s.selectCopilotModel("not-available")
        #expect(s.model.isEmpty && applied == 1)
        s.selectCopilotModel("custom-copilot-model")
        #expect(s.selectedCopilotModel?.name == "Second")
        s.selectCopilotModel("custom-copilot-model")
        #expect(applied == 2)

        let relaunched = state(defaults)
        relaunched.applyBrainSettings = { applied += 1 }
        #expect(relaunched.providerSpec == "github-copilot:custom-copilot-model")
        #expect(!relaunched.providerPickedForMe)
        relaunched.chooseModel(GitHubCopilot.providerName)
        #expect(applied == 2, "choosing the selected provider again changes nothing")
        relaunched.setUseChatGPTPlan(true)
        #expect(relaunched.provider == ChatGPTPlan.providerName)
        relaunched.setUseChatGPTPlan(false)
        #expect(relaunched.providerSpec == "github-copilot:custom-copilot-model")
        #expect(state(defaults).providerSpec == "github-copilot:custom-copilot-model")
    }

    /// The contributor's check: an automatic first pick, then Copilot chosen
    /// by hand; the list is refreshed without the saved model; relaunch. The
    /// choice is kept and the app asks for a replacement, never picks one.
    @Test func aCopilotModelThatLeftTheCatalogAsksForAReplacementAfterRelaunch() async throws {
        KeychainStore.service = "ai.freefall.copilot-tests"  // never the real keys
        AppState.keyPresence.clear()
        let defaults = store()
        defer { forget() }
        let s = state(defaults)
        #expect(s.providerPickedForMe, "a fresh install starts on the app's own pick")
        s.applyBrainSettings = {}
        s.copilot = GitHubCopilot.decode(exitCode: 0, output: catalogOutput)
        s.chooseModel(GitHubCopilot.providerName)
        s.selectCopilotModel("custom-copilot-model")
        #expect(!s.providerPickedForMe)

        // Refresh: the account no longer offers the saved model.
        s.copilotStatusTool = { _ in BrainLaunch.Command(executable: "/bin/echo", arguments: [shrunkCatalogOutput]) }
        s.checkGitHubCopilot()
        try await finishCheck(s)
        #expect(s.providerSpec == "github-copilot:custom-copilot-model", "a refresh never changes the choice")
        #expect(s.selectedCopilotModel == nil)

        // Relaunch: the first-model pick leaves the user's choice alone.
        let relaunched = state(defaults)
        relaunched.copilotStatusTool = { _ in BrainLaunch.Command(executable: "/bin/echo", arguments: [shrunkCatalogOutput]) }
        var picked = false
        relaunched.pickFirstModel { picked = true }
        #expect(picked && relaunched.provider == GitHubCopilot.providerName)
        relaunched.consent.accept(relaunched.recipients(includeLive: false))
        var started: [String] = []
        relaunched.ensureBrain = { [weak relaunched] _, _ in started.append(relaunched?.providerSpec ?? "") }
        relaunched.connect()
        #expect(relaunched.copilot.signIn == .checking, "the catalog is checked before anything is sent")
        try await finishCheck(relaunched)
        #expect(started.isEmpty)
        guard case .unreachable(let why) = relaunched.status else {
            Issue.record("expected a request to choose another model, got \(relaunched.status)")
            return
        }
        #expect(why.contains("custom-copilot-model") && why.contains("Choose another"))
        #expect(relaunched.providerSpec == "github-copilot:custom-copilot-model")
        #expect(!relaunched.providerPickedForMe)
        #expect(defaults.string(forKey: "model") == "custom-copilot-model")

        relaunched.selectCopilotModel("first")
        #expect(started == ["github-copilot:first"])
    }

    @Test func aSavedModelStillInTheCatalogConnectsAfterTheLaunchCheck() async throws {
        let defaults = store()
        defer { forget() }
        defaults.set(GitHubCopilot.providerName, forKey: "provider")
        defaults.set("custom-copilot-model", forKey: "model")
        let s = state(defaults)
        s.copilotStatusTool = { _ in BrainLaunch.Command(executable: "/bin/echo", arguments: [catalogOutput]) }
        s.consent.accept(s.recipients(includeLive: false))
        var started: [String] = []
        s.ensureBrain = { [weak s] _, _ in started.append(s?.providerSpec ?? "") }
        s.connect()
        #expect(started.isEmpty)
        try await finishCheck(s)
        #expect(started == ["github-copilot:custom-copilot-model"])
    }

    @Test func readinessNeverReplacesTheSavedModel() {
        let listed = GitHubCopilot.decode(exitCode: 0, output: catalogOutput)
        #expect(GitHubCopilot.readiness(model: "first", catalog: .init(signIn: .unchecked)) == .checking)
        #expect(GitHubCopilot.readiness(model: "first", catalog: listed) == .ready)
        #expect(GitHubCopilot.readiness(model: "", catalog: listed) == .choose(GitHubCopilot.chooseMessage))
        guard case .choose(let why) = GitHubCopilot.readiness(model: "retired", catalog: listed) else {
            Issue.record("a retired model must ask for a choice")
            return
        }
        #expect(why.contains("retired"))
        // The check failed: the brain reports it (and refuses an unknown model).
        #expect(GitHubCopilot.readiness(model: "first", catalog: .init(signIn: .unknown)) == .ready)
        #expect(GitHubCopilot.readiness(model: "", catalog: .init(signIn: .signedOut)) == .choose(GitHubCopilot.chooseMessage))
    }

    @Test func choosingAModelResumesAConnectionWaitingForSelection() {
        let defaults = store()
        defer { forget() }
        defaults.set(GitHubCopilot.providerName, forKey: "provider")
        let s = state(defaults)
        s.copilot = GitHubCopilot.decode(exitCode: 0, output: catalogOutput)
        s.consent.accept(s.recipients(includeLive: false))
        var started: [String] = []
        s.ensureBrain = { [weak s] _, _ in started.append(s?.providerSpec ?? "") }
        s.connect()
        #expect(started.isEmpty)
        s.selectCopilotModel("custom-copilot-model")
        #expect(started == ["github-copilot:custom-copilot-model"])
    }

    @Test func aMissingOrStaleModelNeedsAnExplicitChoice() {
        let defaults = store()
        defer { forget() }
        defaults.set(GitHubCopilot.providerName, forKey: "provider")
        let s = state(defaults)
        s.copilot = GitHubCopilot.decode(exitCode: 0, output: catalogOutput)
        let page = OnboardingView(state: s, flow: .walked(to: .agent))
        #expect(s.model.isEmpty && !page.primaryEnabled)
        s.model = "retired"
        #expect(s.selectedCopilotModel == nil && !page.primaryEnabled)
        s.selectCopilotModel("first")
        #expect(s.providerSpec == "github-copilot:first" && page.primaryEnabled)
        s.copilot = .init(signIn: .signedIn)
        #expect(!page.primaryEnabled && s.model == "first")
    }

    @Test func onboardingListsCopilotWithTheSignedInAgentsAndKeepsItsSetupErrorVisible() async {
        let defaults = store()
        defer { forget() }
        let s = state(defaults)
        // Missing, like any agent CLI that is not on this Mac: not shown.
        s.copilot = .init(signIn: .missing)
        var labels = await spoken(.agent, s).map(\.label)
        #expect(!labels.contains { $0.contains("Copilot") })
        // On this Mac but signed out: one line on how to sign in, as for Codex.
        s.copilot = .init(signIn: .signedOut)
        labels = await spoken(.agent, s).map(\.label)
        #expect(labels.contains(OnboardingView.copilotSignedOutLine))
        #expect(!labels.contains("Use GitHub Copilot"))
        // Signed in: a row with the other signed-in agents, no key asked for.
        s.copilot = GitHubCopilot.decode(exitCode: 0, output: catalogOutput)
        labels = await spoken(.agent, s).map(\.label)
        #expect(labels.contains("Use GitHub Copilot"))
        #expect(!labels.contains("OpenAI API key"))
        #expect(!labels.contains(where: { $0.contains("No signed-in agent found") }))

        // Chosen, then signed out: the row, the picker and the help stay.
        s.chooseModel(GitHubCopilot.providerName)
        s.copilot = .init(signIn: .signedOut)
        labels = await spoken(.agent, s).map(\.label)
        #expect(labels.contains("GitHub Copilot: selected"))
        #expect(labels.contains("Copilot model"))
        #expect(labels.contains { $0.contains("copilot login") })
        #expect(!labels.contains { $0.hasSuffix("API key") })
        #expect(s.provider == GitHubCopilot.providerName)
        // Chosen and missing: how to install it.
        s.copilot = .init(signIn: .missing)
        labels = await spoken(.agent, s).map(\.label)
        #expect(labels.contains("Install Copilot CLI"))
    }
}
