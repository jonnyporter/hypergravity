import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
@testable import Shared

/// Noise is the worst a picture can be for JPEG.
@Test func twentyPicturesFitIntoOneMessage() throws {
    let side = 1600
    var random = SystemRandomNumberGenerator()
    let pixels = (0..<side * side * 4).map { _ in UInt8.random(in: 0...255, using: &random) }
    let provider = try #require(CGDataProvider(data: Data(pixels) as CFData))
    let image = try #require(CGImage(width: side, height: side, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: side * 4,
                                     space: CGColorSpaceCreateDeviceRGB(),
                                     bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue),
                                     provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent))
    let png = NSMutableData()
    let out = try #require(CGImageDestinationCreateWithData(png, UTType.png.identifier as CFString, 1, nil))
    CGImageDestinationAddImage(out, image, nil)
    #expect(CGImageDestinationFinalize(out))
    let sent = try #require(ImageEncodingHelper.encodeJPEGDataURL(from: png as Data))
    let all = Array(repeating: sent, count: ImageEncodingHelper.mostPictures)
    _ = try SessionSocket.encodeValidatedEvent(
        .sendMessage(content: "Look", images: all, attachments: [], pins: [], audio: nil))
}
