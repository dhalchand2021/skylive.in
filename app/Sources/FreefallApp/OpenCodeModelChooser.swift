import FreefallClient
import FreefallCore
import SwiftUI

/// The OpenCode API key, right next to the plan and model scan, so the user
/// does not have to find OPENCODE_API_KEY in the generic API keys picker.
struct OpenCodeKeyField: View {
    @ObservedObject var state: AppState
    @ViewState private var draft = KeychainDraft()
    @Environment(\.onboardingStatic) private var isStatic

    var saved: Bool { state.keyIsSaved(OpenCode.keyAccount) }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                Text("OpenCode API key").font(.callout.weight(.semibold))
                if saved && !draft.replacing {
                    Label("Saved in Keychain", systemImage: "checkmark.circle.fill")
                        .font(.callout).foregroundStyle(P.landed)
                    Button("Replace") { draft.beginReplacement() }
                        .obControl("Replace OpenCode API key", hint: "Paste a new OpenCode API key")
                } else {
                    Group {
                        if isStatic {
                            OBFieldLook(text: "Paste your OpenCode API key", placeholder: true).frame(width: 240)
                        } else {
                            SecureField("Paste your OpenCode API key (oc_sk_...)", text: $draft.value)
                                .textFieldStyle(.roundedBorder).frame(width: 260)
                                .onSubmit(save)
                        }
                    }
                    .obControl("OpenCode API key",
                               hint: "Your OpenCode Console API key (oc_sk_...). Saved in the login Keychain, never to a file. Return saves it.")
                    Button("Save key", action: save)
                        .disabled(!draft.canSave)
                        .obControl("Save OpenCode API key",
                                   hint: "Saves the key to the login Keychain and scans the selected plan's models.")
                    if saved {
                        Button("Cancel") { draft = KeychainDraft() }
                            .obControl("Cancel replacing OpenCode key", hint: "Keeps the saved OpenCode key.")
                    }
                }
            }
            if draft.saveFailed {
                Text("Could not save to Keychain. Try again.").foregroundStyle(.red)
            }
            Text("From OpenCode Console > Account > Personal API keys (or a Service accounts key). Kept as OPENCODE_API_KEY in your login Keychain.")
                .font(.caption).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    func save() {
        guard draft.save(using: { KeychainStore.save($0, account: OpenCode.keyAccount) }) else { return }
        state.keySaved(account: OpenCode.keyAccount)
    }
}

/// The result of scanning OpenCode's model list with the user's API key: a
/// searchable list of every chat model the selected plan/key can use. Picking
/// a row sets the provider's model and restarts the brain.
struct OpenCodeModelChooser: View {
    @ObservedObject var state: AppState
    var onboarding = false
    @ViewState private var query = ""
    @Environment(\.onboardingStatic) private var isStatic

    var filtered: [OpenCodeModel] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return state.openCodeModels }
        return state.openCodeModels.filter { $0.name.lowercased().contains(q) || $0.id.lowercased().contains(q) }
    }

    var scanning: Bool { state.openCodeModelsState == .scanning }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Button(scanning ? "Scanning…" : (state.openCodeModels.isEmpty ? "Scan models" : "Rescan models")) {
                    state.scanOpenCodeModels()
                }
                .disabled(scanning || !state.keyIsSaved(OpenCode.keyAccount))
                .obControl("Scan OpenCode models",
                           hint: "Asks OpenCode for the models this API key and plan can use, then lists them to pick from.")
                statusLine
            }
            if !state.openCodeModels.isEmpty {
                Group {
                    if onboarding && isStatic {
                        OBFieldLook(text: query.isEmpty ? "Filter models" : query, placeholder: query.isEmpty, mono: true)
                    } else {
                        TextField("Filter models", text: $query)
                            .font(.system(.body, design: .monospaced))
                            .textFieldStyle(.roundedBorder)
                    }
                }
                .obControl("Filter OpenCode models", hint: "Type part of a model name or id to narrow the scanned list.")
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(filtered) { m in
                            modelRow(m)
                        }
                    }
                }
                .frame(maxHeight: 190)
                Text("Showing \(filtered.count) of \(state.openCodeModels.count) models. Free models only work inside OpenCode; paid and Go models work here.")
                    .font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .onAppear { state.autoScanOpenCodeModels() }
        .onChange(of: state.openCodeScanSignature) { _, _ in state.autoScanOpenCodeModels() }
    }

    @ViewBuilder var statusLine: some View {
        switch state.openCodeModelsState {
        case .idle:
            Text("Save your OpenCode API key, then scan to list models.")
                .font(.callout).foregroundStyle(.secondary)
                .obLabel("Save your OpenCode API key, then scan to list models.")
        case .missingKey:
            Text("Paste your OpenCode API key above, then scan to list models.")
                .font(.callout).foregroundStyle(.secondary)
                .obLabel("Paste your OpenCode API key above, then scan to list models.")
        case .scanning:
            HStack(spacing: 6) {
                if !isStatic { ProgressView().controlSize(.small) }
                Text("Scanning OpenCode models…").font(.callout).foregroundStyle(.secondary)
            }
            .obLabel("Scanning OpenCode models")
        case .loaded:
            Text("\(state.openCodeModels.count) models found. Pick one below.")
                .font(.callout).foregroundStyle(.secondary)
                .obLabel("\(state.openCodeModels.count) OpenCode models found")
        case .failed(let why):
            Text(why).font(.callout).foregroundStyle(.red)
                .fixedSize(horizontal: false, vertical: true)
                .obLabel(why)
        }
    }

    func modelRow(_ m: OpenCodeModel) -> some View {
        let selected = state.model == m.id
        return Button {
            state.selectOpenCodeModel(m.id)
        } label: {
            HStack(spacing: 8) {
                Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(selected ? P.canopy : P.ink3)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 1) {
                    Text(m.name).font(T.callout).foregroundStyle(P.ink)
                    Text(m.id).font(.system(.caption, design: .monospaced)).foregroundStyle(P.ink2)
                }
                Spacer(minLength: 6)
                if !m.tags.isEmpty {
                    Text(m.tags.joined(separator: " · "))
                        .font(.caption2).foregroundStyle(P.ink2)
                }
            }
            .padding(.vertical, 3).padding(.horizontal, 4)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .obControl("Use model \(m.id)",
                   hint: m.name + (m.tags.isEmpty ? "" : ", " + m.tags.joined(separator: ", ")),
                   value: selected ? "Selected" : "Not selected")
    }
}
