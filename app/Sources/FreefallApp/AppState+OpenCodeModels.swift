import Foundation
import FreefallClient
import FreefallCore

/// Scanning OpenCode's model list with the user's API key and selecting one.
/// The app only contacts the fixed opencode.ai model endpoints for the chosen
/// plan; the key is sent in the Authorization header and never stored with
/// the scanned list.
extension AppState {
    var isOpenCodeSelected: Bool {
        provider.caseInsensitiveCompare(OpenCode.providerName) == .orderedSame
    }

    /// Plan/connection/key identity of the current scan target. Changing any
    /// of these should rescan; the API key value itself is never stored here.
    var openCodeScanSignature: String {
        guard isOpenCodeSelected else { return "" }
        let base = openCodePlan == .provider ? (OpenCode.connectionBaseURL(openCodeProviderURL) ?? "invalid") : ""
        return "\(openCodePlan.vendor)|\(base)|\(keyIsSaved(OpenCode.keyAccount))"
    }

    /// Scan when OpenCode is selected and the target changed since the last scan.
    func autoScanOpenCodeModels() {
        guard isOpenCodeSelected else { return }
        if openCodeScanSignature != openCodeModelsSignature { scanOpenCodeModels() }
    }

    /// Fetch the model list for the current OpenCode plan and list it for the
    /// user to pick from. The plan/connection and key determine the endpoint.
    func scanOpenCodeModels() {
        guard isOpenCodeSelected else { return }
        let signature = openCodeScanSignature
        openCodeModelsSignature = signature
        openCodeScanGeneration += 1
        let generation = openCodeScanGeneration
        openCodeModels = []
        guard let key = openCodeKey(), !key.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            openCodeModelsState = .missingKey
            return
        }
        let base: String?
        if openCodePlan == .provider {
            guard let b = OpenCode.connectionBaseURL(openCodeProviderURL) else {
                openCodeModelsState = .failed("Enter a valid OpenCode connection URL first.")
                return
            }
            base = b
        } else {
            base = nil
        }
        guard let request = OpenCode.modelsRequest(plan: openCodePlan, connectionBaseURL: base, key: key) else {
            openCodeModelsState = .failed("Could not build the OpenCode model list request.")
            return
        }
        let plan = openCodePlan
        openCodeModelsState = .scanning
        openCodeSend(request) { [weak self] data, status in
            let finish = { [weak self] in
                guard let self, self.openCodeScanGeneration == generation else { return }
                self.finishOpenCodeScan(plan: plan, base: base, data: data, status: status)
            }
            if Thread.isMainThread { finish() } else { DispatchQueue.main.async(execute: finish) }
        }
    }

    private func finishOpenCodeScan(plan: OpenCodePlan, base: String?, data: Data?, status: Int?) {
        guard let status else {
            openCodeModelsState = .failed("Could not reach OpenCode. Check your connection and try again.")
            return
        }
        guard (200..<300).contains(status) else {
            switch status {
            case 401:
                openCodeModelsState = .failed("OpenCode refused this API key (HTTP 401). Check it in Settings > Models.")
            case 403:
                openCodeModelsState = .failed(
                    "OpenCode did not allow listing models for this key (HTTP 403). Check its Models permissions or your Go subscription.")
            case 402:
                openCodeModelsState = .failed("OpenCode reports no credit or active plan for this workspace (HTTP 402).")
            default:
                openCodeModelsState = .failed("OpenCode returned HTTP \(status) while listing models.")
            }
            return
        }
        guard let data else {
            openCodeModelsState = .failed("OpenCode returned an empty model list.")
            return
        }
        do {
            let models = try OpenCode.parseModels(plan: plan, data: data, connectionBaseURL: base)
            openCodeModels = models
            if models.isEmpty {
                openCodeModelsState = .failed(plan == .provider
                    ? "No models were found for this OpenCode connection."
                    : "No chat models are available for this key / plan.")
            } else {
                openCodeModelsState = .loaded
            }
        } catch {
            openCodeModelsState = .failed(error.localizedDescription)
        }
    }

    /// Pick a scanned model and restart the brain with it.
    func selectOpenCodeModel(_ id: String) {
        guard isOpenCodeSelected else { return }
        model = id
        applyBrainSettings()
    }

    /// A key was saved or replaced: the old list may not match it any more.
    func openCodeKeyChanged() {
        openCodeModels = []
        openCodeModelsSignature = ""
        if isOpenCodeSelected { scanOpenCodeModels() }
    }
}
