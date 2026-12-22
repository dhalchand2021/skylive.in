import Testing
@testable import FreefallClient

struct FrameGateDriftTests {
    @Test func boundsIncludeBothEndsOfEachChangedRow() {
        var gate = FrameGate(threshold: 6)
        var grid = [UInt8](repeating: 80, count: FrameGate.cols * FrameGate.rows)
        _ = gate.feed(grid, width: 1280, height: 800)
        grid[0] = 86  // exactly at threshold
        grid[FrameGate.cols + 20] = 70
        grid[3 * FrameGate.cols + 4] = 100
        grid[3 * FrameGate.cols + 50] = 60
        grid[7 * FrameGate.cols + 10] = 90
        #expect(gate.feed(grid, width: 1280, height: 800) == [20, 5, 235, 35])
    }

    @Test func smallCropsIncludeThePixelThatChanged() throws {
        for (w, h, x, y) in [(100, 128, 1, 0), (320, 180, 3, 5), (320, 180, 319, 179), (1, 1, 0, 0)] {
            var gate = FrameGate()
            var pixels = [UInt8](repeating: 0, count: w * h * 4)
            func grid() -> [UInt8] {
                pixels.withUnsafeBytes {
                    FrameGate.grid(bytes: $0.baseAddress!, width: w, height: h, bytesPerRow: w * 4)
                }
            }
            _ = gate.feed(grid(), width: w, height: h)
            pixels[(y * w + x) * 4 + 1] = 255
            let change = gate.feed(grid(), width: w, height: h)
            let rect = try #require(change)
            #expect(rect[0] <= x && x < rect[0] + rect[2])
            #expect(rect[1] <= y && y < rect[1] + rect[3])
            #expect(rect[0] + rect[2] <= w && rect[1] + rect[3] <= h)
            #expect(gate.feed(grid(), width: w, height: h) == nil)
        }
    }

    @Test func reportsGradualChangesAgainstTheLastChangedFrame() {
        var gate = FrameGate(threshold: 6)
        var grid = [UInt8](repeating: 80, count: FrameGate.cols * FrameGate.rows)
        let changedCell = 10 * FrameGate.cols + 9
        #expect(gate.feed(grid, width: 1280, height: 800) == [0, 0, 1280, 800])

        grid[changedCell] = 84
        #expect(gate.feed(grid, width: 1280, height: 800) == nil)
        grid[changedCell] = 88
        #expect(gate.feed(grid, width: 1280, height: 800) == [45, 50, 5, 5])
        #expect(gate.feed(grid, width: 1280, height: 800) == nil)
    }
}
