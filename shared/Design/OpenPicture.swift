import ImageIO
import QuickLook
import SwiftUI
import UniformTypeIdentifiers

/// One picture of a message or an answer, as it came.
enum PictureSource: Hashable, Sendable {
    case dataURL(String)
    case data(Data)

    var bytes: Data? {
        switch self {
        case let .data(data): return data
        case let .dataURL(text):
            guard let comma = text.firstIndex(of: ",") else { return nil }
            return Data(base64Encoded: String(text[text.index(after: comma)...]), options: .ignoreUnknownCharacters)
        }
    }
}

/// The large view of macOS and iOS shows files, so the pictures become files for as long as it is open.
enum PictureFiles {
    static let place = FileManager.default.temporaryDirectory.appendingPathComponent("hypergravity-pictures", isDirectory: true)

    /// Nothing at a place whose picture can't be read.
    static func write(_ pictures: [PictureSource], to place: URL = place) -> [URL?] {
        let folder = place.appendingPathComponent(UUID().uuidString, isDirectory: true)
        guard (try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)) != nil else {
            return pictures.map { _ in nil }
        }
        return pictures.enumerated().map { index, picture in
            guard let data = picture.bytes, let source = CGImageSourceCreateWithData(data as CFData, nil),
                  let kind = CGImageSourceGetType(source) as String?, let ending = UTType(kind)?.preferredFilenameExtension
            else { return nil }
            let file = folder.appendingPathComponent("\(Copy.Screen.labelImage2) \(index + 1)").appendingPathExtension(ending)
            return (try? data.write(to: file, options: .atomic)) == nil ? nil : file
        }
    }

    /// Takes away the folder that `write` made for them.
    static func remove(_ files: [URL]) {
        guard let folder = files.first?.deletingLastPathComponent() else { return }
        try? FileManager.default.removeItem(at: folder)
    }
}

/// Opens large when somebody taps it: to look closely, to share it, and to go through the others beside it.
struct OpenPicture<Small: View>: View {
    let all: [PictureSource]
    var index = 0
    @ViewBuilder let small: Small

    @State private var shown: URL?
    @State private var files: [URL] = []
    @State private var isOpening = false

    var body: some View {
        Button(action: open) { small.contentShape(Rectangle()) }
            .buttonStyle(.plain)
            .overlay {
                if isOpening { ProgressView().accessibilityLabel(Copy.Docs.loadingPreview) }
            }
            .quickLookPreview($shown, in: files)
            .onChange(of: shown) { before, now in
                guard before != nil, now == nil else { return }
                PictureFiles.remove(files)
                files = []
            }
            .accessibilityHint(Copy.Screen.opensLarge)
    }

    private func open() {
        guard !isOpening, shown == nil else { return }
        isOpening = true
        Task {
            let all = all
            let made = await Task.detached(priority: .userInitiated) { PictureFiles.write(all) }.value
            isOpening = false
            files = made.compactMap { $0 }
            // One that can't be read has no large view, and the others have.
            shown = made.indices.contains(index) ? made[index] : nil
            if shown == nil { PictureFiles.remove(files) }
        }
    }
}

/// The pictures of a message: one alone is large enough to see what it shows, several stand in rows.
struct MessagePictures: View {
    let pictures: [String]
    var maxWidth: CGFloat = 330

    var body: some View {
        let all = pictures.map(PictureSource.dataURL)
        if pictures.count == 1 {
            OpenPicture(all: all) { WholePicture(dataURL: pictures[0], maxWidth: min(maxWidth, 260), maxHeight: 300) }
        } else {
            // Four stand as a square, so that none is left over in a row of its own.
            let columns = [2, 4].contains(pictures.count) ? 2 : 3
            let side = min((maxWidth - 8 * CGFloat(columns - 1)) / CGFloat(columns), columns == 2 ? 132 : 104)
            VStack(alignment: .trailing, spacing: 8) {
                ForEach(Array(stride(from: 0, to: pictures.count, by: columns)), id: \.self) { start in
                    HStack(spacing: 8) {
                        ForEach(start..<min(start + columns, pictures.count), id: \.self) { index in
                            OpenPicture(all: all, index: index) { AttachedPicture(dataURL: pictures[index], width: side, height: side) }
                        }
                    }
                }
            }
        }
    }
}

/// A whole picture in its own shape, never cut off.
private struct WholePicture: View {
    let dataURL: String
    let maxWidth: CGFloat
    let maxHeight: CGFloat

    @Environment(\.displayScale) private var displayScale
    @State private var image: PlatformImage?

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 14)
        // Its size is known before it is drawn, so the conversation doesn't jump.
        let size = PictureShape.fitting(PictureShape.size(of: dataURL), width: maxWidth, height: maxHeight)
        ZStack {
            HG.code
            if let image { Image(platformImage: image).resizable().scaledToFit() }
        }
        .frame(width: size.width, height: size.height)
        .clipShape(shape)
        .overlay { shape.strokeBorder(HG.rule, lineWidth: 1) }
        .task(id: dataURL) {
            let most = Int(max(size.width, size.height) * displayScale)
            let decoded = await ImageEncodingHelper.decodeThumbnailOffMain(from: dataURL, maxPixelSize: most)
            if !Task.isCancelled { image = decoded }
        }
        .accessibilityLabel(Copy.Screen.labelAttachedImage)
    }
}

enum PictureShape {
    private static let known: NSCache<NSString, NSValue> = {
        let cache = NSCache<NSString, NSValue>()
        cache.countLimit = 256
        return cache
    }()

    /// How large the picture is, read from its beginning only. As people see it, also when a camera was held upright.
    static func size(of dataURL: String) -> CGSize? {
        let key = "\(dataURL.hashValue)::\(dataURL.utf8.count)" as NSString
        #if os(macOS)
        if let found = known.object(forKey: key)?.sizeValue { return found }
        #else
        if let found = known.object(forKey: key)?.cgSizeValue { return found }
        #endif
        guard let data = PictureSource.dataURL(dataURL).bytes, let source = CGImageSourceCreateWithData(data as CFData, nil),
              let facts = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = facts[kCGImagePropertyPixelWidth] as? CGFloat, let height = facts[kCGImagePropertyPixelHeight] as? CGFloat,
              width > 0, height > 0
        else { return nil }
        let isTurned = (facts[kCGImagePropertyOrientation] as? Int).map { $0 >= 5 } ?? false
        let size = isTurned ? CGSize(width: height, height: width) : CGSize(width: width, height: height)
        #if os(macOS)
        known.setObject(NSValue(size: size), forKey: key)
        #else
        known.setObject(NSValue(cgSize: size), forKey: key)
        #endif
        return size
    }

    /// As large as it may be in its own shape. A strip stays high enough for a finger, and is then not filled.
    static func fitting(_ size: CGSize?, width: CGFloat, height: CGFloat) -> CGSize {
        guard let size, size.width > 0, size.height > 0 else { return CGSize(width: width, height: width * 0.75) }
        let scale = min(width / size.width, height / size.height)
        return CGSize(width: max(size.width * scale, 44).rounded(), height: max(size.height * scale, 44).rounded())
    }
}
