import AudioToolbox
import AVFoundation
import Testing
@testable import FreefallClient

/// Synthetic microphone data. No audio device, tap or permission prompt.
@Suite struct DiscreteMicrophoneTests {
    @Test(arguments: [3, 9])
    func discreteMicKeepsTheFirstInputChannel(_ channels: Int) throws {
        let tag = kAudioChannelLayoutTag_DiscreteInOrder | UInt32(channels)
        let layout = try #require(AVAudioChannelLayout(layoutTag: tag))
        try checkFirstInput(layout, rate: 48_000)
    }

    @Test(arguments: [false, true])
    func describedDiscreteMicKeepsTheFirstInputChannel(numbered: Bool) throws {
        let labels = (0..<3).map { numbered ? kAudioChannelLabel_Discrete_0 + UInt32($0) : kAudioChannelLabel_Discrete }
        try checkFirstInput(described(labels), rate: 96_000)
    }

    @Test(arguments: [kAudioChannelLabel_Center, kAudioChannelLabel_Unknown])
    func mixedChannelDescriptionsKeepTheSystemMapping(_ middle: AudioChannelLabel) throws {
        let layout = described([kAudioChannelLabel_Discrete_0, middle, kAudioChannelLabel_Discrete_2])
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: layout)
        let system = try #require(AVAudioConverter(from: format, to: PCMConverter.outputFormat))
        let converter = try #require(PCMConverter(from: format))
        #expect(converter.converter.channelMap == system.channelMap)
    }

    private func described(_ labels: [AudioChannelLabel]) -> AVAudioChannelLayout {
        let channels = labels.map { label in
            var channel = AudioChannelDescription()
            channel.mChannelLabel = label
            return channel
        }
        return ManagedAudioChannelLayout(channelDescriptions: channels).withUnsafePointer {
            AVAudioChannelLayout(layout: $0)
        }
    }

    private func checkFirstInput(_ layout: AVAudioChannelLayout, rate: Double) throws {
        let format = AVAudioFormat(standardFormatWithSampleRate: rate, channelLayout: layout)
        let channels = Int(format.channelCount)
        let input = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(rate / 10)))
        input.frameLength = input.frameCapacity
        let data = try #require(input.floatChannelData)
        for ch in 0..<channels {
            for i in 0..<Int(input.frameLength) {
                data[ch][i] = ch == 0 ? 0.25 * sin(2 * .pi * 440 * Float(i) / Float(rate)) : 0
            }
        }
        let converter = try #require(PCMConverter(from: format))
        let samples = converter.convert(input)
        #expect(samples.count >= 960)  // at least one 40 ms packet at 24 kHz
        #expect(AudioLevel.rms(samples) > 0.1)

        // The other channels do not contribute to a mono capture.
        for ch in 0..<channels {
            for i in 0..<Int(input.frameLength) { data[ch][i] = ch == 0 ? 0 : 0.25 }
        }
        let silent = try #require(PCMConverter(from: format)).convert(input)
        #expect(!silent.isEmpty && AudioLevel.rms(silent) < 0.001)
    }
}
