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
    enum Style { case attachment, square, whole }
    let dataURL: String
    var width: CGFloat = 72
    var height: CGFloat = 56
    var style: Style = .attachment

    @Environment(\.displayScale) private var displayScale
    @State private var image: PlatformImage?
    @State private var failed = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: style == .whole ? 14 : 10)
        Group {
            if style == .square { HG.code.aspectRatio(1, contentMode: .fit).frame(maxWidth: width) }
            else { HG.code.frame(width: width, height: height) }
        }
        .overlay {
            if let image {
                Image(platformImage: image).resizable().aspectRatio(contentMode: style == .whole ? .fit : .fill)
            } else if failed {
                ViewThatFits(in: .vertical) {
                    Text(Copy.Screen.labelCouldnTReadThisImage).type(.label).multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true).padding(6)
                    IconView(.picture, size: 20, color: HG.muted)
                }
            } else {
                ProgressView().controlSize(.small)
            }
        }
        .clipShape(shape)
        .overlay { shape.strokeBorder(HG.rule, lineWidth: 1) }
        .task(id: dataURL) {
            image = nil
            failed = false
            let edge = max(width, height) * displayScale * (style == .whole ? 1 : 1.4)
            let decoded = await ImageEncodingHelper.decodeThumbnailOffMain(from: dataURL, maxPixelSize: Int(edge))
            guard !Task.isCancelled else { return }
            image = decoded
            failed = decoded == nil
        }
        .accessibilityLabel(failed ? Copy.Screen.labelCouldnTReadThisImage : Copy.Screen.labelAttachedImage)
    }
}

// MARK: - Encoding

enum ImageEncodingHelper {
    static let maxPixelEdge: Int = 1280
    /// How many pictures one message takes, on the Mac and on the iPhone.
    static let mostPictures = 20
    /// So many of them still fit into one message of 12 MB.
    static let jpegByteBudget = 420_000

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
        // Lower the quality first, then the size, until it is within its share of a message.
        var finalJPEG = Data()
        for (edge, quality) in [(maxPixelSize, quality), (maxPixelSize, 0.55), (960, 0.5), (720, 0.45), (480, 0.4)] {
            guard let cgImage = downsampleCGImage(from: data, maxPixelSize: min(edge, maxPixelSize)),
                  let jpeg = encodeJPEGData(from: cgImage, quality: quality) else { return nil }
            finalJPEG = jpeg
            if jpeg.count <= jpegByteBudget { break }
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

extension ImageEncodingHelper {
    static func projectThumbnail(_ data: Data) -> CGImage? {
        guard data.count <= 262144,
              let source = CGImageSourceCreateWithData(data as CFData, nil),
              let type = CGImageSourceGetType(source) as String?,
              [UTType.png.identifier, UTType.jpeg.identifier, UTType.ico.identifier].contains(type),
              (1...32).contains(CGImageSourceGetCount(source)),
              let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = info[kCGImagePropertyPixelWidth] as? Int, (1...2048).contains(width),
              let height = info[kCGImagePropertyPixelHeight] as? Int, (1...2048).contains(height)
        else { return nil }
        return downsampleCGImage(from: data, maxPixelSize: 96)
    }
}

struct ProjectIcon: View {
    let path: String
    let name: String
    let client: APIClient?
    var editable = false
    @State private var image: CGImage?
    @State private var choosing = false
    @State private var removing = false
    @State private var problem: String?
    @State private var revision = 0
    private static let changed = Notification.Name("ProjectPictureChanged")

    var body: some View {
        Group {
            if editable {
                Menu {
                    Button(Copy.Project.chooseIcon, sign: .picture) { choosing = true }
                    if image != nil {
                        Button(Copy.Project.removeIcon, sign: .trash, role: .destructive) { removing = true }
                    }
                } label: { mark.menuName(Copy.Project.chooseIcon) }
                #if os(macOS)
                .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
                #endif
                .fixedSize()
                .disabled(client == nil)
            } else { mark.accessibilityHidden(true) }
        }
        .task(id: path + String(revision)) {
            image = nil
            guard let client else { return }
            let reply: [String: String]? = try? await client.send(method: "GET", path: "/api/project/icon",
                queryItems: [URLQueryItem(name: "path", value: path)], timeout: 8)
            guard let raw = reply?["image"], raw.utf8.count <= 350000,
                  let comma = raw.firstIndex(of: ","), let data = Data(base64Encoded: String(raw[raw.index(after: comma)...])) else { return }
            let result = await Task.detached { ImageEncodingHelper.projectThumbnail(data) }.value
            if !Task.isCancelled { image = result }
        }
        .onReceive(NotificationCenter.default.publisher(for: Self.changed)) { note in
            if note.object as? String == path { revision += 1 }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.png, .jpeg]) { result in
            do {
                let url = try result.get()
                let access = url.startAccessingSecurityScopedResource()
                defer { if access { url.stopAccessingSecurityScopedResource() } }
                let file = try FileHandle(forReadingFrom: url)
                defer { try? file.close() }
                guard let data = try file.read(upToCount: 262145), ImageEncodingHelper.projectThumbnail(data) != nil
                else { problem = Copy.Project.badIcon; return }
                save(data.base64EncodedString())
            } catch { problem = error.localizedDescription }
        }
        .confirmationDialog(Copy.Project.removeIcon, isPresented: $removing) {
            Button(Copy.Project.removeIcon, role: .destructive) { save("") }
        }
        .alert(problem ?? "", isPresented: Binding(get: { problem != nil }, set: { _ in problem = nil })) {}
    }

    private var mark: some View {
        ZStack {
            if let image { Image(decorative: image, scale: 1).resizable().scaledToFit() }
            else { Text(verbatim: String(name.prefix(1)).uppercased()).foregroundStyle(HG.muted) }
        }
        .frame(width: editable ? 26 : 20, height: editable ? 26 : 20)
        .background(HG.code).clipShape(RoundedRectangle(cornerRadius: 5))
    }

    private func save(_ encoded: String) {
        guard let client else { return }
        Task {
            do {
                let _: [String: String] = try await client.send(method: "POST", path: "/api/project/icon",
                    queryItems: [URLQueryItem(name: "path", value: path)], body: ["image": encoded])
                NotificationCenter.default.post(name: Self.changed, object: path)
            } catch { problem = error.localizedDescription }
        }
    }
}
