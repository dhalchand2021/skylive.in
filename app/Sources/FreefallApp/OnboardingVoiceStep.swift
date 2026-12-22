import FreefallClient
import FreefallCore
import SwiftUI

/// Step 3, Voice: the talk shortcut, then speech to text. The on-device
/// models are the installer from Settings > Voice (`SpeechModels`): size,
/// installed state, the recommended default, download progress and Cancel.
/// Nothing downloads until the user picks a model, and nothing is bundled in
/// the DMG; every file is checked against its SHA-256 by the brain before it
/// counts. Continuing with no model is fine: speech then goes to the cloud,
/// or the user types instead.
extension OnboardingView {
    @ViewBuilder var voiceStep: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 10) {
                Text(L10n.t("onboarding.voice.hold")).font(.system(.title3, weight: .semibold)).foregroundStyle(OB.ink)
                if state.companion.talk == .defaultTalk {
                    OBKeycap(text: "⌃ control")
                    Text("+").font(.title3).foregroundStyle(OB.ink2)
                    OBKeycap(text: "space")
                } else {
                    OBKeycap(text: state.companion.talk.display)
                }
                Text(L10n.t("onboarding.voice.to_talk")).font(.system(.title3, weight: .semibold)).foregroundStyle(OB.ink)
            }
            .accessibilityElement(children: .ignore)
            .obLabel(L10n.f("onboarding.voice.talk_a11y", state.companion.talk.words))

            speechModelList

            OBSwitch(title: L10n.t("onboarding.voice.also_speak"), detail: L10n.t("settings.voice.speak_replies_note"),
                     isOn: $state.voiceOn, hint: L10n.t("onboarding.voice.also_speak_hint"))
            if state.voiceOn {
                HStack(spacing: 12) {
                    OBSegments(label: L10n.t("onboarding.voice.reply_voice"),
                               options: [(SpeechSettings.Engine.system, L10n.t("settings.voice.engine_mac")), (.openai, "OpenAI")],
                               selection: Binding(get: { state.voiceEngine }, set: { e in
                                   state.voiceEngine = e
                                   state.voiceName = ""
                               }))
                    Button { state.playTestReply() } label: {
                        Label(L10n.t("settings.voice.play_test"), systemImage: "speaker.wave.2.fill").labelStyle(.titleAndIcon)
                    }
                    .buttonStyle(OBSecondaryButton())
                    .obControl(L10n.t("settings.voice.play_test"), hint: L10n.t("settings.voice.play_test_hint"))
                }
                Text(voiceNote).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
            }
        }
        .onAppear { if !isStatic { speech.refresh() } }
    }

    var voiceNote: String {
        if state.voiceEngine == .system { return L10n.t("onboarding.voice.note_system") }
        return state.keyIsSaved("OPENAI_API_KEY")
            ? L10n.t("onboarding.voice.note_openai") : L10n.t("onboarding.voice.note_openai_missing")
    }

    // MARK: Speech to text

    @ViewBuilder var speechModelList: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(L10n.t("settings.voice.stt_header")).font(.system(.headline)).foregroundStyle(OB.ink)
                .obLabel(L10n.t("settings.voice.stt_header")).accessibilityAddTraits(.isHeader)
            if !speech.available {
                Text(L10n.t("onboarding.voice.unavailable"))
                    .font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
            } else if speech.needsRuntime {
                Text(L10n.t("onboarding.voice.needs_runtime"))
                    .font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
            }
            VStack(spacing: 0) {
                ForEach(Array(LocalSpeechModel.all.enumerated()), id: \.element.id) { i, m in
                    if i > 0 { Rectangle().fill(OB.line).frame(height: 1).padding(.leading, 14) }
                    speechRow(m)
                }
                Rectangle().fill(OB.line).frame(height: 1).padding(.leading, 14)
                cloudRow
            }
            .background(RoundedRectangle(cornerRadius: 14).fill(OB.card))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(OB.line, lineWidth: 1))
            Text(speechNote).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
        }
    }

    var speechNote: String {
        state.speechModel.isEmpty
            ? L10n.t("onboarding.voice.note_cloud")
            : L10n.t("onboarding.voice.note_local")
    }

    func speechRow(_ m: LocalSpeechModel) -> some View {
        let s = speech.state(m.id)
        let inUse = state.speechModel == m.id && s == .ready
        return HStack(spacing: 12) {
            Image(systemName: inUse ? "checkmark.circle.fill" : "waveform")
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(inUse ? OB.accentText : OB.ink2)
                .frame(width: 22).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(m.name).font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
                    Text(m.isDefault ? L10n.f("onboarding.voice.recommended_size", m.size) : m.size).font(.callout).foregroundStyle(OB.ink2)
                }
                if case .downloading(let p) = s {
                    HStack(spacing: 8) {
                        OBProgressBar(value: p).frame(width: 180)
                        Text(L10n.f("onboarding.voice.downloading", Int(p * 100))).font(.callout.monospacedDigit()).foregroundStyle(OB.ink2)
                    }
                } else if case .failed(let why) = s {
                    Text(why).font(.callout).foregroundStyle(OB.ink).fixedSize(horizontal: false, vertical: true)
                } else {
                    Text(m.note).font(.callout).foregroundStyle(OB.ink2).lineLimit(1)
                }
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 8)
            speechAction(m, s, inUse: inUse)
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder func speechAction(_ m: LocalSpeechModel, _ s: SpeechModelState, inUse: Bool) -> some View {
        switch s {
        case .checking, .unavailable:
            if speech.available && !speech.needsRuntime && !isStatic { ProgressView().controlSize(.small) }
        case .missing, .failed:
            Button(s == .missing ? L10n.t("common.download") : L10n.t("common.try_again")) { download(m) }
                .buttonStyle(OBSecondaryButton())
                .disabled(speech.working != nil || speech.needsRuntime || !speech.available)
                .obControl(L10n.f("onboarding.voice.download_a11y", m.name), hint: L10n.f("onboarding.voice.download_hint", m.size))
        case .downloading:
            Button(L10n.t("common.cancel")) { speech.cancel() }
                .buttonStyle(OBSecondaryButton())
                .obControl(L10n.t("onboarding.voice.cancel_download_a11y"), hint: L10n.f("onboarding.voice.cancel_download_hint", m.name))
        case .ready:
            if inUse {
                OBStatusTag(on: true, onText: L10n.t("common.in_use")).obLabel(L10n.f("onboarding.voice.in_use_a11y", m.name))
            } else {
                Button(L10n.t("common.use")) { state.speechModel = m.id }
                    .buttonStyle(OBSecondaryButton())
                    .obControl(L10n.f("onboarding.voice.use_a11y", m.name), hint: L10n.t("onboarding.voice.use_hint"))
            }
        }
    }

    func download(_ m: LocalSpeechModel) {
        speech.install(m.id) { [state] in state.speechModel = m.id }
    }

    var cloudRow: some View {
        let on = state.speechModel.isEmpty
        return HStack(spacing: 12) {
            Image(systemName: on ? "checkmark.circle.fill" : "cloud")
                .font(.system(size: 15, weight: .semibold)).foregroundStyle(on ? OB.accentText : OB.ink2)
                .frame(width: 22).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(L10n.t("speech.cloud")).font(.system(.body, weight: .semibold)).foregroundStyle(OB.ink)
                Text(L10n.t("onboarding.voice.cloud_desc"))
                    .font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 8)
            if on {
                OBStatusTag(on: true, onText: L10n.t("common.in_use")).obLabel(L10n.t("onboarding.voice.cloud_in_use_a11y"))
            } else {
                Button(L10n.t("common.use")) { state.speechModel = "" }
                    .buttonStyle(OBSecondaryButton())
                    .obControl(L10n.t("onboarding.voice.use_cloud_a11y"), hint: L10n.t("onboarding.voice.use_cloud_hint"))
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
    }
}

/// A thin progress bar drawn in SwiftUI (so it also renders to PNG).
struct OBProgressBar: View {
    let value: Double
    var body: some View {
        GeometryReader { g in
            ZStack(alignment: .leading) {
                Capsule().fill(OB.line)
                Capsule().fill(OB.action).frame(width: g.size.width * min(1, max(0, value)))
            }
        }
        .frame(height: 6)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(L10n.t("onboarding.voice.progress_a11y"))
        .accessibilityValue(L10n.f("onboarding.voice.progress_value", Int(value * 100)))
    }
}
