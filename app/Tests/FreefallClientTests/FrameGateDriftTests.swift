import Testing
@testable import FreefallClient

struct FrameGateDriftTests {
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

    @Test func rawFeedRejectsInvalidDimensionsBeforeSampling() {
        var gate = FrameGate()
        [UInt8](repeating: 0, count: 8).withUnsafeBytes { buffer in
            guard let bytes = buffer.baseAddress else { return }
            #expect(gate.feed(bytes: bytes, width: 0, height: 1, bytesPerRow: 8) == nil)
            #expect(gate.feed(bytes: bytes, width: 2, height: 0, bytesPerRow: 8) == nil)
            #expect(gate.feed(bytes: bytes, width: 2, height: 1, bytesPerRow: 7) == nil)
        }
        #expect(gate.last == nil && !gate.caretOnly)
    }

    @Test func fractionalCellsAndGridOnlyBaseline() {
        let w = 410, h = 160, stride = w * 4 + 8
        let off = [UInt8](repeating: 240, count: stride * h)
        var on = off
        for y in 60..<80 { for x in 204..<208 {
            let i = y * stride + x * 4
            for k in 0..<3 { on[i + k] = (205...206).contains(x) ? 20 : 216 }
        } }
        var gate = FrameGate()
        func feed(_ pixels: [UInt8]) -> [Int]? {
            pixels.withUnsafeBytes {
                gate.feed(bytes: $0.baseAddress!, width: w, height: h, bytesPerRow: stride)
            }
        }
        _ = feed(off)
        #expect(feed(on)?[2] == 5) // 410 / 256 rounds up to two pixels per cell
        #expect(gate.caretOnly)
        _ = feed(off)
        #expect(gate.caretOnly)
        var grid = [UInt8](repeating: 240, count: FrameGate.cols * FrameGate.rows)
        grid[70 * FrameGate.cols + 128] = 120
        _ = gate.feed(grid, width: w, height: h)
        #expect(feed(on) != nil)
        #expect(!gate.caretOnly) // no raw snapshot for the intervening grid
    }
}
