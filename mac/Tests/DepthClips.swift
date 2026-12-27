import AVFoundation
import SwiftUI
import XCTest

/// Add a case here. Return any SwiftUI view built from local fixtures and elapsed seconds.
@MainActor final class DepthClips: XCTestCase {
    private func clip(named name: String) throws -> Clip {
        switch name {
        case "stars-mac", "stars-phone":
            // As on the page of a new session, with the words that stand below it.
            let isPhone = name == "stars-phone", hole: CGFloat = isPhone ? 210 : 340
            // The stars take minutes for one turn. HG_CLIP_QUICK shows more of it at once.
            let quick = ProcessInfo.processInfo.environment["HG_CLIP_QUICK"].flatMap(Double.init) ?? 1
            return Clip(width: isPhone ? 393 : 1100, height: isPhone ? 430 : 720, duration: 12, stills: [0, 1, 6]) { seconds in
                VStack(spacing: 14) {
                    BlackHoleView(state: .opening, size: hole, framing: .open, hasSky: true)
                        .environment(\.depthTime, Date(timeIntervalSinceReferenceDate: seconds * quick))
                    Text(Copy.FirstStart.prompt).type(.title).foregroundStyle(HG.ink)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background { HG.background }
            }
        case "behind-phone", "behind-mac":
            // A conversation that has just begun: the first words, and an answer after five seconds.
            let isPhone = name == "behind-phone"
            return Clip(width: isPhone ? 393 : 900, height: isPhone ? 640 : 700, duration: 8, stills: [0, 0.9, 1.8, 3, 8]) { seconds in
                VStack(alignment: .leading, spacing: 18) {
                    Text("Why does the importer skip rows with two dates?")
                        .type(isPhone ? .body : .macBody).foregroundStyle(HG.ink)
                        .padding(.horizontal, 14).padding(.vertical, 10)
                        .background(HG.raised, in: .rect(cornerRadius: 16))
                        .frame(maxWidth: .infinity, alignment: .trailing)
                    if seconds > 5 {
                        Text("Read 6 files, searched 2 times").type(.small).foregroundStyle(HG.muted)
                        ForEach(0..<5, id: \.self) { _ in
                            Text("The parser takes the first column that looks like a date and gives up when a second one follows. I kept the first one and added a test for both orders, so rows like these come in now.")
                                .type(isPhone ? .body : .macBody).foregroundStyle(HG.ink)
                        }
                        Text("Took 42 seconds").type(.small).foregroundStyle(HG.dim)
                    }
                    Spacer()
                }
                .padding(.horizontal, isPhone ? 20 : 110).padding(.top, 24)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background {
                    HoleBehind(leaves: true, isRead: seconds > 5)
                        .environment(\.depthTime, Date(timeIntervalSinceReferenceDate: seconds))
                }
                .background { HG.background }
            }
        case "depth-1":
            return Clip(width: 280, height: 280, duration: 2) { _ in
                BlackHoleView(state: .running, size: 280)
            }
        case "marks-1":
            try MarkSample.checkShapes()
            return Clip(width: 320, height: 410, duration: 3, stills: [0, 0.75, 1.5]) { _ in
                MarkSample()
            }

        case "marks-1":
            try MarkSample.checkShapes()
            return Clip(width: 320, height: 410, duration: 3, stills: [0, 0.75, 1.5]) { _ in
                MarkSample()
            }
        case "load-1", "load-1-1x", "load-1-3x", "load-mac":
            let size = name == "load-mac" ? 250 : 300
            let scale = ["load-1-1x": 1, "load-1-3x": 3][name] ?? 2
            return Clip(width: size + 16, height: size + 16, duration: 3, scale: scale,
                        stills: [0.45, 1.5, 2.75]) { seconds in
                ModelLoadingHole(progress: seconds / 3, size: CGFloat(size))
            }
        case "load-rates":
            let share = MemoryShare(total: 64, model: 20, free: 31)
            let read = ModelNow(modelID: "local", displayName: "Local", doing: .reading, readPerSecond: 175)
            let write = ModelNow(modelID: "local", displayName: "Local", doing: .writing, writePerSecond: 12)
            let change = 2.0
            let ratio = try XCTUnwrap(read.diskSpeed) / XCTUnwrap(write.diskSpeed)
            return Clip(width: 250, height: 250, duration: 4) { seconds in
                let reading = seconds < change
                let time = reading ? seconds : change * ratio + seconds - change
                MemoryHole(share: share, size: 250, lineWidth: 5)
                    .modelFlow(reading ? read : write)
                    .environment(\.depthTime, Date(timeIntervalSinceReferenceDate: time))
            }

        case "marks-1":
            try MarkSample.checkShapes()
            return Clip(width: 320, height: 410, duration: 3, stills: [0, 0.75, 1.5]) { _ in
                MarkSample()
            }
        case "load-1", "load-1-1x", "load-1-3x", "load-mac":
            let size = name == "load-mac" ? 250 : 300
            let scale = ["load-1-1x": 1, "load-1-3x": 3][name] ?? 2
            return Clip(width: size + 16, height: size + 16, duration: 3, scale: scale,
                        stills: [0.45, 1.5, 2.75]) { seconds in
                ModelLoadingHole(progress: seconds / 3, size: CGFloat(size))
            }
        case "load-rates":
            let share = MemoryShare(total: 64, model: 20, free: 31)
            let read = ModelNow(modelID: "local", displayName: "Local", doing: .reading, readPerSecond: 175)
            let write = ModelNow(modelID: "local", displayName: "Local", doing: .writing, writePerSecond: 12)
            let change = 2.0
            let ratio = try XCTUnwrap(read.diskSpeed) / XCTUnwrap(write.diskSpeed)
            return Clip(width: 250, height: 250, duration: 4) { seconds in
                let reading = seconds < change
                let time = reading ? seconds : change * ratio + seconds - change
                MemoryHole(share: share, size: 250, lineWidth: 5)
                    .modelFlow(reading ? read : write)
                    .environment(\.depthTime, Date(timeIntervalSinceReferenceDate: time))
            }
        case "press-1":
            let page = ConfirmationPage()
            page.show(UUID())
            let question = SurePrompt(Sure(title: "Merge into main?", action: "Merge", // words: draft
                facts: ["Harbor", "2 files, 13 additions and 4 deletions"],
                undo: "You can undo this merge.", reversible: true, destructive: false))
            return Clip(width: 560, height: 420, duration: 0.6, stills: [0, 0.075, 0.28]) { _ in
                VStack(spacing: 28) {
                    HStack(spacing: 10) {
                        StatusMark(kind: .ready, size: 14)
                        Text("Harbor").type(.macRow).foregroundStyle(HG.ink)
                        Spacer()
                        Text(Copy.Mark.ready).type(.macRow).foregroundStyle(HG.muted)
                    }
                    .padding(16)
                    .raisedCard()
                    SureSheet(prompt: question)
                }
                .padding(.horizontal, 24)
                .frame(maxHeight: .infinity)
                .background(HG.background)
                .environment(\.confirmationPage, page)
            }
        case "widgets-1":
            try WidgetSample.checkStills()
            return Clip(width: 232, height: 142, duration: 1, scale: 3, pace: .still) { _ in
                WidgetSample()
            }
        default:
            throw CaptureError("Unknown clip \(name). Add it to DepthClips.swift.")
        }
    }

    func testCapture() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let name = env["HG_CLIP_NAME"] else { return }
        try PictureBookTests.registerFonts()
        let shot = try clip(named: name)
        let folder = URL(fileURLWithPath: try XCTUnwrap(env["HG_CLIP_DIR"]))
        let base = folder.appendingPathComponent(name)
        if env["HG_CLIP_MODE"] == "cost" {
            let result = try await shot.measure()
            try result.write(to: base.appendingPathExtension("txt"), atomically: true, encoding: .utf8)
            return
        }
        let times = try (env["HG_CLIP_TIMES"] ?? "").split(separator: " ").map { value -> Double in
            guard let t = Double(value), (0...shot.duration).contains(t) else {
                throw CaptureError("Expected a still time from 0 to \(shot.duration) seconds.")
            }
            return t
        }
        for (index, time) in (times.isEmpty ? shot.stills : times).enumerated() {
            let image = try shot.image(at: time)
            let png = try XCTUnwrap(NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]))
            try png.write(to: folder.appendingPathComponent("\(name)-\(index + 1).png"), options: .atomic)
        }
        try await shot.movie(to: base.appendingPathExtension("mp4"))
    }
}

