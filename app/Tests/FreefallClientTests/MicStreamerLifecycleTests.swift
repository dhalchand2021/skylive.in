import AVFoundation
import Foundation
import Testing
@testable import FreefallClient

/// Synthetic microphone lifecycle: no audio device, tap or permission prompt.
@Suite struct MicStreamerLifecycleTests {
    final class FakeBackend: AudioInputBackend {
        enum StartFailure: Error { case failed }

        let format = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1)!
        var calls: [String] = []
        var handlers: [(AVAudioPCMBuffer) -> Void] = []
        var startError: Error?
        var selectedDevice: UInt32?
        var onRemoveTap: (() -> Void)?

        func selectDevice(_ deviceID: UInt32?) { selectedDevice = deviceID }
        func tapFormat() -> AVAudioFormat { format }

        func installTap(format: AVAudioFormat, handler: @escaping (AVAudioPCMBuffer) -> Void) {
            calls.append("installTap")
            handlers.append(handler)
        }

        func start() throws {
            calls.append("start")
            if let startError { throw startError }
        }

        func stop() { calls.append("stop") }
        func removeTap() {
            calls.append("removeTap")
            onRemoveTap?()
        }
    }

    final class Recorder {
        let lock = NSLock()
        let firstCallback = DispatchSemaphore(value: 0)
        var stopped = false
        var lateChunks = 0
        var lateLevels = 0
        var signaled = false

        func reset() {
            lock.withLock {
                stopped = false
                lateChunks = 0
                lateLevels = 0
                signaled = false
            }
        }

        func level() {
            var signal = false
            lock.withLock {
                if stopped { lateLevels += 1 }
                if !signaled { signaled = true; signal = true }
            }
            if signal { firstCallback.signal() }
        }

        func chunk() {
            var signal = false
            lock.withLock {
                if stopped { lateChunks += 1 }
                if !signaled { signaled = true; signal = true }
            }
            if signal { firstCallback.signal() }
        }
    }

    func buffer(seconds: Double = 0.02, amplitude: Float = 0.4) -> AVAudioPCMBuffer {
        let rate = 24_000.0
        let fmt = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
        let n = AVAudioFrameCount(rate * seconds)
        let b = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: n)!
        b.frameLength = n
        let p = b.floatChannelData![0]
        for i in 0..<Int(n) { p[i] = amplitude * Float(sin(2 * .pi * 440 * Double(i) / rate)) }
        return b
    }

    @Test func stopStopsEngineBeforeRemovingTap() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        mic.deviceID = 7
        try mic.start()
        #expect(mic.running)
        #expect(backend.selectedDevice == 7)

        mic.stop()
        #expect(!mic.running)
        #expect(backend.calls == ["installTap", "start", "stop", "removeTap"])
    }

    @Test func failedStartRemovesTapAndDropsItsBuffers() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        var chunks: [Data] = []
        var levels = 0
        mic.onChunk = { chunks.append($0) }
        mic.onLevel = { _ in levels += 1 }

        backend.startError = FakeBackend.StartFailure.failed
        #expect(throws: FakeBackend.StartFailure.self) { try mic.start() }
        #expect(!mic.running)
        #expect(backend.calls == ["installTap", "start", "removeTap"])

        let failedTap = try #require(backend.handlers.last)
        failedTap(buffer())
        #expect(chunks.isEmpty)
        #expect(levels == 0)

        backend.startError = nil
        try mic.start()
        #expect(mic.running)
        #expect(backend.calls == ["installTap", "start", "removeTap", "installTap", "start"])

        let liveTap = try #require(backend.handlers.last)
        liveTap(buffer(seconds: 0.01))
        #expect(levels == 1)
        #expect(chunks.isEmpty)  // 10 ms stays pending until stop

        mic.stop()
        let tail = try #require(chunks.last)
        #expect(tail.count > 0 && tail.count < 1_920)  // only the 10 ms live press
    }

    @Test func repeatedStopIsIdempotent() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }
        try mic.start()
        backend.handlers[0](buffer())
        mic.stop()

        #expect(chunks.count == 1)
        let callsAfterFirstStop = backend.calls
        mic.stop()
        mic.stop()

        #expect(backend.calls == callsAfterFirstStop)
        #expect(backend.calls.filter { $0 == "stop" }.count == 1)
        #expect(backend.calls.filter { $0 == "removeTap" }.count == 1)
        #expect(chunks.count == 1)
        #expect(!mic.running)
    }

    @Test func twoPressesTearDownInOrderAndFlushSeparateAudio() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }

        try mic.start()
        backend.handlers[0](buffer(seconds: 0.02))
        mic.stop()
        #expect(backend.calls == ["installTap", "start", "stop", "removeTap"])
        #expect(chunks.count == 1)

        // A short second press starts clean: no pending samples from press one.
        try mic.start()
        backend.handlers[1](buffer(seconds: 0.01, amplitude: 0.1))
        mic.stop()
        #expect(backend.calls == ["installTap", "start", "stop", "removeTap",
                                  "installTap", "start", "stop", "removeTap"])
        #expect(chunks.count == 2)
        #expect(chunks[1].count > 0 && chunks[1].count < chunks[0].count)
        #expect(chunks[1] != chunks[0])
    }

    @Test func lateTapCallbackFromEarlierPressIsIgnored() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        var chunks: [Data] = []
        var levels = 0
        mic.onChunk = { chunks.append($0) }
        mic.onLevel = { _ in levels += 1 }

        try mic.start()
        let press1 = try #require(backend.handlers.last)
        press1(buffer(seconds: 0.02))
        #expect(levels == 1)
        #expect(chunks.isEmpty)
        mic.stop()
        #expect(chunks.count == 1)
        let chunksAfterPress1 = chunks.count
        let levelsAfterPress1 = levels

        // Late callback after stop.
        press1(buffer(seconds: 0.02))
        #expect(chunks.count == chunksAfterPress1)
        #expect(levels == levelsAfterPress1)

        // Late callback after the next press has started.
        try mic.start()
        let press2 = try #require(backend.handlers.last)
        press1(buffer(seconds: 0.02))
        #expect(chunks.count == chunksAfterPress1)
        #expect(levels == levelsAfterPress1)

        press2(buffer(seconds: 0.01, amplitude: 0.1))
        #expect(levels == levelsAfterPress1 + 1)
        #expect(chunks.count == chunksAfterPress1)

        // Old callback must not pollute press two's pending tail either.
        press1(buffer(seconds: 0.02))
        #expect(levels == levelsAfterPress1 + 1)
        mic.stop()
        #expect(chunks.count == chunksAfterPress1 + 1)
        #expect(chunks.last!.count < chunks[0].count)
    }

    @Test func inFlightFullChunkEmitsBeforeStopTail() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        let recorderLock = NSLock()
        let fullChunkEntered = DispatchSemaphore(value: 0)
        let releaseFullChunk = DispatchSemaphore(value: 0)
        let stopDetachedTap = DispatchSemaphore(value: 0)
        let fullChunkBytes = 1_920  // 40 ms at 24 kHz PCM16
        var chunks: [Data] = []
        var blockedFullChunk = false
        var stopReturned = false
        var lateChunks = 0

        backend.onRemoveTap = { stopDetachedTap.signal() }
        mic.onChunk = { chunk in
            let block = recorderLock.withLock {
                if chunk.count == fullChunkBytes && !blockedFullChunk {
                    blockedFullChunk = true
                    return true
                }
                return false
            }
            if block {
                fullChunkEntered.signal()
                releaseFullChunk.wait()
            }
            recorderLock.withLock {
                if stopReturned { lateChunks += 1 }
                chunks.append(chunk)
            }
        }

        try mic.start()
        let handler = try #require(backend.handlers.last)
        let buf = buffer(seconds: 0.041)  // one full chunk and some pending
        let tapDone = DispatchGroup()
        tapDone.enter()
        // Dedicated OS threads avoid starving behind Swift Testing's cooperative pool on small CI runners.
        Thread {
            handler(buf)
            tapDone.leave()
        }.start()
        #expect(fullChunkEntered.wait(timeout: .now() + .seconds(5)) == .success)

        let stopDone = DispatchGroup()
        stopDone.enter()
        Thread {
            mic.stop()
            stopDone.leave()
        }.start()
        #expect(stopDetachedTap.wait(timeout: .now() + .seconds(5)) == .success)
        // stop() must block on tapGroup.wait() until the in-flight full chunk finishes.
        #expect(stopDone.wait(timeout: .now() + .milliseconds(30)) == .timedOut)
        releaseFullChunk.signal()

        #expect(stopDone.wait(timeout: .now() + .seconds(5)) == .success)
        tapDone.wait()

        let (emitted, late) = recorderLock.withLock {
            stopReturned = true
            return (chunks, lateChunks)
        }
        #expect(late == 0)
        try #require(emitted.count == 2)
        #expect(emitted[0].count == fullChunkBytes)
        #expect(emitted[1].count > 0 && emitted[1].count < fullChunkBytes)

        // A tap callback arriving after stop() returns emits nothing.
        handler(buf)
        let (afterStop, lateAfterStop) = recorderLock.withLock { (chunks, lateChunks) }
        #expect(lateAfterStop == 0)
        #expect(afterStop.count == 2)
    }

    @Test func concurrentTapCallbacksRacingStopEmitNothingAfterStopReturns() throws {
        let backend = FakeBackend()
        let mic = MicStreamer(backend: backend)
        let recorder = Recorder()
        mic.onLevel = { _ in recorder.level() }
        mic.onChunk = { _ in recorder.chunk() }

        let buf = buffer(seconds: 0.041)  // one full chunk and some pending
        for _ in 0..<8 {
            recorder.reset()
            try mic.start()
            let handler = try #require(backend.handlers.last)
            let firing = DispatchGroup()
            for _ in 0..<4 {
                firing.enter()
                Thread {
                    handler(buf)
                    firing.leave()
                }.start()
            }
            #expect(recorder.firstCallback.wait(timeout: .now() + .seconds(5)) == .success)

            mic.stop()
            recorder.lock.withLock { recorder.stopped = true }
            firing.wait()

            #expect(!mic.running)
            let (lateChunks, lateLevels) = recorder.lock.withLock {
                (recorder.lateChunks, recorder.lateLevels)
            }
            #expect(lateChunks == 0)
            #expect(lateLevels == 0)
        }
    }
}
