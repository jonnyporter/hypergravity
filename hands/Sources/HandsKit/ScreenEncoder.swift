import Foundation
import VideoToolbox
import os

struct ScreenQuality: Equatable {
    let edge: Int
    let fps: Int
    let rate: Int

    static let levels = [Self(edge: 1920, fps: 30, rate: 4_000_000), Self(edge: 1280, fps: 18, rate: 1_500_000),
                         Self(edge: 800, fps: 9, rate: 480_000)]

    func size(_ width: Int, _ height: Int) -> (Int, Int) {
        let scale = min(1, Double(edge) / Double(max(1, width, height)))
        return (max(2, Int(Double(width) * scale) & ~1), max(2, Int(Double(height) * scale) & ~1))
    }
}

enum ScreenFailure: String, Error {
    case locked, permission, secure, invalid, unavailable, stopped, away, hour
}

/// Only encode a frame once the phone has decoded its predecessor. Never drop a reference frame.
final class ScreenEncoder {
    private let session: VTCompressionSession
    private let hevc: Bool

    init(width: Int, height: Int, quality: ScreenQuality, preferHEVC: Bool) throws {
        var encoder: VTCompressionSession?
        func make(_ type: CMVideoCodecType) -> Bool {
            VTCompressionSessionCreate(allocator: nil, width: Int32(width), height: Int32(height), codecType: type,
                                       encoderSpecification: nil, imageBufferAttributes: nil, compressedDataAllocator: nil,
                                       outputCallback: nil, refcon: nil, compressionSessionOut: &encoder) == noErr
        }
        hevc = preferHEVC && make(kCMVideoCodecType_HEVC)
        guard hevc || make(kCMVideoCodecType_H264), let encoder else { throw ScreenFailure.unavailable }
        session = encoder
        let settings: [CFString: Any] = [
            kVTCompressionPropertyKey_RealTime: true,
            kVTCompressionPropertyKey_AllowFrameReordering: false,
            kVTCompressionPropertyKey_ExpectedFrameRate: quality.fps,
            kVTCompressionPropertyKey_AverageBitRate: quality.rate,
            kVTCompressionPropertyKey_MaxKeyFrameInterval: quality.fps * 4,
        ]
        guard VTSessionSetProperties(encoder, propertyDictionary: settings as CFDictionary) == noErr,
              VTCompressionSessionPrepareToEncodeFrames(encoder) == noErr else { throw ScreenFailure.unavailable }
    }

    deinit { VTCompressionSessionInvalidate(session) }

    func encode(_ pixels: CVPixelBuffer, at time: CMTime) throws -> Data {
        let output = OSAllocatedUnfairLock<Data?>(initialState: nil)
        let hevc = hevc
        let code = VTCompressionSessionEncodeFrame(session, imageBuffer: pixels, presentationTimeStamp: time,
                                                   duration: .invalid, frameProperties: nil, infoFlagsOut: nil) { status, _, sample in
            guard status == noErr, let format = sample?.formatDescription, format.nalUnitHeaderLength == 4,
                  format.parameterSets.count == (hevc ? 3 : 2), let data = try? sample?.dataBuffer?.dataBytes() else { return }
            var packet = Data([hevc ? 2 : 1])
            for parameter in format.parameterSets {
                withUnsafeBytes(of: UInt32(parameter.count).bigEndian) { packet.append(contentsOf: $0) }
                packet.append(parameter)
            }
            packet.append(data)
            output.withLock { [packet] in $0 = packet }
        }
        guard code == noErr, VTCompressionSessionCompleteFrames(session, untilPresentationTimeStamp: .invalid) == noErr,
              let data = output.withLock({ $0 }) else { throw ScreenFailure.unavailable }
        return data
    }
}
