import Foundation
import FreefallClient
import FreefallCore

/// Availability of every provider Settings > Models lists: checked when the
/// pane opens and after a key is saved, one free models-list request each.
extension AppState {
    /// The network for the availability checks; replaced in tests (no network).
    static func availabilityStatus(_ request: URLRequest) async -> Int? {
        let session = URLSession(configuration: .ephemeral)
        defer { session.finishTasksAndInvalidate() }
        guard let (_, response) = try? await session.data(for: request) else { return nil }
        return (response as? HTTPURLResponse)?.statusCode
    }

    /// Latest check per provider name. nil / missing = not checked yet.
    var providerAvailability: [String: ProviderAvailability.Status] { availability }

    /// Re-check every provider the Models pane lists. Runs off the main
    /// thread; results land on the main queue. A newer call supersedes an
    /// older one still in flight.
    func refreshProviderAvailability() {
        let rows = providerChoices
        let generation = availabilityGeneration + 1
        availabilityGeneration = generation
        var initial: [String: ProviderAvailability.Status] = [:]
        var pending: [(BrainLaunch.Provider, ProviderAvailability.Check)] = []
        let cleartext = ProcessInfo.processInfo.environment["FREEFALL_ALLOW_CLEARTEXT_BASE_URL"] == "1"
        for p in rows {
            if let s = ProviderAvailability.statusWithoutRequest(for: p, keySaved: p.keyAccount.map(keyIsSaved) ?? true,
                                                                  chatgpt: chatgptSignIn) {
                initial[p.name] = s
                continue
            }
            let account = p.keyAccount
            let key = account.flatMap { brainKeys([$0])[$0] }
            let base = p.vendor == "ollama" ? localBaseURL : (p.custom ? nil : brainBaseURL(vendor: p.vendor))
            if let c = ProviderAvailability.check(for: p, key: key, keySaved: account.map(keyIsSaved) ?? true,
                                                  baseURL: base, allowCleartext: cleartext) {
                initial[p.name] = .checking
                pending.append((p, c))
            } else {
                initial[p.name] = .off(p.keyAccount != nil && !(p.keyAccount.map(keyIsSaved) ?? false)
                                      ? "No \(p.keyAccount!) key saved"
                                      : "Its base URL cannot be called from this Mac")
            }
        }
        availability = initial
        guard !pending.isEmpty else { return }
        let send = availabilitySend
        Task.detached(priority: .utility) {
            let results = await withTaskGroup(of: (String, ProviderAvailability.Status).self) { group in
                for (p, c) in pending {
                    group.addTask {
                        (p.name, ProviderAvailability.status(http: await send(c.request), custom: c.custom))
                    }
                }
                var out: [String: ProviderAvailability.Status] = [:]
                for await (name, status) in group { out[name] = status }
                return out
            }
            await MainActor.run { [weak self] in
                guard let self, self.availabilityGeneration == generation else { return }
                var merged = self.availability
                for (name, status) in results { merged[name] = status }
                self.availability = merged
            }
        }
    }
}
