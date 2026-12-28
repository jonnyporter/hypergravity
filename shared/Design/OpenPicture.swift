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
        let files: [URL?] = pictures.enumerated().map { index, picture in
            guard let data = picture.bytes, let source = CGImageSourceCreateWithData(data as CFData, nil),
                  CGImageSourceGetCount(source) > 0, let kind = CGImageSourceGetType(source) as String?,
                  let ending = UTType(kind)?.preferredFilenameExtension
            else { return nil }
            let file = folder.appendingPathComponent("\(Copy.Screen.labelImage2) \(index + 1)").appendingPathExtension(ending)
            return (try? data.write(to: file, options: .atomic)) == nil ? nil : file
        }
        if files.allSatisfy({ $0 == nil }) { try? FileManager.default.removeItem(at: folder) }
        return files
    }

    /// Takes away the folder that `write` made for them.
    static func remove(_ files: [URL]) {
        guard let folder = files.first?.deletingLastPathComponent() else { return }
        try? FileManager.default.removeItem(at: folder)
    }
}

/// Keep the originals until the preview closes, including when its message goes away.
final class PicturePreview: Sendable {
    let files: [URL]
    let selected: URL

    init?(_ pictures: [PictureSource], index: Int, in place: URL = PictureFiles.place) {
        guard pictures.indices.contains(index) else { return nil }
        let made = PictureFiles.write(pictures, to: place)
        files = made.compactMap { $0 }
        guard let file = made[index] else {
            PictureFiles.remove(files)
            return nil
        }
        selected = file
    }

    deinit { PictureFiles.remove(files) }
}

/// Opens large when somebody taps it: to look closely, to share it, and to go through the others beside it.
struct OpenPicture<Small: View>: View {
    let all: [PictureSource]
    var index = 0
    @ViewBuilder let small: Small

    @State private var shown: URL?
    @State private var preview: PicturePreview?
    @State private var opening: Task<Void, Never>?
    @State private var failed = false

    var body: some View {
        Button(action: open) { small.contentShape(Rectangle()) }
            .buttonStyle(.plain)
            .overlay {
                if opening != nil { ProgressView().accessibilityLabel(Copy.Docs.loadingPreview) }
            }
            .quickLookPreview($shown, in: preview?.files ?? [])
            .onChange(of: shown) { _, now in
                if now == nil { preview = nil }
            }
            .onDisappear(perform: cancel)
            .onChange(of: all) { cancel() }
            .alert(Copy.Screen.labelCouldnTReadThisImage, isPresented: $failed) {}
            .accessibilityValue(all.count > 1 ? Copy.Screen.labelOf2("\(index + 1)", "\(all.count)") : "")
            .accessibilityHint(Copy.Screen.opensLarge)
    }

    private func cancel() {
        opening?.cancel()
        opening = nil
    }

    private func open() {
        guard opening == nil, shown == nil else { return }
        opening = Task {
            let made = await Task.detached(priority: .userInitiated) { [all, index] in
                PicturePreview(all, index: index)
            }.value
            guard !Task.isCancelled else { return }
            opening = nil
            guard let made else { failed = true; return }
            preview = made
            shown = made.selected
        }
    }
}

/// Opening or removing a second copy should act on that copy.
struct DraftPictures: View {
    @Binding var pictures: [String]
    var adding = false

    var body: some View {
        let all = pictures.map(PictureSource.dataURL)
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(Array(pictures.enumerated()), id: \.offset) { index, picture in
                    OpenPicture(all: all, index: index) {
                        #if os(macOS)
                        AttachedPicture(dataURL: picture, width: 76, height: 58)
                        #else
                        AttachedPicture(dataURL: picture, width: 84, height: 60)
                        #endif
                    }
                    .overlay(alignment: .topTrailing) {
                        Button { remove(picture, at: index) } label: {
                            RemoveMark()
                                #if os(iOS)
                                .frame(width: 44, height: 44, alignment: .topTrailing)
                                .contentShape(Rectangle())
                                #endif
                        }
                        .buttonStyle(.plain)
                        .offset(x: 6, y: -6)
                        .accessibilityLabel(Copy.Screen.labelRemoveImage2("\(index + 1)"))
                    }
                }
                if adding {
                    StatusMark(kind: .working, size: 18).frame(width: 72, height: 56).accessibilityLabel(Copy.Box.addingPicture)
                }
            }
            .padding([.top, .trailing], 6)
        }
        .scrollIndicators(.hidden)
    }

    func remove(_ picture: String, at index: Int) {
        guard pictures.indices.contains(index), pictures[index] == picture else { return }
        pictures.remove(at: index)
    }
}

/// The pictures of a message: one alone is large enough to see what it shows, several stand in rows.
struct MessagePictures: View {
    let pictures: [String]
    var maxWidth: CGFloat = 330

    var body: some View {
        let all = pictures.map(PictureSource.dataURL)
        if pictures.count == 1 {
            let size = PictureShape.fitting(PictureShape.size(of: pictures[0]), width: min(maxWidth, 260), height: 300)
            OpenPicture(all: all) {
                AttachedPicture(dataURL: pictures[0], width: size.width, height: size.height, style: .whole)
            }
        } else {
            // Four stand as a square, so that none is left over in a row of its own.
            let columns = [2, 4].contains(pictures.count) ? 2 : 3
            let side: CGFloat = columns == 2 ? 132 : 104
            Grid(horizontalSpacing: 8, verticalSpacing: 8) {
                ForEach(Array(stride(from: 0, to: pictures.count, by: columns)), id: \.self) { start in
                    GridRow {
                        let end = min(start + columns, pictures.count)
                        ForEach((end - columns)..<end, id: \.self) { index in
                            if index < start {
                                Color.clear.gridCellUnsizedAxes([.horizontal, .vertical])
                            } else {
                                OpenPicture(all: all, index: index) {
                                    AttachedPicture(dataURL: pictures[index], width: side, height: side, style: .square)
                                }
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: min(maxWidth, (side + 8) * CGFloat(columns) - 8), alignment: .trailing)
        }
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
