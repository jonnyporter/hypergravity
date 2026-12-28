import Foundation
import VideoToolbox
import os

/// One decoder per viewing. A change of resolution starts a new sequence.
final class ScreenDecoder {
    enum Problem: Error { case invalid }

    private var session: VTDecompressionSession?
    private var format: CMFormatDescription?
    private var parameters: [Data] = []

    deinit {
        if let session { VTDecompressionSessionInvalidate(session) }
    }

    func picture(_ packet: Data) throws -> CGImage {
        guard packet.count <= 4 * 1024 * 1024, let codec = packet.first, codec == 1 || codec == 2 else { throw Problem.invalid }
        var rest = packet.dropFirst()
        var sets: [Data] = []
        for _ in 0..<(codec == 1 ? 2 : 3) {
            let length = rest.prefix(4).reduce(0) { $0 << 8 | Int($1) }
            guard length > 0, length <= 65536, rest.count > 4 + length else { throw Problem.invalid }
            rest = rest.dropFirst(4)
            sets.append(Data(rest.prefix(length)))
            rest = rest.dropFirst(length)
        }
        if sets != parameters {
            let next = try codec == 1 ? CMFormatDescription(h264ParameterSets: sets) : CMFormatDescription(hevcParameterSets: sets)
            guard (1...1920).contains(next.dimensions.width), (1...1920).contains(next.dimensions.height) else { throw Problem.invalid }
            if let session { VTDecompressionSessionInvalidate(session) }
            session = nil
            guard VTDecompressionSessionCreate(allocator: nil, formatDescription: next, decoderSpecification: nil,
                                               imageBufferAttributes: nil, outputCallback: nil, decompressionSessionOut: &session) == noErr
            else { throw Problem.invalid }
            parameters = sets
            format = next
        }
        var buffer: CMBlockBuffer?
        guard let session, let format, rest.count >= 5,
              CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: rest.count, blockAllocator: nil,
                                                 customBlockSource: nil, offsetToData: 0, dataLength: rest.count,
                                                 flags: 0, blockBufferOut: &buffer) == noErr, let buffer else { throw Problem.invalid }
        try rest.withUnsafeBytes { bytes in
            guard let base = bytes.baseAddress,
                  CMBlockBufferReplaceDataBytes(with: base, blockBuffer: buffer, offsetIntoDestination: 0,
                                                dataLength: rest.count) == noErr else { throw Problem.invalid }
        }
        let sample = try CMSampleBuffer(dataBuffer: buffer, formatDescription: format, numSamples: 1,
                                        sampleTimings: [], sampleSizes: [rest.count])
        let output = OSAllocatedUnfairLock<CGImage?>(initialState: nil)
        let code = VTDecompressionSessionDecodeFrame(session, sampleBuffer: sample, flags: [], infoFlagsOut: nil) {
            status, _, pixels, _, _ in
            var image: CGImage?
            if status == noErr, let pixels, VTCreateCGImageFromCVPixelBuffer(pixels, options: nil, imageOut: &image) == noErr {
                output.withLock { [image] in $0 = image }
            }
        }
        guard code == noErr, let picture = output.withLock({ $0 }) else { throw Problem.invalid }
        return picture
    }
}
