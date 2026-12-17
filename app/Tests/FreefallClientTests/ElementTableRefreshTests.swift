import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Heartbeat frames (changed_rect []) carry the same pixels: the client sends
/// the unchanged note for the table it already holds instead of reading AX
/// again. A first frame, a new frame size or a read in flight still reads.
@Suite struct ElementTableRefreshTests {
    final class Counter: @unchecked Sendable {
        private let lock = NSLock()
        private var n = 0
        func bump() { lock.withLock { n += 1 } }
        var value: Int { lock.withLock { n } }
    }

    let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 100, heightPt: 80, scale: 1)
    let jpeg = Data([0xFF, 0xD8, 0xFF, 0xD9])

    final class Sent: @unchecked Sendable {
        private let lock = NSLock()
        private var items: [Envelope] = []
        func append(_ e: Envelope) { lock.withLock { items.append(e) } }
        var value: [Envelope] { lock.withLock { items } }
    }

    @MainActor func open(reader: @escaping (String, ProcessIdentity?, Mapping) -> ([ElementEntry<AXNode>], Bool)) -> (ClientSession, Sent) {
        var cfg = SessionConfig()
        cfg.targetApp = "FixtureApp"
        cfg.captureEnabled = false
        let s = ClientSession(config: cfg)
        s.connection.isOpen = true
        let sent = Sent()
        s.connection.sentTap = { sent.append($0) }
        s.elementReader = reader
        return (s, sent)
    }

    func frame(_ seq: UInt32, changed: [Int]?, width: Int = 100, height: Int = 80) -> CapturedFrame {
        CapturedFrame(jpeg: jpeg, seq: seq, ts: 1.0, width: width, height: height, display: display, changedRect: changed)
    }

    func tables(_ sent: Sent) -> [AXElements] {
        sent.value.filter { $0.type == EventType.axElements }.compactMap { try? $0.payload(AXElements.self) }
    }

    @MainActor func waitUntil(_ timeout: Double = 2, _ cond: @escaping () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end {
            if cond() { return }
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
    }

    @MainActor @Test func heartbeatFramesSkipTheAXReadAndAdvanceTheTable() async {
        let reads = Counter()
        let (s, sent) = open { _, _, _ in
            reads.bump()
            return ([], false)
        }
        // The first changed frame reads AX and creates the table.
        s.sendFrame(frame(1, changed: [0, 0, 1, 1]))
        await waitUntil { !self.tables(sent).isEmpty }
        #expect(reads.value == 1)
        let first = try? #require(tables(sent).first)
        #expect(first?.frame_seq == 1 && first?.unchanged == nil)
        #expect(first?.elements != nil)

        // Heartbeats (changed_rect []) send unchanged notes with no AX read.
        s.sendFrame(frame(2, changed: []))
        s.sendFrame(frame(3, changed: []))
        #expect(reads.value == 1)
        let afterHeartbeats = tables(sent)
        #expect(afterHeartbeats.count == 3)
        #expect(afterHeartbeats[1].unchanged == true && afterHeartbeats[1].frame_seq == 2)
        #expect(afterHeartbeats[2].unchanged == true && afterHeartbeats[2].frame_seq == 3)
        #expect(afterHeartbeats[2].table == first?.table)
        #expect(afterHeartbeats[2].frame == [100, 80])

        // A changed frame reads again; the same entries come back as an unchanged note.
        s.sendFrame(frame(4, changed: [0, 0, 4, 4]))
        await waitUntil { self.tables(sent).contains { $0.frame_seq == 4 } }
        #expect(reads.value == 2)
        #expect(tables(sent).last?.unchanged == true && tables(sent).last?.frame_seq == 4)
    }

    @MainActor @Test func aHeartbeatBeforeAnyTableStillReads() async {
        let reads = Counter()
        let (s, sent) = open { _, _, _ in
            reads.bump()
            return ([], false)
        }
        s.sendFrame(frame(1, changed: []))
        await waitUntil { !self.tables(sent).isEmpty }
        #expect(reads.value == 1)
        #expect(tables(sent).first?.frame_seq == 1 && tables(sent).first?.unchanged == nil)
    }

    @MainActor @Test func aNewFrameSizeReadsAgainOnTheNextHeartbeat() async {
        let reads = Counter()
        let (s, sent) = open { _, _, _ in
            reads.bump()
            return ([], false)
        }
        s.sendFrame(frame(1, changed: [0, 0, 1, 1]))
        await waitUntil { !self.tables(sent).isEmpty }
        // Different captured size (the capture region changed): a heartbeat
        // cannot reuse the table; it reads.
        s.sendFrame(frame(2, changed: [], width: 120, height: 80))
        await waitUntil { self.tables(sent).count >= 2 }
        #expect(reads.value == 2)
        #expect(tables(sent).last?.frame == [120, 80])
    }

    @MainActor @Test func aHeartbeatDuringAnInFlightReadSendsItsNoteAfterIt() async {
        let reads = Counter()
        let gate = DispatchSemaphore(value: 0)
        let (s, sent) = open { _, _, _ in
            reads.bump()
            if reads.value == 2 { gate.wait() }
            return ([], false)
        }
        // First a table exists.
        s.sendFrame(frame(1, changed: [0, 0, 1, 1]))
        await waitUntil { !self.tables(sent).isEmpty }
        #expect(reads.value == 1)
        // A changed frame starts a read that stalls; a heartbeat arrives while
        // it is in flight and must not start a read of its own.
        s.sendFrame(frame(2, changed: [0, 0, 2, 2]))
        await waitUntil { s.readingElements }
        s.sendFrame(frame(3, changed: []))
        #expect(s.pendingUnchangedElements?.seq == 3)
        gate.signal()
        await waitUntil { self.tables(sent).contains { $0.frame_seq == 3 } }
        #expect(reads.value == 2)  // one read for frame 2, none for the heartbeat
        let notes = tables(sent)
        #expect(notes.count == 3)
        #expect(notes[0].frame_seq == 1 && notes[0].unchanged == nil)
        #expect(notes[1].frame_seq == 2 && notes[1].unchanged == true && notes[1].table == notes[0].table)
        #expect(notes[2].frame_seq == 3 && notes[2].unchanged == true && notes[2].table == notes[0].table)
        #expect(s.pendingUnchangedElements == nil && !s.readingElements)
    }
}
