import CoreGraphics
import Foundation
import ImageIO
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Synthetic BGRA frames through the real grid, click history and dry-run pump.
/// At this scale a 1px caret and a 4px control can hit the same grid column.
@Suite(.serialized) struct CaretStaleTests {
    let width = 1280, height = 800
    let area = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1280, heightPt: 800, scale: 1)

    func paint(_ pixels: inout [UInt8], _ xs: Range<Int>, _ ys: Range<Int>, _ value: UInt8 = 20) {
        for y in ys { for x in xs {
            let i = (y * width + x) * 4
            for k in 0..<3 { pixels[i + k] = value }
        } }
    }

    func session() -> ClientSession {
        var config = SessionConfig()
        config.mode = .dryRun
        config.captureEnabled = false
        config.inputTap = false
        return ClientSession(config: config)
    }

    @MainActor func click(_ s: ClientSession, refused: Bool) async {
        let out: ExecOutcome = await withCheckedContinuation { done in
            s.events.commandDone = { _, result in done.resume(returning: result) }
            s.queue = [WireCommand(cmdID: "c", line: "click 642 402", frameSeq: 1, mode: "dry-run")]
            s.pump()
        }
        if refused {
            #expect(!out.ok && out.error == "stale_target")
            #expect(out.via == "none" && out.preDispatchRefusal && out.planned.isEmpty)
        } else {
            #expect(out.ok && out.via == "dry-run")
            #expect(out.planned.contains { $0.kind == .mouseDown })
        }
        #expect(s.executor.postedCount == 0)
    }

    func capture(_ frames: [[UInt8]]) -> ClientSession {
        let s = session()
        let source = ScreenCapturer(options: CaptureOptions(), clock: s.clock) { frame in
            var old = frame
            old.ts -= 3
            s.recordFrame(old)
        }
        for pixels in frames {
            let rect = pixels.withUnsafeBytes {
                source.gate.feed(bytes: $0.baseAddress!, width: width, height: height, bytesPerRow: width * 4)
            }
            source.send(Data(), width: width, height: height, changed: rect ?? [], area: area, windows: 1)
        }
        return s
    }

    @Test func recompressedCellWithBlink() async throws {
        // The capture gate normally sees raw pixels. Round-trip a low-contrast
        // pattern first to check real quantization noise alongside the stroke.
        let ctx = try #require(CGContext(data: nil, width: 16, height: 16, bitsPerComponent: 8, bytesPerRow: 16,
                                         space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0))
        let bytes = try #require(ctx.data).assumingMemoryBound(to: UInt8.self)
        for i in 0..<256 { bytes[i] = i.isMultiple(of: 2) ? 239 : 241 }
        for _ in 0..<2 {
            let image = try #require(ctx.makeImage())
            let jpeg = try #require(ScreenCapturer.jpeg(image, quality: 0.7))
            let source = try #require(CGImageSourceCreateWithData(jpeg as CFData, nil))
            let decoded = try #require(CGImageSourceCreateImageAtIndex(source, 0, nil))
            ctx.draw(decoded, in: CGRect(x: 0, y: 0, width: 16, height: 16))
        }
        var before = [UInt8](repeating: 240, count: width * height * 4)
        var after = before
        let decoded = try #require(ctx.data).assumingMemoryBound(to: UInt8.self)
        for i in 0..<16 {
            let column = (645 + i)..<(646 + i)
            paint(&before, column, 392..<408, i.isMultiple(of: 2) ? 239 : 241)
            paint(&after, column, 392..<408, decoded[i])
        }
        #expect(before != after)
        paint(&after, 642..<643, 392..<412)
        await click(capture([before, after]), refused: false)
    }

    @Test(arguments: [1, 2]) func repeatedBlinkAndMinorNoiseAllowClicks(stroke: Int) async {
        var off = [UInt8](repeating: 240, count: width * height * 4)
        paint(&off, 627..<638, 397..<399)
        paint(&off, 627..<638, 402..<404)
        var on = off
        // The grid runs before JPEG encoding. Add a small channel drift near the caret.
        paint(&on, 645..<650, 392..<412, 238)
        paint(&on, 642..<(642 + stroke), 392..<412)
        let s = capture([off, on, off, on])
        #expect(s.history.entries.dropFirst().allSatisfy { $0.changedRect == [640, 390, 5, 20] && $0.caretOnly })
        #expect(s.history.isStale(seq: 1, now: s.clock.now(), point: (642, 402))) // still protects drags
        await click(s, refused: false)
    }

    @Test(arguments: ["text", "button", "highlight", "dialog", "scroll", "move", "rule", "dot", "mixed"])
    func realChangesRefuseBeforeDispatch(change: String) async {
        var before = [UInt8](repeating: 240, count: width * height * 4)
        var after = before
        switch change {
        case "text":
            paint(&after, 642..<644, 392..<412)
            paint(&after, 640..<645, 392..<394) // a T, same sampled column as a caret
        case "button": paint(&after, 641..<645, 392..<412)
        case "highlight": paint(&after, 620..<670, 390..<415, 230)
        case "dialog": paint(&after, 350..<950, 200..<600, 190)
        case "scroll":
            paint(&before, 0..<width, 392..<412)
            paint(&after, 0..<width, 412..<432)
        case "move":
            paint(&before, 636..<638, 392..<412)
            paint(&after, 642..<644, 392..<412)
        case "rule": paint(&after, 642..<643, 0..<height)
        case "dot": paint(&after, 642..<643, 402..<403)
        default:
            paint(&after, 642..<643, 392..<412)
            paint(&after, 647..<648, 392..<412)
        }
        await click(capture([before, after, before]), refused: true)
    }

    @Test(arguments: ["resolution", "scale", "region", "display", "windows"])
    func geometryInvalidatesEvenIdenticalHeartbeats(change: String) async {
        let s = session()
        var frame = CapturedFrame(jpeg: Data(), seq: 1, ts: s.clock.now(), width: width, height: height,
                                  display: area, changedRect: [], windows: 1)
        s.recordFrame(frame)
        frame.seq = 2
        switch change {
        case "resolution": frame.width = 1024
        case "scale": frame.display.scale = 2
        case "region": frame.display.x = 10
        case "display": frame.display.id = 2
        default: frame.windows = 2
        }
        s.recordFrame(frame)
        await click(s, refused: true)
    }
}
