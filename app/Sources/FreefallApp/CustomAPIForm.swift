import FreefallClient
import FreefallCore
import SwiftUI

struct CustomAPIForm: View {
    @ObservedObject var state: AppState
    @ViewState private var base = ""
    @ViewState private var model = ""
    @ViewState private var key = ""
    @ViewState private var checking = false
    @ViewState private var message = ""
    private let account = "OPENAI_COMPATIBLE_API_KEY"

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("OpenAI-compatible Chat Completions • Choose a model that accepts images.")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            LabeledContent("Base URL") { TextField("https://api.example.com/v1", text: $base).labelsHidden() }
            if !base.isEmpty && KeyCheck.customEndpoint(base) == nil {
                Text("Use an HTTPS base URL without credentials, query, or /chat/completions. HTTP works on localhost.")
                    .font(.caption).foregroundStyle(.orange)
            }
            LabeledContent("Model ID") { TextField("Vision model name", text: $model).labelsHidden() }
            HStack {
                SecureField("Provider API key", text: $key)
                Button(checking ? "Checking…" : "Check and save") { check() }
                    .disabled(KeyCheck.customEndpoint(base) == nil || model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                              (cleanKey.isEmpty && !canReuse))
            }
            if canReuse { Text("Key saved in Keychain. Leave blank to reuse it.").font(.caption) }
            if let url = KeyCheck.customEndpoint(base) {
                Text("Checks GET \(url)/models. After saving, this server receives prompts and screenshots.")
                    .font(.caption).fixedSize(horizontal: false, vertical: true)
            }
            if !message.isEmpty { Text(message).font(.callout).fixedSize(horizontal: false, vertical: true) }
        }
        .textFieldStyle(.roundedBorder)
        .disabled(checking)
        .onAppear { base = state.customBase; model = state.customModel }
        .onChange(of: [base, model]) { message = "" }
    }

    private var cleanKey: String { key.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var canReuse: Bool {
        KeyCheck.customEndpoint(base) == state.customBase && state.keyIsSaved(account)
    }

    private func check() {
        guard let url = KeyCheck.customEndpoint(base) else { return }
        let token = cleanKey.isEmpty && canReuse ? KeychainStore.read(account: account) ?? "" : cleanKey
        guard !token.isEmpty else { message = "Enter your provider key."; return }
        checking = true
        message = ""
        Task {
            defer { checking = false }
            let verdict = await KeyCheck.check(provider: "Custom API", key: token, baseURL: url,
                                               send: OnboardingView.send)
            guard state.provider == "Custom API", KeyCheck.customEndpoint(base) == url else { return }
            guard verdict.saves else { message = verdict.message; return }
            guard KeychainStore.save(token, account: account) else { message = "Could not save to Keychain."; return }
            state.defaults.set(url, forKey: "customAPIBase")
            state.model = model.trimmingCharacters(in: .whitespacesAndNewlines)
            state.defaults.set(state.model, forKey: "customAPIModel")
            key = ""
            state.keySaved(account: account)
            message = verdict.message
        }
    }
}
