import FreefallClient
import SwiftUI

struct VoiceboxPicker: View {
    @ObservedObject var state: AppState
    @ViewState private var profiles: [VoiceboxAPI.Profile] = []
    @ViewState private var refresh = 0
    @ViewState private var status: String?

    static let note = "Reply text goes to Voicebox on this Mac. Keep Voicebox open. If it can’t speak, Freefall uses the Mac voice."

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Picker("Voicebox profile", selection: $state.voiceName) {
                    Text("Choose a profile").tag("")
                    if !state.voiceName.isEmpty && !profiles.contains(where: { $0.id == state.voiceName }) {
                        Text("Saved profile unavailable").tag(state.voiceName)
                    }
                    ForEach(profiles) { profile in
                        Text("\(profile.name) (\(profile.language))").tag(profile.id)
                    }
                }
                Button("Refresh") { refresh += 1 }
            }
            if let status { Text(status).font(.callout) }
            if let note = state.testVoiceNote { Text(note).font(.callout) }
        }
        .task(id: refresh) {
            status = "Looking for Voicebox profiles…"
            do {
                let list = try await VoiceboxAPI.profiles()
                guard !Task.isCancelled, state.voiceEngine == .voicebox else { return }
                profiles = list
                status = list.isEmpty ? "Create a voice profile in Voicebox, then refresh." : nil
                if state.voiceName.isEmpty && list.count == 1 { state.voiceName = list[0].id }
            } catch {
                guard !Task.isCancelled else { return }
                profiles = []
                status = "Can’t load profiles. Open Voicebox on this Mac, then refresh."
            }
        }
    }
}
