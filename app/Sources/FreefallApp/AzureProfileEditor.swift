import FreefallClient
import SwiftUI

/// Edit one configuration as a unit, keeping the secret out of the saved metadata.
struct AzureProfileEditor: View {
    @ObservedObject var state: AppState
    let profile: AzureProfile?
    @Environment(\.dismiss) private var dismiss
    @ViewState private var name: String
    @ViewState private var endpoint: String
    @ViewState private var deployment: String
    @ViewState private var transcription: String
    @ViewState private var key = ""
    @ViewState private var failed = false
    @ViewState private var saved: Bool?

    init(state: AppState, profile: AzureProfile?) {
        self.state = state
        self.profile = profile
        _name = ViewState(initialValue: profile?.name ?? "")
        _endpoint = ViewState(initialValue: profile == nil ? "" : state.brainBaseURL(vendor: "azure") ?? "")
        _deployment = ViewState(initialValue: profile?.deployment ?? "")
        _transcription = ViewState(initialValue: profile == nil ? "gpt-4o-mini-transcribe" : profile?.transcription ?? "")
    }

    private var trimmedName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var trimmedEndpoint: String { endpoint.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var duplicateName: Bool {
        state.azureProfiles.contains { $0.id != profile?.id && $0.name.caseInsensitiveCompare(trimmedName) == .orderedSame }
    }
    private var valid: Bool {
        !trimmedName.isEmpty && !duplicateName && !deployment.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && AzureProfile.validTranscription(transcription.trimmingCharacters(in: .whitespacesAndNewlines))
            && AppState.normalizedAzureEndpoint(trimmedEndpoint) != nil
    }

    private var changed: Bool {
        guard let profile else { return true }
        return name != profile.name || endpoint != (state.brainBaseURL(vendor: "azure") ?? "")
            || deployment != profile.deployment || transcription != (profile.transcription ?? "") || !key.isEmpty
    }

    var body: some View {
        if profile == nil {
            VStack(alignment: .leading, spacing: 12) {
                Text("Add Azure configuration").font(T.title)
                Form { fields }.formStyle(.grouped)
                actions
            }
            .padding(20).frame(width: 500, height: 440)
        } else {
            fields
            actions
        }
    }

    @ViewBuilder private var fields: some View {
        TextField("Name", text: $name, prompt: Text("Work or personal"))
        VStack(alignment: .leading, spacing: 4) {
            Text("Endpoint URL")
            TextField("Endpoint URL", text: $endpoint, prompt: Text("https://resource.openai.azure.com"))
                .labelsHidden().textFieldStyle(.roundedBorder).font(T.mono)
        }
        TextField("Model deployment", text: $deployment, prompt: Text("gpt-6-luna"))
        TextField("Transcription deployment", text: $transcription, prompt: Text("Optional"))
        let prompt = saved == true ? "Saved in Keychain · type to replace" : "Paste Azure API key"
        SecureField("API key", text: $key, prompt: Text(saved == nil && profile != nil ? "Checking Keychain…" : prompt))
            .task(id: profile?.keyAccount) {
                guard let account = profile?.keyAccount else { return }
                let present = await Task.detached { KeychainStore.has(account: account) }.value
                if !Task.isCancelled { saved = present }
            }
        if duplicateName { Text("Choose a different configuration name.").foregroundStyle(.red) }
        if !trimmedEndpoint.isEmpty && AppState.normalizedAzureEndpoint(trimmedEndpoint) == nil {
            Text("Enter a resource URL or /openai/v1 API base URL.").foregroundStyle(.red)
        }
        if !AzureProfile.validTranscription(transcription.trimmingCharacters(in: .whitespacesAndNewlines)) {
            Text("Enter the deployment name without a URL or spaces.").foregroundStyle(.red)
        }
        if failed { Text("Could not save the configuration. Check its fields and Keychain access.").foregroundStyle(.red) }
    }

    private var actions: some View {
        HStack {
            if let profile {
                Button("Revert") {
                    name = profile.name
                    endpoint = state.brainBaseURL(vendor: "azure") ?? ""
                    deployment = profile.deployment
                    transcription = profile.transcription ?? ""
                    key = ""
                    failed = false
                }.disabled(!changed)
            } else {
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
            }
            Spacer()
            Button(profile == nil ? "Save and use" : "Save changes") {
                if state.saveAzureProfile(id: profile?.id, name: name, endpoint: endpoint, deployment: deployment, key: key,
                                          transcription: transcription) {
                    if !key.isEmpty { saved = true }
                    key = ""
                    failed = false
                    if profile == nil { dismiss() }
                } else { failed = true }
            }
            .buttonStyle(.borderedProminent).disabled(!valid || !changed)
        }
    }
}