struct CaptureError: Error, CustomStringConvertible {
    let description: String
    init(_ reason: String) { description = reason }
}

@MainActor struct Clip {
    let width, height: Int
    let duration: Double
    let scale: Int
    let stills: [Double]
    let pace: BlackHolePace
    let layered: Bool
    private let view: (Double) -> AnyView

    init<Content: View>(width: Int, height: Int, duration: Double, scale: Int = 2,
                        stills: [Double]? = nil, pace: BlackHolePace = Depth.pace(.init(isWorking: true)),
                        layered: Bool = false,
                        @ViewBuilder view: @escaping (Double) -> Content) {
        self.width = width
        self.height = height
        self.duration = duration
        self.scale = scale
        self.stills = stills ?? [0, duration / 2, duration - 1 / 60]
        self.pace = pace
        self.layered = layered
        self.view = { AnyView(view($0)) }
    }

    var pixelsWide: Int { width * scale }
    var pixelsHigh: Int { height * scale }

    func image(at seconds: Double) throws -> CGImage {
        let body = view(seconds)
            .frame(width: CGFloat(width), height: CGFloat(height))
            .background(HG.background)
            .environment(\.depthTime, Date(timeIntervalSinceReferenceDate: seconds))
            .environment(\.displayScale, CGFloat(scale))
            .environment(\.colorScheme, .dark)
        if layered {
            let page = body.scaleEffect(CGFloat(scale)).frame(width: CGFloat(pixelsWide), height: CGFloat(pixelsHigh))
            let host = NSHostingView(rootView: page)
            host.appearance = NSAppearance(named: .darkAqua)
            host.frame = NSRect(x: 0, y: 0, width: pixelsWide, height: pixelsHigh)
            let rep = try PictureBookTests.snapshot(host, width: pixelsWide, height: pixelsHigh)
            return try XCTUnwrap(rep.cgImage)
        }
        let renderer = ImageRenderer(content: body.drawingGroup(opaque: true))
        renderer.scale = CGFloat(scale)
        let image = try XCTUnwrap(renderer.cgImage)
        guard image.width == pixelsWide, image.height == pixelsHigh else {
            throw CaptureError("The image is the wrong size.")
        }
        return image
    }

