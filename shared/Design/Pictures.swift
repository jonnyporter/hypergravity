import ImageIO
import SwiftUI
import UniformTypeIdentifiers

#if canImport(UIKit)
import UIKit

typealias PlatformImage = UIImage

extension PlatformImage {
    static func make(_ image: CGImage) -> PlatformImage { UIImage(cgImage: image) }
}

extension Image {
    init(platformImage: PlatformImage) { self.init(uiImage: platformImage) }
}

enum Clipboard {
    static func copy(_ text: String) { UIPasteboard.general.string = text }

    /// A key: it stays on this device and is gone after a minute.
    static func copySecret(_ text: String) {
        UIPasteboard.general.setItems([[UTType.utf8PlainText.identifier: text]], options: [.localOnly: true, .expirationDate: Date(timeIntervalSinceNow: 60)])
    }
}
#else
import AppKit

typealias PlatformImage = NSImage

extension PlatformImage {
    static func make(_ image: CGImage) -> PlatformImage {
        NSImage(cgImage: image, size: NSSize(width: image.width, height: image.height))
    }
}

extension Image {
    init(platformImage: PlatformImage) { self.init(nsImage: platformImage) }
}

enum Clipboard {
    static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    /// Where a key of ours is, and how often that clipboard had changed then.
    @MainActor private static var secret: (board: NSPasteboard, count: Int)?

    /// A key: apps that keep what was copied leave it out, it does not go to other devices, and it
    /// is taken back after a minute.
    @MainActor static func copySecret(_ text: String, to board: NSPasteboard = .general) {
        let item = NSPasteboardItem()
        item.setString(text, forType: .string)
        for mark in ["org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType"] { item.setString("", forType: .init(mark)) }
        board.prepareForNewContents(with: .currentHostOnly)
        board.writeObjects([item])
        let count = board.changeCount
        secret = (board, count)
        Task {
            try? await Task.sleep(for: .seconds(60))
            if secret?.count == count { takeBack() }
        }
    }

    /// Also when the app quits before the minute is over.
    @MainActor static func takeBack() {
        if let secret, secret.count == secret.board.changeCount { secret.board.clearContents() }
        secret = nil
    }
}
#endif

// MARK: - An attached picture

/// Decodes away from the main thread: a full-size photo as base64 is slow enough to drop
/// frames when it scrolls into view.
struct AttachedPicture: View {
    let dataURL: String
    var width: CGFloat = 72
    var height: CGFloat = 56

    @Environment(\.displayScale) private var displayScale
    @State private var image: PlatformImage?

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 10)
        ZStack {
            HG.code
            if let image {
                Image(platformImage: image)
                    .resizable()
                    .scaledToFill()
            }
        }
        .frame(width: width, height: height)
        .clipShape(shape)
        .overlay { shape.strokeBorder(HG.rule, lineWidth: 1) }
        .task(id: dataURL) {
            let decoded = await ImageEncodingHelper.decodeThumbnailOffMain(
                from: dataURL,
                maxPixelSize: Int(max(width, height) * displayScale * 1.4)
            )
            guard !Task.isCancelled else { return }
            image = decoded
        }
        .accessibilityLabel(Copy.Screen.labelAttachedImage)
    }
}

// MARK: - Encoding

enum ImageEncodingHelper {
    static let maxPixelEdge: Int = 1280
    private static let softJPEGByteBudget: Int = 600_000

    private static let thumbnailCache: NSCache<NSString, PlatformImage> = {
        let cache = NSCache<NSString, PlatformImage>()
        cache.countLimit = 64
        return cache
    }()

    /// Off-main-actor ImageIO downsampling guaranteeing `<= maxPixelSize` actual pixels
    /// without display-scale multiplication (H17).
    static func encodeJPEGDataURLOffMain(
        from data: Data,
        maxPixelSize: Int = maxPixelEdge,
        quality: CGFloat = 0.78
    ) async -> String? {
        await Task.detached(priority: .userInitiated) {
            encodeJPEGDataURL(from: data, maxPixelSize: maxPixelSize, quality: quality)
        }.value
    }

    static func encodeJPEGDataURL(
        from data: Data,
        maxPixelSize: Int = maxPixelEdge,
        quality: CGFloat = 0.78
    ) -> String? {
        guard let cgImage = downsampleCGImage(from: data, maxPixelSize: maxPixelSize) else {
            return nil
        }

        guard let initialJPEG = encodeJPEGData(from: cgImage, quality: quality) else {
            return nil
        }

        let finalJPEG: Data
        if initialJPEG.count > softJPEGByteBudget,
           let smallerJPEG = encodeJPEGData(from: cgImage, quality: 0.55) {
            finalJPEG = smallerJPEG
        } else {
            finalJPEG = initialJPEG
        }

        return "data:image/jpeg;base64,\(finalJPEG.base64EncodedString())"
    }

    static func decodeThumbnailOffMain(from dataURL: String, maxPixelSize: Int) async -> PlatformImage? {
        await Task.detached(priority: .userInitiated) {
            decodeThumbnail(from: dataURL, maxPixelSize: maxPixelSize)
        }.value
    }

    static func decodeThumbnail(from dataURL: String, maxPixelSize: Int = 288) -> PlatformImage? {
        let cacheKey = "\(maxPixelSize)::\(dataURL.hashValue)::\(dataURL.count)" as NSString
        if let cached = thumbnailCache.object(forKey: cacheKey) {
            return cached
        }
        guard let commaIdx = dataURL.firstIndex(of: ",") else { return nil }
        let base64Part = String(dataURL[dataURL.index(after: commaIdx)...])
        guard let data = Data(base64Encoded: base64Part, options: .ignoreUnknownCharacters) else {
            return nil
        }
        let image: PlatformImage?
        if let cgThumb = downsampleCGImage(from: data, maxPixelSize: maxPixelSize) {
            image = PlatformImage.make(cgThumb)
        } else {
            image = PlatformImage(data: data)
        }
        if let image {
            thumbnailCache.setObject(image, forKey: cacheKey)
        }
        return image
    }

    private static func downsampleCGImage(from data: Data, maxPixelSize: Int) -> CGImage? {
        let sourceOptions: [CFString: Any] = [
            kCGImageSourceShouldCache: false
        ]
        guard let source = CGImageSourceCreateWithData(data as CFData, sourceOptions as CFDictionary) else {
            return nil
        }
        let thumbOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: max(1, maxPixelSize)
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, thumbOptions as CFDictionary)
    }

    private static func encodeJPEGData(from cgImage: CGImage, quality: CGFloat) -> Data? {
        let mutableData = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(
            mutableData,
            UTType.jpeg.identifier as CFString,
            1,
            nil
        ) else {
            return nil
        }
        let properties: [CFString: Any] = [
            kCGImageDestinationLossyCompressionQuality: quality
        ]
        CGImageDestinationAddImage(destination, cgImage, properties as CFDictionary)
        guard CGImageDestinationFinalize(destination) else {
            return nil
        }
        return mutableData as Data
    }
}
