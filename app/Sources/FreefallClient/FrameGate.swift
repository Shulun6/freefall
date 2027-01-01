import CoreGraphics
import Foundation

/// Cheap change detection for screen frames: a dense 256 x 160 luma sample
/// grid per frame (one point every ~5 px of a 1280 px frame); a frame counts
/// as changed when any point moves by more than `threshold`. Returns the
/// changed region in frame pixels. Pure, unit tested.
///
/// The grid used to be 32 x 20 with four points per cell, which missed small
/// changes such as a few typed characters or a label update. ScreenCaptureKit
/// then stops delivering frames for the idle screen, so the brain planned and
/// verified on a frame from before the action until something else moved.
public struct FrameGate {
    public static let cols = 256, rows = 160
    public var threshold: Int
    public private(set) var last: [UInt8]?

    private var lastWidth = 0, lastHeight = 0
    private var pixels: Data?
    private var stride = 0
    private(set) var caretOnly = false

    public init(threshold: Int = 6) { self.threshold = threshold }

    /// Sample a luma grid from 32-bit BGRA (or RGBA) pixels.
    public static func grid(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [UInt8] {
        var out = [UInt8](repeating: 0, count: cols * rows)
        let p = bytes.assumingMemoryBound(to: UInt8.self)
        // Sample at cell centers so a cell's point is not always its first pixel.
        let xs = (0..<cols).map { min(width - 1, ($0 * width + width / 2) / cols) * 4 }
        for r in 0..<rows {
            let row = p + min(height - 1, (r * height + height / 2) / rows) * bytesPerRow
            for c in 0..<cols {
                let o = xs[c]
                out[r * cols + c] = UInt8((Int(row[o]) * 29 + Int(row[o + 1]) * 150 + Int(row[o + 2]) * 77) >> 8)
            }
        }
        return out
    }

    /// Feed a grid; returns nil when unchanged, else the changed rect
    /// `[x, y, w, h]` in a `width` x `height` frame.
    public mutating func feed(_ grid: [UInt8], width: Int, height: Int) -> [Int]? {
        caretOnly = false
        guard let prev = last, prev.count == grid.count, width == lastWidth, height == lastHeight else {
            pixels = nil
            lastWidth = width
            lastHeight = height
            last = grid
            return [0, 0, width, height]
        }
        var minC = Int.max, minR = Int.max, maxC = -1, maxR = -1
        for i in 0..<grid.count where abs(Int(grid[i]) - Int(prev[i])) > threshold {
            let r = i / Self.cols, c = i % Self.cols
            minC = min(minC, c); maxC = max(maxC, c); minR = min(minR, r); maxR = max(maxR, r)
        }
        guard maxC >= 0 else { return nil }
        // Keep the baseline until a change is reported so successive small
        // updates can accumulate instead of disappearing into heartbeats.
        last = grid
        let cw = Double(width) / Double(Self.cols), rh = Double(height) / Double(Self.rows)
        let x = Int(Double(minC) * cw), y = Int(Double(minR) * rh)
        return [x, y, Int(Double(maxC + 1) * cw) - x, Int(Double(maxR + 1) * rh) - y]
    }

    /// Still send every grid change. A single grid column can hide a whole
    /// glyph, so only exempt clicks after checking the actual pre-JPEG pixels.
    mutating func feed(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [Int]? {
        let grid = Self.grid(bytes: bytes, width: width, height: height, bytesPerRow: bytesPerRow)
        guard let rect = feed(grid, width: width, height: height) else { return nil }
        // A sampled bounding box can extend one grid cell past either end.
        if let pixels, stride == bytesPerRow, rect[2] <= 2 + 2 * (width / Self.cols),
           rect[3] <= 32 + 2 * (height / Self.rows) {
            caretOnly = pixels.withUnsafeBytes { old in
                isCaret(old: old.baseAddress!, new: bytes, width: width, height: height, rect: rect)
            }
        }
        // One local BGRA copy, advanced with the grid baseline. Retaining the
        // ScreenCaptureKit buffer instead would tie up its small buffer pool.
        pixels = Data(bytes: bytes, count: bytesPerRow * height)
        stride = bytesPerRow
        return rect
    }

    private func isCaret(old: UnsafeRawPointer, new: UnsafeRawPointer, width: Int, height: Int, rect: [Int]) -> Bool {
        let a = old.assumingMemoryBound(to: UInt8.self), b = new.assumingMemoryBound(to: UInt8.self)
        var left = width, right = -1, top = height, bottom = -1, count = 0, direction = 0
        // Include the gaps between samples and the ends of the stroke.
        for y in max(0, rect[1] - 8)..<min(height, rect[1] + rect[3] + 8) {
            for x in max(0, rect[0] - 8)..<min(width, rect[0] + rect[2] + 8) {
                let i = y * stride + x * 4
                let db = Int(b[i]) - Int(a[i]), dg = Int(b[i + 1]) - Int(a[i + 1]), dr = Int(b[i + 2]) - Int(a[i + 2])
                if max(abs(db), abs(dg), abs(dr)) <= threshold { continue }
                let delta = 29 * db + 150 * dg + 77 * dr
                guard abs(delta) > 48 * 256, direction == 0 || direction == delta.signum() else { return false }
                direction = delta.signum()
                left = min(left, x); right = max(right, x)
                top = min(top, y); bottom = max(bottom, y)
                count += 1
            }
        }
        let w = right - left + 1, h = bottom - top + 1
        return (1...2).contains(w) && (8...32).contains(h) && count == w * h
    }

    public mutating func reset() { self = FrameGate(threshold: threshold) }
}
