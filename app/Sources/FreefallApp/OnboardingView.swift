import AppKit
import FreefallClient
import FreefallCore
import SwiftUI

/// First run: three steps (Agent, Permissions, Voice), then an optional
/// practice run. FreefallCore `OnboardingFlow` holds the order and the gates.
/// 720 x 700, hidden title bar. The agent page and the voice page live in
/// OnboardingAgentStep.swift and OnboardingVoiceStep.swift.
///
/// Gates kept from before: nothing is captured or sent before the disclosure
/// is accepted for everyone who would receive data (`AppState.connect()`
/// still refuses on its own), Skip never passes the disclosure or the
/// permissions page, and the only thing that can send (a dry run on your own
/// screen) needs the consent at that moment. A first run that is closed or
/// relaunched resumes on the page it left (`OnboardingFlow.resume`).
struct OnboardingView: View {
    @ObservedObject var state: AppState
    @StateObject var perms = PermissionsModel()
    @StateObject var mic = MicrophonePermission()
    @StateObject var speech: SpeechModels
    @ViewState var flow: OnboardingFlow
    @ViewState var keyDraft = KeychainDraft()
    @ViewState var keyCheck: KeyCheckPhase = .idle
    @ViewState var manualOpen: Bool?
    @ViewState var apps: [String] = []
    @ViewState var guide: GuidePhase
    @ViewState var guideTask: Task<Void, Never>?
    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.colorScheme) var scheme
    @Environment(\.onboardingStatic) var isStatic
    @ScaledMetric(relativeTo: .largeTitle) var titleSize: CGFloat = 28
    @ScaledMetric(relativeTo: .title3) var subtitleSize: CGFloat = 15
    /// Screenshots only: Accessibility, Screen Recording, Microphone as shown.
    var previewGrants: [Bool]?
    var finish: () -> Void

    static let size = CGSize(width: 720, height: 700)
    /// The practice stage's height (PracticeStage coordinates).
    static let practiceHeight: CGFloat = 168

    init(state: AppState, flow: OnboardingFlow = OnboardingFlow(), guide: GuidePhase = .idle,
         previewGrants: [Bool]? = nil, speechPreview: SpeechInstall? = nil, keyCheck: KeyCheckPhase = .idle,
         manualOpen: Bool? = nil, finish: @escaping () -> Void = {}) {
        self.state = state
        _flow = State(initialValue: flow)
        _guide = State(initialValue: guide)
        _speech = StateObject(wrappedValue: SpeechModels(preview: speechPreview))
        _keyCheck = State(initialValue: keyCheck)
        _manualOpen = State(initialValue: manualOpen)
        self.previewGrants = previewGrants
        self.finish = finish
    }

    var facts: OnboardingFlow.Facts {
        OnboardingFlow.Facts(consentCovered: state.disclosureAccepted, permissionsGranted: grantedCount == 3)
    }

    var body: some View {
        ZStack {
            OB.surface
            stepPage
                .id(flow.step)
                .transition(pageTransition)
        }
        .frame(width: Self.size.width, height: Self.size.height)
        .environment(\.appLanguage, state.resolvedLanguage)
        .environment(\.locale, Locale(identifier: state.resolvedLanguage.localeIdentifier ?? "en"))
        .ignoresSafeArea()
        .onAppear {
            perms.poll()
            mic.refresh()
            apps = SettingsView.appChoices(state.privateApp)
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
            if !isStatic { remember(flow.step) }
        }
        .onDisappear {
            perms.stopPolling()
            guideTask?.cancel()
            state.testVoice?.stop()
        }
        .onChange(of: flow.step) { _, step in if !isStatic { remember(step) } }
        // Back from System Settings: pick up a switch turned on there.
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            mic.refresh()
            perms.refresh()
        }
    }

    /// A first run resumes here after a relaunch (Run onboarding again starts over).
    func remember(_ step: OnboardingStep) {
        if !state.onboarded { state.onboardingResumeStep = step.key }
    }

    var pageTransition: AnyTransition {
        reduceMotion ? .opacity
            : .asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity),
                          removal: .move(edge: .leading).combined(with: .opacity))
    }

    var pageAnimation: Animation {
        reduceMotion ? .easeOut(duration: 0.15) : .spring(response: 0.5, dampingFraction: 0.88)
    }

    // MARK: - Moves

    func move(_ change: (inout OnboardingFlow) -> Bool) {
        var f = flow
        guard change(&f) else { return }
        if f.finished { complete(); return }
        withAnimation(pageAnimation) { flow = f }
    }

    func primary() {
        if flow.step == .share { state.acceptDisclosure() }
        move { $0.next(facts) }
    }

    func complete() {
        guideTask?.cancel()
        state.testVoice?.stop()
        state.onboarded = true
        state.onboardingResumeStep = nil
        finish()
    }

    var primaryTitle: String {
        switch flow.step {
        case .share: return L10n.t("disclosure.i_understand")
        case .practice: return L10n.t("common.done")
        default: return L10n.t("common.continue")
        }
    }

    var primaryEnabled: Bool {
        switch flow.step {
        case .share: return !(state.captureMode == .app && state.sharedApp == nil)
        case .practice: return flow.canFinish(facts)
        default: return true
        }
    }

    var primaryHint: String {
        switch flow.step {
        case .share: return L10n.t("onboarding.hint.share")
        case .practice: return L10n.t("onboarding.hint.practice")
        case .permissions: return L10n.t("onboarding.hint.permissions")
        default:
            var f = flow
            return f.next(facts) ? L10n.f("onboarding.hint.next_named", f.step.name) : L10n.t("onboarding.hint.next")
        }
    }

    // MARK: - Layout

    /// The sky band with art; the agent and voice pages carry the most and have none.
    var heroHeight: CGFloat {
        switch flow.step {
        case .agent, .voice: return 0
        case .share: return 160
        case .permissions: return 132
        case .practice: return Self.practiceHeight
        }
    }

    var stepPage: some View {
        VStack(spacing: 0) {
            topBar.padding(.horizontal, 28).padding(.top, 22).padding(.bottom, 12)
            if heroHeight > 0 {
                hero.frame(height: heroHeight).frame(maxWidth: .infinity).clipped().accessibilityHidden(true)
            }
            scrolling {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    stepBody.padding(.top, 14)
                }
                .padding(.horizontal, 40)
                .padding(.top, 14)
                .padding(.bottom, 12)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Rectangle().fill(OB.line).frame(height: 1).accessibilityHidden(true)
            footer.padding(.horizontal, 40).padding(.vertical, 14)
        }
    }

    /// A ScrollView in the app (large text never clips); plain in the PNG
    /// renderer, which cannot draw AppKit-backed views.
    @ViewBuilder func scrolling<C: View>(@ViewBuilder _ content: () -> C) -> some View {
        if isStatic {
            content().frame(minHeight: 0, maxHeight: .infinity, alignment: .top).clipped()
        } else {
            ScrollView { content() }.frame(maxHeight: .infinity)
        }
    }

    /// "Freefall" and the three steps, as pills. The step in progress is
    /// filled; finished ones carry a check (never colour alone).
    var topBar: some View {
        HStack(spacing: 12) {
            Text("Freefall").font(.system(.title3, weight: .bold)).foregroundStyle(OB.ink)
                .accessibilityHidden(true)
            Spacer()
            HStack(spacing: 2) {
                ForEach(OnboardingTab.allCases, id: \.self) { tab in tabPill(tab) }
            }
            .padding(3)
            .background(Capsule().fill(OB.card))
            .overlay(Capsule().stroke(OB.line, lineWidth: 1))
            .accessibilityElement(children: .ignore)
            .obLabel(progressLabel)
        }
    }

    func tabPill(_ tab: OnboardingTab) -> some View {
        let current = flow.step.tab == tab
        let done = flow.step.tab.map { tab.rawValue < $0.rawValue } ?? true
        return HStack(spacing: 5) {
            if done && !current {
                Image(systemName: "checkmark").font(.system(size: 10, weight: .bold))
            } else {
                Text("\(tab.number)").font(.system(.callout, weight: .bold)).monospacedDigit()
            }
            Text(tab.name).font(.system(.callout, weight: current ? .semibold : .medium))
        }
        .foregroundStyle(current ? OB.actionText : OB.ink2)
        .padding(.horizontal, 12).frame(minHeight: 28)
        .background(Capsule().fill(current ? OB.action : Color.clear))
    }

    var progressLabel: String {
        guard let tab = flow.step.tab else { return L10n.t("onboarding.progress.practice") }
        return L10n.f("onboarding.progress.step", tab.number, OnboardingFlow.tabCount, tab.name)
            + (flow.step == .share ? L10n.t("onboarding.progress.share_suffix") : "")
    }

    var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(copy.title)
                .font(.system(size: titleSize, weight: .bold)).tracking(-0.5)
                .foregroundStyle(OB.ink)
                .fixedSize(horizontal: false, vertical: true)
                .obLabel(copy.title)
                .accessibilityAddTraits(.isHeader)
            Text(copy.subtitle)
                .font(.system(size: subtitleSize))
                .foregroundStyle(OB.ink2)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    var footer: some View {
        HStack(spacing: 14) {
            if flow.canGoBack {
                Button { move { $0.back() } } label: {
                    Label(L10n.t("common.back"), systemImage: "chevron.left").labelStyle(.titleAndIcon)
                }
                .buttonStyle(OBTextButton())
                .keyboardShortcut(.cancelAction)
                .obControl(L10n.t("common.back"), hint: L10n.t("onboarding.hint.back"))
            }
            Spacer()
            if let note = footerNote {
                Text(note).font(.system(.callout, weight: .medium)).foregroundStyle(OB.ink2)
            }
            if flow.canSkip {
                Button(L10n.t("common.skip")) { move { $0.skip(facts) } }
                    .buttonStyle(OBTextButton())
                    .obControl(L10n.t("common.skip"), hint: skipHint)
            }
            Button(primaryTitle) { primary() }
                .buttonStyle(OBPrimaryButton())
                .keyboardShortcut(.defaultAction)
                .disabled(!primaryEnabled)
                .obControl(primaryTitle, hint: L10n.f("onboarding.hint.return_suffix", primaryHint))
        }
    }

    var skipHint: String {
        if let target = flow.skipTarget(facts) { return L10n.f("onboarding.hint.skip_target", target.name) }
        return L10n.t("onboarding.hint.skip_finish")
    }

    var footerNote: String? {
        switch flow.step {
        case .permissions: return L10n.f("onboarding.footer.permissions_count", grantedCount)
        case .practice where !flow.canFinish(facts): return L10n.t("onboarding.footer.agree_first")
        default: return nil
        }
    }

    // MARK: - Copy

    struct Copy { let title, subtitle: String }

    var copy: Copy {
        switch flow.step {
        case .agent: return Copy(title: L10n.t("onboarding.copy.agent.title"), subtitle: L10n.t("onboarding.copy.agent.subtitle"))
        case .share: return Copy(title: L10n.t("onboarding.copy.share.title"), subtitle: L10n.t("onboarding.copy.share.subtitle"))
        case .permissions:
            return grantedCount == 3
                ? Copy(title: L10n.t("onboarding.copy.permissions_done.title"), subtitle: L10n.t("onboarding.copy.permissions_done.subtitle"))
                : Copy(title: L10n.t("onboarding.copy.permissions.title"), subtitle: L10n.t("onboarding.copy.permissions.subtitle"))
        case .voice: return Copy(title: L10n.t("onboarding.copy.voice.title"), subtitle: L10n.t("onboarding.copy.voice.subtitle"))
        case .practice: return Copy(title: L10n.t("onboarding.copy.practice.title"), subtitle: L10n.t("onboarding.copy.practice.subtitle"))
        }
    }

    @ViewBuilder var stepBody: some View {
        switch flow.step {
        case .agent: agentStep
        case .share: shareStep
        case .permissions: permissionsStep
        case .voice: voiceStep
        case .practice: practiceStep
        }
    }

    // MARK: - 1b. What is sent

    @ViewBuilder var shareStep: some View {
        VStack(alignment: .leading, spacing: 14) {
            // The disclosure itself, word for word (Disclosure.firstRun).
            Text(state.disclosureText)
                .font(.system(.title3, weight: .medium)).foregroundStyle(OB.ink)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
                .obLabel(state.disclosureText)
                .padding(16)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 14).fill(OB.card))
                .overlay(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2).fill(OB.action).frame(width: 4).padding(.vertical, 14)
                        .accessibilityHidden(true)
                }
            Text(Disclosure.onDeviceSpeech)
                .font(.callout).foregroundStyle(OB.ink2)
                .fixedSize(horizontal: false, vertical: true)
            if let new = state.disclosureNewLine {
                Label(new, systemImage: "exclamationmark.circle.fill")
                    .font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
            }
            HStack(spacing: 12) {
                Text(L10n.t("settings.privacy.share")).font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink2)
                OBSegments(label: L10n.t("settings.privacy.share"),
                           options: [(CaptureMode.screen, L10n.t("settings.privacy.whole_screen")),
                                     (CaptureMode.app, L10n.t("settings.privacy.private_one_app"))],
                           selection: $state.captureMode)
            }
            if state.captureMode == .app {
                privateAppRow
                Text(L10n.f("common.sentence", state.sendingText)).font(.callout).foregroundStyle(OB.ink2)
            } else {
                Text(L10n.f("onboarding.share.private_hint_suffix", Disclosure.privateModeHint))
                    .font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    var privateAppRow: some View {
        HStack(spacing: 10) {
            Text(L10n.t("settings.privacy.app_to_share")).font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink2)
            Group {
                if isStatic {
                    OBFieldLook(text: state.privateApp.isEmpty ? L10n.t("settings.privacy.pick_app") : state.privateApp,
                                placeholder: state.privateApp.isEmpty,
                                menu: true).frame(width: 220)
                } else {
                    Picker(L10n.t("settings.privacy.app_to_share"), selection: $state.privateApp) {
                        Text(L10n.t("settings.privacy.pick_app")).tag("")
                        ForEach(apps, id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden().frame(width: 220)
                }
            }
            .obControl(L10n.t("disclosure.app_to_share_a11y"), hint: L10n.t("onboarding.share.private_app_hint"))
        }
    }

    // MARK: - 2. Permissions

    var axGranted: Bool { previewGrants?[0] ?? perms.accessibility }
    var screenGranted: Bool { previewGrants?[1] ?? perms.screen }
    var micGranted: Bool { previewGrants?[2] ?? (mic.status == .authorized) }
    var grants: [Bool] { [axGranted, screenGranted, micGranted] }
    var grantedCount: Int { grants.filter { $0 }.count }

    struct PermissionInfo {
        let icon, name, why, pane: String
    }

    static var permissionInfo: [PermissionInfo] {
        [
            PermissionInfo(icon: "hand.tap.fill", name: ControlPermission.name(),
                           why: L10n.t("onboarding.perm.ax.why"), pane: "Privacy_Accessibility"),
            PermissionInfo(icon: "rectangle.dashed.badge.record", name: L10n.t("settings.privacy.screen_recording"),
                           why: L10n.t("onboarding.perm.screen.why"), pane: "Privacy_ScreenCapture"),
            PermissionInfo(icon: "mic.fill", name: L10n.t("settings.privacy.microphone"),
                           why: L10n.t("onboarding.perm.mic.why"), pane: "Privacy_Microphone"),
        ]
    }

    @ViewBuilder var permissionsStep: some View {
        let focus = PermissionFocus.rows(grants)
        let info = Self.permissionInfo
        VStack(spacing: 10) {
            ForEach(0..<3, id: \.self) { i in
                if focus[i] == .done {
                    permissionDone(info[i])
                } else {
                    permissionRow(i, info[i], current: focus[i] == .current)
                }
            }
        }
        if grantedCount < 3 {
            Text(L10n.t("onboarding.perm.later_note"))
                .font(.callout).foregroundStyle(OB.ink2).padding(.top, 12).fixedSize(horizontal: false, vertical: true)
        }
    }

    /// An allowed permission, folded to one line.
    func permissionDone(_ p: PermissionInfo) -> some View {
        HStack(spacing: 12) {
            Image(systemName: p.icon).font(.system(size: 14, weight: .semibold)).foregroundStyle(OB.ink2)
                .frame(width: 28).accessibilityHidden(true)
            Text(p.name).font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
            Spacer()
            OBStatusTag(on: true, onText: L10n.t("common.allowed"))
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .background(RoundedRectangle(cornerRadius: 12).fill(OB.card))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(OB.ok, lineWidth: 1.5))
        .accessibilityElement(children: .ignore)
        .obLabel(L10n.f("onboarding.perm.done_a11y", p.name))
    }

    func permissionRow(_ i: Int, _ p: PermissionInfo, current: Bool) -> some View {
        let isMic = i == 2
        let isAllow = isMic && mic.status == .notDetermined
        let button = isAllow ? L10n.t("common.allow") : L10n.t("common.open_settings")
        return HStack(spacing: 14) {
            Image(systemName: p.icon).font(.system(size: 17, weight: .semibold)).foregroundStyle(OB.ink)
                .frame(width: 40, height: 40)
                .background(RoundedRectangle(cornerRadius: 10).fill(OB.surface))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(p.name).font(.system(.title3, weight: .semibold)).foregroundStyle(OB.ink)
                Text(p.why).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                if isMic, let note = micNote { Text(note).font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink) }
                if i == 0, let note = ControlPermission.note() {
                    Text(note).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 8)
            OBStatusTag(on: false, onText: L10n.t("common.allowed"), offText: current ? L10n.t("common.next") : L10n.t("common.not_yet"))
                .accessibilityElement(children: .ignore)
                .obLabel(L10n.f("onboarding.perm.not_yet_a11y", p.name))
            Button(button) {
                if isMic {
                    Task { await mic.resolve { PermissionsModel.open(p.pane) } }
                } else {
                    PermissionsModel.open(p.pane)
                }
            }
            .buttonStyle(current ? AnyButtonStyle(OBPrimaryButton()) : AnyButtonStyle(OBSecondaryButton()))
            .disabled(isMic && mic.requesting)
            .obControl(isAllow ? L10n.f("onboarding.perm.allow_a11y", p.name) : L10n.f("onboarding.perm.open_a11y", p.name),
                       hint: isAllow ? L10n.t("onboarding.perm.allow_hint") : L10n.f("onboarding.perm.open_hint", p.name))
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 14).fill(current ? OB.cardOn : OB.card))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(current ? OB.action : OB.line, lineWidth: current ? 2 : 1))
    }

    var micNote: String? {
        switch mic.status {
        case .denied: return L10n.t("onboarding.perm.mic_denied")
        case .restricted: return L10n.t("onboarding.perm.mic_restricted")
        default: return nil
        }
    }

    // MARK: - Practice (optional)

    @ViewBuilder var practiceStep: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Button { runGuide() } label: {
                    Label(guide == .idle ? L10n.t("onboarding.practice.show_me") : L10n.t("onboarding.practice.run_again"),
                          systemImage: "play.fill").labelStyle(.titleAndIcon)
                }
                .buttonStyle(OBSecondaryButton())
                .disabled(guide.running)
                .obControl(guide == .idle ? L10n.t("onboarding.practice.show_me") : L10n.t("onboarding.practice.run_again"),
                           hint: L10n.t("onboarding.practice.show_hint"))
                Text(guide.caption).font(.system(.body, weight: .medium)).foregroundStyle(OB.ink2)
                    .obLabel(L10n.f("onboarding.practice.caption_a11y", guide.caption))
            }
            HStack(spacing: 10) {
                Button(hasKey ? L10n.t("onboarding.practice.try_dry_run")
                              : L10n.f("onboarding.practice.try_instant", AppState.instantDemoText)) {
                    hasKey ? state.runDemo() : state.runInstantDemo()
                }
                .buttonStyle(OBTextButton(accent: true))
                .disabled(!flow.maySend(facts) || state.demo == .running)
                .obControl(hasKey ? L10n.t("onboarding.practice.try_dry_run_a11y")
                                  : L10n.f("onboarding.practice.try_instant_a11y", AppState.instantDemoText),
                           hint: L10n.t("onboarding.practice.try_hint"))
                if let line = demoLine { Text(line).font(.callout).foregroundStyle(OB.ink2).lineLimit(2) }
            }
            HStack(spacing: 12) {
                Text(L10n.t("onboarding.practice.mode")).font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink2)
                OBSegments(label: L10n.t("onboarding.practice.mode"),
                           options: [(InputMode.background, L10n.t("onboarding.practice.mode_bg")),
                                     (.guide, L10n.t("onboarding.practice.mode_guide"))],
                           selection: $state.mode)
            }
            VStack(alignment: .leading, spacing: 6) {
                safetyRow(lead: HStack(spacing: 4) { OBKeycap(text: "esc", small: true); OBKeycap(text: "esc", small: true) },
                          text: L10n.t("onboarding.practice.esc_stop"),
                          spoken: L10n.t("onboarding.practice.esc_stop_spoken"))
                safetyRow(lead: Image(systemName: "hand.raised.fill").font(.system(size: 16, weight: .semibold)).foregroundStyle(OB.ink),
                          text: state.confirmRisky
                            ? L10n.t("onboarding.practice.asks_on")
                            : L10n.t("onboarding.practice.asks_off"))
            }
            VStack(spacing: 10) {
                OBSwitch(title: L10n.t("settings.startup.open_at_login"), detail: launchNote,
                         isOn: Binding(get: { launchAtLogin }, set: { on in
                             state.loginItem.set(on)
                             launchAtLogin = state.loginItem.isOn
                             launchNote = state.loginItem.note
                         }), hint: L10n.t("onboarding.practice.login_hint"))
                OBSwitch(title: L10n.t("onboarding.practice.remember_title"), detail: L10n.t("onboarding.practice.remember_detail"),
                         isOn: $state.companion.memoryEnabled, hint: L10n.t("onboarding.practice.remember_hint"))
            }
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 14).fill(OB.card))
            openLine
        }
    }

    func safetyRow<Lead: View>(lead: Lead, text: String, spoken: String? = nil) -> some View {
        HStack(spacing: 12) {
            lead.frame(width: 78, alignment: .leading).accessibilityHidden(true)
            Text(text).font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .ignore)
        .obLabel(spoken ?? text)
    }

    /// How to open the command box later, also when the menu-bar icon hides behind the notch.
    /// Only a shortcut that works on this Mac is offered; a clash is said plainly.
    var openLine: some View {
        let open = state.workingOpenShortcut
        let fallback = L10n.t("onboarding.practice.open_fallback")
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                if let open { OBKeycap(text: open.display) }
                Text(open == nil ? fallback : L10n.t("onboarding.practice.open_suffix"))
                    .font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let note = state.openShortcutNote {
                Label(note, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(OB.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .ignore)
        .obLabel((open.map { L10n.f("onboarding.practice.open_spoken", $0.words) }
                  ?? fallback) + (state.openShortcutNote.map { " " + $0 } ?? ""))
    }

    var demoLine: String? {
        switch state.demo {
        case .idle: return nil
        case .running: return state.brainNote ?? L10n.t("onboarding.practice.planning")
        case .done(let n, _):
            if state.demoInstant { return L10n.t("onboarding.practice.ran_instantly") }
            return n == 1 ? L10n.t("onboarding.practice.planned_one") : L10n.f("onboarding.practice.planned_many", n)
        case .failed(let why): return why
        }
    }

    func runGuide() {
        guideTask?.cancel()
        guideTask = Task { @MainActor in
            for phase in GuidePhase.script {
                withAnimation(reduceMotion ? nil : .spring(response: 0.6, dampingFraction: 0.8)) { guide = phase }
                AccessibilityNotification.Announcement(phase.caption).post()
                do { try await Task.sleep(for: .milliseconds(reduceMotion ? 700 : 1100)) } catch { return }
            }
            if state.voiceOn { state.playTestReply("Found one result: Jev Lindqvist.") }
        }
    }

    // MARK: - Hero art

    @ViewBuilder var hero: some View {
        ZStack {
            OB.sky(scheme)
            switch flow.step {
            case .agent, .voice: EmptyView()
            case .share: ShareArt(recipients: state.shownRecipients,
                                  privateApp: state.captureMode == .app ? (state.sharedApp ?? L10n.t("onboarding.practice.one_app")) : nil)
            case .permissions: PermissionsArt(granted: grants)
            case .practice: PracticeStage(phase: guide)
            }
        }
    }
}

/// A button style chosen at run time (the current permission is the primary one).
struct AnyButtonStyle: ButtonStyle {
    private let make: (Configuration) -> AnyView
    init<S: ButtonStyle>(_ style: S) { make = { AnyView(style.makeBody(configuration: $0)) } }
    func makeBody(configuration: Configuration) -> some View { make(configuration) }
}

// MARK: - The practice run

/// The scripted first try: Background mode on a practice directory drawn in
/// the window. No model, no capture, no event is posted.
enum GuidePhase: Int, CaseIterable {
    case idle, asked, clickField, typing, pressSearch, done

    static let script: [GuidePhase] = [.asked, .clickField, .typing, .pressSearch, .done]

    var running: Bool { self != .idle && self != .done }

    var caption: String {
        switch self {
        case .idle: return L10n.t("onboarding.guide.idle")
        case .asked: return L10n.t("onboarding.guide.asked")
        case .clickField: return L10n.t("onboarding.guide.click_field")
        case .typing: return L10n.t("onboarding.guide.typing")
        case .pressSearch: return L10n.t("onboarding.guide.press_search")
        case .done: return L10n.t("onboarding.guide.done")
        }
    }
}

// MARK: - Environment

private struct OnboardingStaticKey: EnvironmentKey { static let defaultValue = false }

extension EnvironmentValues {
    /// True while rendering onboarding to PNG: AppKit-backed controls are
    /// drawn as lookalikes, which ImageRenderer can draw.
    var onboardingStatic: Bool {
        get { self[OnboardingStaticKey.self] }
        set { self[OnboardingStaticKey.self] = newValue }
    }
}

/// A text field or menu drawn in SwiftUI (PNG renderer only).
struct OBFieldLook: View {
    let text: String
    var placeholder = false
    var mono = false
    var menu = false
    var body: some View {
        HStack {
            Text(text).font(mono ? .system(.body, design: .monospaced) : .body)
                .foregroundStyle(placeholder ? OB.ink2 : OB.ink).lineLimit(1)
            Spacer(minLength: 4)
            if menu { Image(systemName: "chevron.up.chevron.down").font(.system(size: 10, weight: .semibold)).foregroundStyle(OB.ink2) }
        }
        .padding(.horizontal, 8).frame(height: 26)
        .background(RoundedRectangle(cornerRadius: 6).fill(OB.surface))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(OB.line, lineWidth: 1))
    }
}
