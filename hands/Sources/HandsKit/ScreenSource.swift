import AppKit
@preconcurrency import ScreenCaptureKit
import os

@MainActor protocol ScreenSource: AnyObject {
    var captureFailure: ScreenFailure? { get }
    func start() async throws
    func next(level: Int) async throws -> Data?
    func stop()
}

/// Only the newest changed surface can wait for the decoder on the phone.
struct Latest<Value> {
    private var pending: Value?
    private(set) var failure: ScreenFailure?

    mutating func put(_ value: Value) {
        if failure == nil { pending = value }
    }

    mutating func fail(_ reason: ScreenFailure) {
        pending = nil
        failure = reason
    }

    mutating func take() throws -> Value? {
        if let failure { throw failure }
        defer { pending = nil }
        return pending
    }
}

private final class Surfaces: NSObject, SCStreamOutput, SCStreamDelegate, Sendable {
    let latest = OSAllocatedUnfairLock(uncheckedState: Latest<CMSampleBuffer>())

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        latest.withLockUnchecked { $0.fail(.permission) }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid,
              let info = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = info.first?[.status] as? Int, let status = SCFrameStatus(rawValue: raw) else { return }
        switch status {
        case .idle: return
        case .started, .complete:
            guard sample.imageBuffer != nil else { return }
            guard MacCheck.isLocked == false else {
                latest.withLockUnchecked { $0.fail(.locked) }
                return
            }
            latest.withLockUnchecked { $0.put(sample) }
        default:
            latest.withLockUnchecked { $0.fail(.locked) }
        }
    }
}

@MainActor final class DisplaySource: ScreenSource {
    var captureFailure: ScreenFailure? { surfaces.latest.withLockUnchecked { $0.failure } }

    private let display = CGMainDisplayID()
    private let surfaces = Surfaces()
    private var stream: SCStream?
    private var encoder: ScreenEncoder?
    private let hevc: Bool
    private var quality = ScreenQuality.levels[0]
    private var size = (0, 0)
    private var stopped = false

    init(hevc: Bool) { self.hevc = hevc }

    private func settings(_ quality: ScreenQuality) -> SCStreamConfiguration {
        let bounds = CGDisplayBounds(display)
        let dimensions = quality.size(Int(bounds.width), Int(bounds.height))
        let settings = SCStreamConfiguration()
        settings.width = dimensions.0
        settings.height = dimensions.1
        settings.minimumFrameInterval = CMTime(value: 1, timescale: Int32(quality.fps))
        settings.queueDepth = 3
        settings.showsCursor = true
        settings.capturesAudio = false
        settings.pixelFormat = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
        return settings
    }

    func start() async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        guard !stopped, MacCheck.isLocked == false, let main = content.displays.first(where: { $0.displayID == display })
        else { throw ScreenFailure.locked }
        let exclude = content.applications.filter { $0.bundleIdentifier == "com.apple.loginwindow" }
        let filter = SCContentFilter(display: main, excludingApplications: exclude, exceptingWindows: [])
        let capture = SCStream(filter: filter, configuration: settings(quality), delegate: surfaces)
        try capture.addStreamOutput(surfaces, type: .screen, sampleHandlerQueue: DispatchQueue(label: "screen.changed"))
        stream = capture
        try await capture.startCapture()
        if stopped { try? await capture.stopCapture() }
    }

    func next(level: Int) async throws -> Data? {
        guard let stream, !stopped, ScreenQuality.levels.indices.contains(level) else { throw ScreenFailure.invalid }
        let next = ScreenQuality.levels[level]
        if next != quality {
            try await stream.updateConfiguration(settings(next))
            quality = next
            encoder = nil
        }
        let until = ContinuousClock.now + .seconds(2)
        while !stopped {
            if let sample = try surfaces.latest.withLockUnchecked({ try $0.take() }), let pixels = sample.imageBuffer {
                let dimensions = (CVPixelBufferGetWidth(pixels), CVPixelBufferGetHeight(pixels))
                if encoder == nil || size != dimensions {
                    size = dimensions
                    encoder = try ScreenEncoder(width: size.0, height: size.1, quality: quality, preferHEVC: hevc)
                }
                return try encoder?.encode(pixels, at: sample.presentationTimeStamp)
            }
            if ContinuousClock.now >= until { return nil }
            try await Task.sleep(for: .milliseconds(8))
        }
        throw ScreenFailure.stopped
    }

    func stop() {
        stopped = true
        if let stream { stream.stopCapture(completionHandler: nil) }
        stream = nil
        encoder = nil
        surfaces.latest.withLockUnchecked { $0.fail(.stopped) }
    }
}
