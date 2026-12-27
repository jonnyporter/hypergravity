import Metal
import SwiftUI
import XCTest

/// SwiftUI owns its queue. Observe public MTLCommandBuffer.commit only in the isolated
/// cost test, so the timing includes the actual shader, not a blit of a finished image.
private final class GPUFrames: @unchecked Sendable {
    private let lock = NSLock()
    private var submitted: [MTLCommandBuffer] = []

    func observe(on device: MTLDevice) throws -> () -> Void {
        let sample = try XCTUnwrap(device.makeCommandQueue()?.makeCommandBuffer())
        let commit = #selector(MTLCommandBuffer.commit)
        let method = try XCTUnwrap(class_getInstanceMethod(object_getClass(sample), commit))
        let original = method_getImplementation(method)
        let call = unsafeBitCast(original, to: (@convention(c) (AnyObject, Selector) -> Void).self)
        let record: @convention(block) (AnyObject) -> Void = { object in
            if let buffer = object as? MTLCommandBuffer {
                self.lock.withLock { self.submitted.append(buffer) }
            }
            call(object, commit)
        }
        let replacement = imp_implementationWithBlock(record)
        method_setImplementation(method, replacement)
        return {
            method_setImplementation(method, original)
            imp_removeBlock(replacement)
        }
    }

    func take() -> [MTLCommandBuffer] {
        lock.withLock {
            defer { submitted.removeAll() }
            return submitted
        }
    }

    /// Count overlapping command buffers only once.
    func milliseconds() throws -> Double {
        let buffers = take()
        guard !buffers.isEmpty else { throw CaptureError("No Metal buffers observed. GPU time is unknown.") }
        for buffer in buffers {
            buffer.waitUntilCompleted()
            guard buffer.status == .completed, buffer.gpuStartTime > 0, buffer.gpuEndTime >= buffer.gpuStartTime else {
                throw buffer.error ?? CaptureError("GPU timestamps missing.")
            }
        }
        var end = 0.0, total = 0.0
        for buffer in buffers.sorted(by: { $0.gpuStartTime < $1.gpuStartTime }) {
            total += max(0, buffer.gpuEndTime - max(end, buffer.gpuStartTime))
            end = max(end, buffer.gpuEndTime)
        }
        return total * 1000
    }
}

extension Clip {
    func measure() async throws -> String {
        let device = try XCTUnwrap(MTLCreateSystemDefaultDevice())
        let context = try bitmap()
        let frames = GPUFrames()
        let restore = try frames.observe(on: device)
        defer { restore() }

        func render(_ time: Double) throws -> Double {
            try autoreleasepool {
                try draw(at: time, into: context)
                return try frames.milliseconds()
            }
        }

        for _ in 0..<8 { _ = try render(0) }
        // Run the same SwiftUI schedule as the view, without a window or display link.
        func run(_ rate: BlackHolePace, for duration: Double) async throws -> ([Double], Double) {
            var samples: [Double] = []
            let origin = Date(timeIntervalSinceReferenceDate: 0)
            let entries = Depth.schedule(rate).entries(from: origin, mode: .normal)
            let start = ContinuousClock.now
            for date in entries {
                let time = date.timeIntervalSince(origin)
                guard time < duration - 1e-6 else { break }
                try await Task.sleep(until: start + .seconds(time), clock: .continuous)
                samples.append(try render(time))
            }
            try await Task.sleep(until: start + .seconds(duration), clock: .continuous)
            let elapsed = start.duration(to: .now).components
            let seconds = Double(elapsed.seconds) + Double(elapsed.attoseconds) / 1e18
            return (samples, Double(samples.count) / seconds)
        }
        let (_, rest) = try await run(Depth.pace(.init()), for: 1)
        XCTAssertEqual(rest, 0)
        XCTAssertTrue(frames.take().isEmpty)

        var (samples, fps) = try await run(pace, for: duration)
        if pace == .still {
            // Price a single refresh, even for a widget that has no clock.
            for _ in 0..<30 { samples.append(try render(0)) }
        }
        let peak = try XCTUnwrap(samples.max())
        samples.sort()
        let mean = samples.reduce(0, +) / Double(samples.count)
        let p95 = samples[Int(ceil(0.95 * Double(samples.count))) - 1]
        return """
        \(device.name), \(width) x \(height) pt @\(scale)x, \(pixelsWide) x \(pixelsHigh) px
        \(layered ? "AppKit and CARenderer" : "SwiftUI ImageRenderer"), Metal command times, 8 warmups, \(samples.count) samples
        \(String(format: "GPU ms/frame mean %.3f, p95 %.3f, max %.3f", mean, p95, peak))
        \(String(format: "Headless frames/s at rest %.0f (1 s), moving %.2f", rest, fps))
        Mac budget \(Depth.macMilliseconds) ms. No device or display measurement.

        """
    }
}
