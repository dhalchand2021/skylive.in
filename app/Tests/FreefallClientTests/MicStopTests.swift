import AVFoundation
import Foundation
import Testing
@testable import FreefallClient

@Suite struct MicStopTests {
    // Manual rendering keeps start/stop off the hardware. Feed complete tap
    // buffers to handle directly so the test never waits on a callback.
    private func microphone(_ format: AVAudioFormat) throws -> MicStreamer {
        let mic = MicStreamer()
        let engine = mic.engine
        try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: 4096)
        let input = engine.inputNode
        let configured = input.setManualRenderingInputPCMFormat(format) { _ in nil }
        try #require(configured)
        engine.connect(input, to: engine.mainMixerNode, format: format)
        return mic
    }

    @Test(arguments: [16_000.0, 24_000.0, 44_100.0, 48_000.0])
    func stopKeepsTheLastTenMilliseconds(_ rate: Double) throws {
        let format = try #require(AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1))
        let mic = try microphone(format)
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }

        // A partial final packet, then an exact packet boundary on the next press.
        for (blocks, signal) in [(1, Float(0.5)), (2, Float(-0.5))] {
            chunks.removeAll()
            try mic.start()
            for block in 1...blocks {
                let frames = Int(rate / 10)  // 100 ms
                let buf = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frames)))
                buf.frameLength = buf.frameCapacity
                let data = try #require(buf.floatChannelData)
                for i in 0..<frames {
                    data[0][i] = block == blocks && i >= frames - frames / 10 ? signal : 0
                }
                mic.handle(buf)
            }
            mic.stop()
            let count = chunks.count
            mic.stop()
            #expect(chunks.count == count)
            #expect(chunks.map(\.count) == (blocks == 1 ? [1920, 1920, 960] : Array(repeating: 1920, count: 5)))

            // Expect silence 20 ms from the end and the marker 5 ms from it.
            let pcm = try #require(AppleOnDeviceSpeech.buffer(chunks.reduce(Data(), +)))
            let samples = try #require(pcm.int16ChannelData?[0])
            let n = Int(pcm.frameLength)
            try #require(n >= 480)
            #expect(abs(Int(samples[n - 480])) < 1024)
            #expect(Float(samples[n - 120]) * signal > 4096)
        }
    }

    @Test func stopBeforeTheFirstBufferEmitsNothing() throws {
        let format = try #require(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        let mic = try microphone(format)
        var packets = 0
        mic.onChunk = { _ in packets += 1 }
        try mic.start()
        mic.stop()
        #expect(packets == 0)
    }
}
