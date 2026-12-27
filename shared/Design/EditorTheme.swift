import SwiftUI
import UniformTypeIdentifiers

/// Read literal colours from one file. Includes, extensions and commands have no meaning here.
struct EditorTheme: Decodable, Sendable {
    private let colors: [String: String]
    static let limit = 2 * 1024 * 1024

    static func read(_ data: Data) throws -> Self {
        guard data.count <= limit else { throw CocoaError(.fileReadTooLarge) }
        let decoder = JSONDecoder()
        decoder.allowsJSON5 = true
        return try decoder.decode(Self.self, from: data)
    }

    static func load(_ url: URL) throws -> Self {
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        guard url.isFileURL, try url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
            throw CocoaError(.fileReadUnsupportedScheme)
        }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        return try read(handle.read(upToCount: limit + 1) ?? Data())
    }

    private func color(_ keys: String...) -> RGB? {
        for key in keys {
            guard let value = colors[key], value.first == "#" else { continue }
            var digits = String(value.dropFirst())
            if digits.count == 3 || digits.count == 4 { digits = digits.map { "\($0)\($0)" }.joined() }
            guard [6, 8].contains(digits.count), digits.allSatisfy(\.isHexDigit),
                  digits.count == 6 || digits.suffix(2) != "00",
                  let hex = UInt32(digits.prefix(6), radix: 16) else { continue }
            return RGB(hex)
        }
        return nil
    }

    func applying(to original: ColorSettings) throws -> ColorSettings {
        let accent = color("focusBorder", "button.background", "textLink.foreground", "activityBarBadge.background")
        let added = color("gitDecoration.addedResourceForeground", "editorGutter.addedBackground", "diffEditor.insertedTextBackground")
        let removed = color("gitDecoration.deletedResourceForeground", "editorGutter.deletedBackground", "diffEditor.removedTextBackground")
        let background = color("editor.background")
        guard accent != nil || added != nil || removed != nil || background != nil else {
            throw CocoaError(.fileReadCorruptFile)
        }
        var result = original
        if let accent {
            result.accent = .own
            result.ownAccent = accent
        }
        if added != nil || removed != nil {
            result.changedLines = .own
            result.ownAdded = added ?? original.ownAdded
            result.ownRemoved = removed ?? original.ownRemoved
        }
        if let background {
            result.editorBackground = background
            result.editorForeground = color("editor.foreground")
        }
        return result
    }
}

struct EditorThemeButton: View {
    let store: ColorStore
    @State private var choosing = false
    @State private var failed = false

    var body: some View {
        Button(Copy.List.importTheme) { choosing = true }
            .fileImporter(isPresented: $choosing, allowedContentTypes: [.json, .plainText]) { result in
                Task {
                    do {
                        let url = try result.get()
                        let theme = try await Task.detached { try EditorTheme.load(url) }.value
                        store.settings = try theme.applying(to: store.settings)
                        failed = false
                    } catch { failed = true }
                }
            }
        if failed { Text(Copy.List.invalidTheme).foregroundStyle(HG.bad) }
    }
}
