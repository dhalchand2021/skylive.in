import AppKit
import Foundation
import Testing
@testable import FreefallApp

private func sampleReceiptTask() -> TaskRecord {
    var task = TaskRecord(id: "1", title: "private request", state: "stopped", started: Date(), mode: "dry-run")
    task.notes = ["private summary"]
    task.steps = [Step(id: "c1", line: "type <script>private</script>", text: "private", status: .done)]
    var receipt = RunReceipt(model: "private model")
    receipt.record("c1", verdict: "confirm")
    receipt.answer("c1", approved: true)
    receipt.record("c2", verdict: "confirm")
    receipt.answer("c2", approved: false)
    receipt.record("c3", verdict: "block")
    receipt.before = Data([1, 2, 3])
    receipt.after = Data([4, 5, 6])
    task.receipt = receipt
    return task
}

@Test func clearingThumbnailsPreservesUnfinishedRunsBeyondHistoryLimit() throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: file) }
    var tasks = (0..<202).map { index in
        var task = sampleReceiptTask()
        task.id = String(index)
        task.run = TaskBook.run(session: "current", task: task.id)
        if index == 200 { task.state = "active" }
        if index == 201 { task.state = "queued" }
        return task
    }
    HistoryStore.clearThumbnails(&tasks, session: "current", to: file)
    let saved = try JSONDecoder().decode([TaskRecord].self, from: Data(contentsOf: file))
    #expect(saved.count == 202)
    #expect(saved.suffix(2).map(\.state) == ["active", "queued"])
    #expect(tasks.allSatisfy { $0.receipt?.before == nil && $0.receipt?.after == nil })
    #expect(saved.map(\.receipt) == tasks.map(\.receipt))
}

@Test func receiptExcludesFreeTextAndPixelsByDefault() {
    let task = sampleReceiptTask()
    let html = RunReceipt.html(task)
    #expect(!html.contains("private"))
    #expect(!html.contains("data:image"))
    #expect(html.contains("Approved"))
    #expect(html.contains("Declined or timed out"))
    #expect(html.contains("Blocked"))
    #expect(html.contains("Simulated"))
    #expect(html.contains("stopped"))
    #expect(!html.contains("<script>"))
}

@Test func receiptTextAndFramesAreIndependentChoices() {
    let task = sampleReceiptTask()
    let text = RunReceipt.html(task, includeText: true)
    #expect(text.contains("private request"))
    #expect(text.contains("&lt;script&gt;private&lt;/script&gt;"))
    #expect(!text.contains("data:image"))
    let images = RunReceipt.html(task, includeImages: true)
    #expect(images.contains("data:image/jpeg;base64,AQID"))
    #expect(images.contains("data:image/jpeg;base64,BAUG"))
    #expect(!images.contains("private"))
}

@Test func receiptRoundTripsWithItsTaskAndLegacyHistoryStillLoads() throws {
    var task = sampleReceiptTask()
    for _ in 0..<2 {
        let data = try JSONEncoder().encode(task)
        let copy = try JSONDecoder().decode(TaskRecord.self, from: data)
        #expect(copy == task)
        task.receipt = nil
    }
}

@Test func receiptFramesStayWithTheirOwnRun() throws {
    let bitmap = try #require(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 640, pixelsHigh: 320,
                                              bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false,
                                              isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
    let jpeg = try #require(bitmap.representation(using: .jpeg, properties: [:]))
    var frames = ReceiptFrames()
    var receipt = RunReceipt(model: "fixture")
    frames.observe(jpeg, for: "first/1")
    frames.finish("second/1", into: &receipt)
    #expect(receipt.before == nil)
    frames.observe(Data(), for: "first/1")
    frames.observe(jpeg, for: "first/1")
    frames.finish("first/1", into: &receipt)
    let first = try #require(receipt.before)
    #expect(NSBitmapImageRep(data: first)?.pixelsWide == 480)
    #expect(receipt.after != nil)
    var next = RunReceipt(model: "fixture")
    frames.finish("first/1", into: &next)
    #expect(next.before == nil)
    #expect(next.after == nil)
}
