import SwiftUI
import UniformTypeIdentifiers

/// The box at the bottom of a conversation and on the first screen: text, pictures, a line of
/// quiet choices and what can be done.
struct MessageBox<Choices: View, Actions: View>: View {
    let prompt: String
    @Binding var text: String
    @Binding var pictures: [String]
    /// File names are written relative to it.
    var folder: String?
    /// Only some models can look at pictures.
    var seesPictures = true
    var focusRequest = 0
    let onSend: () -> Void
    @ViewBuilder let choices: Choices
    @ViewBuilder let actions: Actions

    @State private var height: CGFloat = 20
    @State private var isTarget = false
    @State private var problem: String?

    static var mostPictures: Int { 6 }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !pictures.isEmpty { pictureRow.padding(.bottom, 12) }
            MessageField(
                text: $text,
                height: $height,
                label: prompt,
                focusRequest: focusRequest,
                onSend: onSend,
                onPictures: { add($0) },
                onFiles: { add(files: $0) }
            )
            .frame(height: height)
            .overlay(alignment: .topLeading) {
                if text.isEmpty {
                    Text(prompt)
                        .type(.macBody)
                        .foregroundStyle(HG.dim)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
            }
            if let note {
                Text(note).type(.macNote).foregroundStyle(HG.muted).padding(.top, 8)
            }
            HStack(spacing: 18) {
                choices
                Spacer(minLength: 0)
                HStack(spacing: 10) { actions }.fixedSize()
            }
            .padding(.top, 12)
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
        .padding(.bottom, 10)
        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
        .overlay {
            if isTarget { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.accent, lineWidth: 1.5) }
        }
        .onDrop(of: [.fileURL, .image], isTargeted: $isTarget) { drop($0) }
        .onChange(of: pictures) { _, _ in problem = nil }
    }

    private var note: String? {
        if let problem { return problem }
        return !pictures.isEmpty && !seesPictures ? "This model can't see pictures. Choose another one for them." : nil
    }

    private var pictureRow: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(Array(pictures.enumerated()), id: \.element) { index, picture in
                    AttachedPicture(dataURL: picture, width: 76, height: 58)
                        .overlay(alignment: .topTrailing) {
                            Button { pictures.remove(at: index) } label: {
                                Path { path in
                                    path.move(to: .zero)
                                    path.addLine(to: CGPoint(x: 7, y: 7))
                                    path.move(to: CGPoint(x: 7, y: 0))
                                    path.addLine(to: CGPoint(x: 0, y: 7))
                                }
                                .stroke(HG.ink, lineWidth: 1.5)
                                .frame(width: 7, height: 7)
                                .frame(width: 20, height: 20)
                                .background { Circle().fill(HG.background) }
                                .overlay { Circle().strokeBorder(HG.dim, lineWidth: 1) }
                            }
                            .buttonStyle(.row)
                            .offset(x: 6, y: -6)
                            .accessibilityLabel("Remove picture \(index + 1)")
                        }
                }
            }
            .padding(.top, 6)
            .padding(.trailing, 8)
        }
        .scrollIndicators(.hidden)
    }

    // MARK: - Pictures and files

    private func add(_ data: [Data]) {
        Task {
            for picture in data {
                guard pictures.count < Self.mostPictures else {
                    problem = "Up to \(Self.mostPictures) pictures go into one message."
                    return
                }
                guard let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: picture) else {
                    problem = "This picture could not be read."
                    continue
                }
                if !pictures.contains(encoded) { pictures.append(encoded) }
            }
        }
    }

    /// Pictures are attached. Of anything else the path goes into the text.
    private func add(files: [URL]) {
        var names: [String] = []
        for file in files {
            if UTType(filenameExtension: file.pathExtension)?.conforms(to: .image) == true, let data = try? Data(contentsOf: file) {
                add([data])
            } else {
                names.append(DroppedFiles.name(file.path, in: folder))
            }
        }
        guard !names.isEmpty else { return }
        let space = text.isEmpty || text.last?.isWhitespace == true ? "" : " "
        text += space + names.joined(separator: " ") + " "
    }

    private func drop(_ providers: [NSItemProvider]) -> Bool {
        DroppedFiles.read(providers) { files, pictures in
            add(files: files)
            add(pictures)
        }
        return !providers.isEmpty
    }
}

enum DroppedFiles {
    /// Relative to the session's folder where it lies inside, in quotes where it has spaces.
    static func name(_ path: String, in folder: String?) -> String {
        var name = path
        if let folder {
            let root = folder.hasSuffix("/") ? folder : folder + "/"
            if path == folder { name = "." } else if path.hasPrefix(root) { name = String(path.dropFirst(root.count)) }
        }
        return name.contains(where: \.isWhitespace) ? "\"\(name)\"" : name
    }

    static func isFolder(_ url: URL) -> Bool {
        var isFolder: ObjCBool = false
        return FileManager.default.fileExists(atPath: url.path, isDirectory: &isFolder) && isFolder.boolValue
    }

    /// Files as they lie on the disk, and pictures that come from an app without a file.
    static func read(_ providers: [NSItemProvider], then: @escaping @MainActor ([URL], [Data]) -> Void) {
        Task {
            var files: [URL] = []
            var pictures: [Data] = []
            for provider in providers {
                if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    if let url = await url(provider) { files.append(url) }
                } else if let data = await picture(provider) {
                    pictures.append(data)
                }
            }
            await then(files, pictures)
        }
    }

    private static func url(_ provider: NSItemProvider) async -> URL? {
        await withCheckedContinuation { continuation in
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                continuation.resume(returning: url?.isFileURL == true ? url?.standardizedFileURL : nil)
            }
        }
    }

    private static func picture(_ provider: NSItemProvider) async -> Data? {
        await withCheckedContinuation { continuation in
            _ = provider.loadDataRepresentation(for: .image) { data, _ in continuation.resume(returning: data) }
        }
    }
}