    /// ImageRenderer may defer its Metal work until the first read.
    func draw(at seconds: Double, into context: CGContext) throws {
        let image = try image(at: seconds)
        context.draw(image, in: CGRect(x: 0, y: 0, width: pixelsWide, height: pixelsHigh))
    }

    func bitmap(data: UnsafeMutableRawPointer? = nil, row: Int = 0) throws -> CGContext {
        try XCTUnwrap(CGContext(data: data, width: pixelsWide, height: pixelsHigh, bitsPerComponent: 8,
            bytesPerRow: row, space: CGColorSpace(name: CGColorSpace.sRGB)!,
            bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue))
    }

    private func movieBuffer(_ pool: CVPixelBufferPool, frame: Int) throws -> CVPixelBuffer {
        var new: CVPixelBuffer?
        CVPixelBufferPoolCreatePixelBuffer(nil, pool, &new)
        let buffer = try XCTUnwrap(new)
        CVPixelBufferLockBaseAddress(buffer, [])
        defer { CVPixelBufferUnlockBaseAddress(buffer, []) }
        let context = try bitmap(data: XCTUnwrap(CVPixelBufferGetBaseAddress(buffer)), row: CVPixelBufferGetBytesPerRow(buffer))
        try draw(at: Double(frame) / 60, into: context)
        return buffer
    }

    func movie(to url: URL) async throws {
        let scratch = url.deletingLastPathComponent().appendingPathComponent("\(UUID()).mp4")
        let writer = try AVAssetWriter(outputURL: scratch, fileType: .mp4)
        defer {
            if writer.status == .writing { writer.cancelWriting() }
            try? FileManager.default.removeItem(at: scratch)
        }
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: pixelsWide, AVVideoHeightKey: pixelsHigh,
            AVVideoCompressionPropertiesKey: [AVVideoExpectedSourceFrameRateKey: 60,
                                              AVVideoAverageBitRateKey: max(2_000_000, pixelsWide * pixelsHigh * 16)]
        ])
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
            kCVPixelBufferWidthKey as String: pixelsWide, kCVPixelBufferHeightKey as String: pixelsHigh
        ])
        guard writer.canAdd(input) else { throw CaptureError("No H.264 encoder.") }
        writer.add(input)
        guard writer.startWriting() else { throw writer.error ?? CaptureError("Cannot start recording.") }
        writer.startSession(atSourceTime: .zero)
        let pool = try XCTUnwrap(adaptor.pixelBufferPool)
        let count = Int((duration * 60).rounded())
        for frame in 0..<count {
            let limit = ContinuousClock.now + .seconds(5)
            while !input.isReadyForMoreMediaData {
                guard writer.status == .writing, ContinuousClock.now < limit else {
                    throw writer.error ?? CaptureError("The encoder stalled.")
                }
                try await Task.sleep(for: .milliseconds(2))
            }
            try autoreleasepool {
                let buffer = try movieBuffer(pool, frame: frame)
                guard adaptor.append(buffer, withPresentationTime: CMTime(value: Int64(frame), timescale: 60)) else {
                    throw writer.error ?? CaptureError("Cannot write frame \(frame).")
                }
            }
        }
        writer.endSession(atSourceTime: CMTime(value: Int64(count), timescale: 60))
        input.markAsFinished()
        await writer.finishWriting()
        guard writer.status == .completed else { throw writer.error ?? CaptureError("Cannot finish recording.") }
        let tracks = try await AVURLAsset(url: scratch).loadTracks(withMediaType: .video)
        let track = try XCTUnwrap(tracks.first)
        let (rate, range, formats) = try await track.load(.nominalFrameRate, .timeRange, .formatDescriptions)
        XCTAssertEqual(rate, 60, accuracy: 0.01)
        XCTAssertEqual(range.duration.seconds, Double(count) / 60, accuracy: 0.001)
        XCTAssertEqual(formats.first?.mediaSubType, .h264)
        try Data(contentsOf: scratch, options: .mappedIfSafe).write(to: url, options: .atomic)
    }
}
