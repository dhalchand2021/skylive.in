import Testing
@testable import FreefallCore

/// Mutating calls, for #expect (which cannot call one on a value).
private func begin(_ s: inout SpeechInstall, _ id: String) -> Bool { s.begin(id) }
private func ended(_ s: inout SpeechInstall) -> String? { s.ended() }

/// The on-device speech installer's states, fed with the lines the brain's
/// `speech-model` command prints. No model, no download.
@Suite struct SpeechInstallTests {
    @Test func nothingDownloadsUntilPickedThenProgressThenReady() {
        var s = SpeechInstall()
        #expect(s.working == nil)
        for m in LocalSpeechModel.all { s.status(line: "\(m.id) missing") }
        #expect(s.installed.isEmpty)
        #expect(s.state("parakeet:v3") == .missing)

        #expect(begin(&s, "parakeet:v3"))
        #expect(s.progress("parakeet:v3") == 0)
        #expect(!begin(&s, "whisper:small"))  // one at a time
        s.install(line: "progress 0.25")
        s.install(line: "progress 0.68")
        s.install(line: "progress 0.5")  // never goes back
        #expect(s.progress("parakeet:v3") == 0.68)
        s.status(line: "parakeet:v3 missing")  // a status refresh does not reset a running download
        #expect(s.progress("parakeet:v3") == 0.68)
        s.install(line: "ready")
        #expect(ended(&s) == "parakeet:v3")
        #expect(s.working == nil)
        #expect(s.installed == ["parakeet:v3"])
        #expect(!begin(&s, "parakeet:v3"))  // already here: never downloaded again
    }

    @Test func aHashMismatchFailsAndCanBeRetried() {
        var s = SpeechInstall()
        #expect(begin(&s, "whisper:small"))
        s.install(line: "progress 0.4")
        s.install(line: "error The downloaded file encoder_model_quantized.onnx is not the expected one. Try again.")
        #expect(ended(&s) == nil)
        #expect(s.state("whisper:small") == .failed("The downloaded file encoder_model_quantized.onnx is not the expected one. Try again."))
        #expect(begin(&s, "whisper:small"))  // Try again
    }

    @Test func aDownloadThatStopsEarlyIsAFailure() {
        var s = SpeechInstall()
        #expect(begin(&s, "canary:180m-flash"))
        s.install(line: "progress 0.1")
        #expect(ended(&s) == nil)  // the tool exited without "ready"
        #expect(s.state("canary:180m-flash") == .failed("The download stopped. Try again."))
    }

    @Test func cancelLeavesTheModelMissing() {
        var s = SpeechInstall()
        #expect(begin(&s, "whisper:turbo"))
        s.install(line: "progress 0.3")
        s.cancel()
        #expect(s.working == nil)
        #expect(s.state("whisper:turbo") == .missing)
        #expect(ended(&s) == nil)  // a late end after cancel changes nothing
        #expect(s.state("whisper:turbo") == .missing)
        s.install(line: "ready")  // nor a late line
        #expect(s.state("whisper:turbo") == .missing)
    }

    @Test func unknownModelsAndLinesAreIgnored() {
        var s = SpeechInstall()
        #expect(!begin(&s, "whisper:huge"))
        s.status(line: "whisper:huge ready")
        s.status(line: "garbage")
        #expect(s.states.isEmpty)
    }

    @Test func coreMLIsAnOptionalChoiceOutsideTheDownloadList() {
        var s = SpeechInstall()
        let id = "parakeet:coreml"
        #expect(LocalSpeechModel.defaultID == "parakeet:v3")
        #expect(LocalSpeechModel.named(id) == .coreML)
        #expect(!LocalSpeechModel.all.contains(.coreML))
        #expect(!begin(&s, id))
        #expect(s.choices(selected: "").isEmpty)
        s.status(line: "parakeet:v3 ready")
        s.status(line: "parakeet:coreml ready")
        #expect(s.choices(selected: "").map(\.id) == ["parakeet:v3", id])
        #expect(s.installed == ["parakeet:v3"])
        s.removed(id)
        #expect(s.state(id) == .ready)

        // A later status check omitted Core ML. Keep a saved choice local.
        s.beginStatus()
        #expect(s.choices(selected: "").map(\.id) == ["parakeet:v3"])
        #expect(s.choices(selected: id).contains(.coreML))
        #expect(BrainLaunch.Voice(local: true, model: id).serveArguments == ["--stt", id])
        #expect(BrainLaunch.Voice(model: "parakeet:other").serveArguments.isEmpty)
    }

    @Test func theDefaultIsTheBrainsDefault() {
        #expect(LocalSpeechModel.named(LocalSpeechModel.defaultID)?.isDefault == true)
        #expect(LocalSpeechModel.all.filter(\.isDefault).count == 1)
    }
}
