import Foundation
import FreefallCore

/// A saved Azure resource and deployment. The API key lives in the login Keychain.
struct AzureProfile: Codable, Hashable, Identifiable {
    static let legacyID = "default"
    static let keyEnvironment = "AZURE_OPENAI_API_KEY"
    var id: String
    var name: String
    var endpoint: String?
    var deployment: String
    var transcription: String?

    static func validTranscription(_ value: String) -> Bool {
        value.isEmpty || value.range(of: #"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"#, options: .regularExpression) != nil
    }

    var keyAccount: String {
        id == Self.legacyID ? Self.keyEnvironment : "FREEFALL_AZURE_\(id)_API_KEY"
    }

    static func load(from defaults: UserDefaults) -> (profiles: [AzureProfile], activeID: String) {
        if let data = defaults.data(forKey: "azureProfiles"),
           let profiles = try? JSONDecoder().decode([AzureProfile].self, from: data),
           let first = profiles.first {
            let id = defaults.string(forKey: "azureActiveProfile")
            return (profiles, profiles.first { $0.id == id }?.id ?? first.id)
        }
        // Preserve the original single configuration and its existing Keychain account.
        let deployment = defaults.string(forKey: "azureDeployment")
            ?? (defaults.string(forKey: "provider") == "Azure" ? defaults.string(forKey: "model") : nil)
            ?? BrainLaunch.provider(named: "Azure").defaultModel
        let profile = AzureProfile(id: legacyID, name: "Default", endpoint: defaults.string(forKey: "azureBaseURL"),
                                   deployment: deployment)
        return ([profile], legacyID)
    }

    static func save(_ profiles: [AzureProfile], activeID: String, to defaults: UserDefaults) {
        if let data = try? JSONEncoder().encode(profiles) { defaults.set(data, forKey: "azureProfiles") }
        defaults.set(activeID, forKey: "azureActiveProfile")
    }

    /// Fetch only the selected profile's physical Keychain account and expose it
    /// to the Python process under the standard Azure environment name.
    static func brainKeys(accounts: [String], keyAccount: String, read: ([String]) -> [String: String]) -> [String: String] {
        let physical = accounts.map { $0 == keyEnvironment ? keyAccount : $0 }
        var keys = read(physical)
        if keyAccount != keyEnvironment, let value = keys.removeValue(forKey: keyAccount) {
            keys[keyEnvironment] = value
        }
        return keys
    }
}
