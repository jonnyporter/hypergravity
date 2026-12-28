import Foundation
import SwiftUI

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// Optional loader wired by Mac and iPhone screens to read workspace images via `/api/files/raw`.
typealias InlineImageLoader = @Sendable (_ relativePath: String) async throws -> Data

enum WorkspaceImages {
    struct TooLarge: Error {}

    /// Reads a picture of a session's folder through the helper, and never more than a picture may have.
    static func loader(_ service: any FilesService, sessionID: String) -> InlineImageLoader {
        { path in
            let limit = InlineImageSource.maxRasterBytes
            let range = try await service.rawRange(FileKey(place: .session(sessionID), path: path), start: 0, length: limit)
            guard range.data.count <= limit, (range.totalSize ?? Int64(range.data.count)) <= Int64(range.data.count) else { throw TooLarge() }
            return range.data
        }
    }
}

extension EnvironmentValues {
    @Entry var inlineImageLoader: InlineImageLoader? = nil
    /// The folder of the session. Agents often name a picture by its whole path, and inside this folder that is the same file.
    @Entry var pictureFolder: String? = nil
}

/// Classifies markdown image destinations without ever triggering network access.
enum InlineImageSource: Equatable, Hashable, Sendable {
    case local(path: String, isSVG: Bool)
    case dataRaster(mime: String, data: Data)
    case dataSVG(svg: String)
    case remote(rawURL: String, openURL: URL?, host: String?)
    case rejected(raw: String)

    static let maxRasterBytes = 10 * 1024 * 1024
    static let maxSVGBytes = WebSandboxPolicy.maxHTMLBytes

    var requiresSandbox: Bool {
        switch self {
        case .dataSVG:
            return true
        case let .local(_, isSVG):
            return isSVG
        case .dataRaster, .remote, .rejected:
            return false
        }
    }

    private static let allowedRasterMIMEs: Set<String> = [
        "image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp",
        "image/heic", "image/heif", "image/bmp", "image/tiff",
    ]
    private static let allowedExtensions: Set<String> = [
        "png", "jpg", "jpeg", "gif", "webp", "heic", "heif", "bmp", "tiff", "tif", "svg",
    ]

    static func classify(_ raw: String) -> InlineImageSource {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            return .rejected(raw: raw)
        }

        let lowered = trimmed.lowercased()
        if lowered.hasPrefix("https://") || lowered.hasPrefix("http://") {
            let hasHidden = trimmed.unicodeScalars.contains(where: { isHiddenOrControl($0) })
            let validated = hasHidden ? nil : WebSandboxPolicy.validatedExternalHTTPSURL(trimmed)
            return .remote(rawURL: trimmed, openURL: validated?.url, host: validated?.host)
        }
        if trimmed.hasPrefix("//") {
            // Protocol-relative URLs target remote hosts and must never resolve as local files.
            return .remote(rawURL: trimmed, openURL: nil, host: nil)
        }
        if lowered.hasPrefix("data:") {
            return classifyDataURL(trimmed)
        }
        guard !trimmed.unicodeScalars.contains(where: { isHiddenOrControl($0) }) else {
            return .rejected(raw: raw)
        }
        if hasURLScheme(trimmed) {
            return .rejected(raw: trimmed)
        }
        return classifyLocalPath(trimmed)
    }

    private static func classifyDataURL(_ raw: String) -> InlineImageSource {
        guard let comma = raw.firstIndex(of: ",") else {
            return .rejected(raw: raw)
        }
        let headerRaw = String(raw[raw.index(raw.startIndex, offsetBy: 5)..<comma])
        guard !headerRaw.unicodeScalars.contains(where: { isHiddenOrControl($0) }) else {
            return .rejected(raw: raw)
        }
        let header = headerRaw
            .lowercased()
            .trimmingCharacters(in: .whitespaces)
        let payload = String(raw[raw.index(after: comma)...])
        let parts = header.split(separator: ";", omittingEmptySubsequences: false).map {
            $0.trimmingCharacters(in: .whitespaces)
        }
        guard let mime = parts.first, !mime.isEmpty else {
            return .rejected(raw: raw)
        }
        let isBase64 = parts.dropFirst().contains("base64")

        if isBase64 {
            // Base64 payloads may wrap with ASCII tabs or line breaks; reject all other controls and format chars.
            guard !payload.unicodeScalars.contains(where: { isDisallowedInBase64Payload($0) }) else {
                return .rejected(raw: raw)
            }
        } else {
            guard !payload.unicodeScalars.contains(where: { isHiddenOrControl($0) }) else {
                return .rejected(raw: raw)
            }
        }

        if mime == "image/svg+xml" {
            guard payload.utf8.count <= maxSVGBytes * 4 else {
                return .rejected(raw: raw)
            }
            let data: Data?
            if isBase64 {
                data = Data(base64Encoded: stripBase64Whitespace(payload))
            } else {
                data = payload.removingPercentEncoding.map { Data($0.utf8) }
            }
            guard let data, !data.isEmpty, data.count <= maxSVGBytes,
                  let svg = String(data: data, encoding: .utf8) else {
                return .rejected(raw: raw)
            }
            return .dataSVG(svg: svg)
        }

        guard allowedRasterMIMEs.contains(mime), isBase64 else {
            return .rejected(raw: raw)
        }
        guard payload.utf8.count <= maxRasterBytes * 2 else {
            return .rejected(raw: raw)
        }
        guard let data = Data(base64Encoded: stripBase64Whitespace(payload)),
              !data.isEmpty,
              data.count <= maxRasterBytes else {
            return .rejected(raw: raw)
        }
        return .dataRaster(mime: mime, data: data)
    }

    /// A whole path that lies in `folder`, as a path of that folder. `nil` for every other one.
    static func inside(_ folder: String?, _ raw: String) -> InlineImageSource? {
        // macOS has two names for the same place.
        func plain(_ path: String) -> String {
            for place in ["/private/tmp/", "/private/var/"] where path.hasPrefix(place) { return String(path.dropFirst("/private".count)) }
            return path
        }
        let path = plain(raw.trimmingCharacters(in: .whitespacesAndNewlines))
        guard let folder, folder.hasPrefix("/"), folder != "/", path.hasPrefix("/") else { return nil }
        let place = plain(folder.hasSuffix("/") ? folder : folder + "/")
        guard path.hasPrefix(place), !path.unicodeScalars.contains(where: { isHiddenOrControl($0) }) else { return nil }
        let found = classifyLocalPath(String(path.dropFirst(place.count)))
        if case .local = found { return found }
        return nil
    }

    private static func classifyLocalPath(_ written: String) -> InlineImageSource {
        // The only sign that agents write this way in the name of a file.
        let raw = written.replacingOccurrences(of: "%20", with: " ")
        guard !raw.hasPrefix("/"),
              !raw.hasPrefix("~"),
              !raw.contains("\\"),
              !raw.contains("?"),
              !raw.contains("#"),
              !raw.contains("%") else {
            return .rejected(raw: raw)
        }
        let segments = raw.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        guard !segments.isEmpty else { return .rejected(raw: raw) }
        var normalized: [String] = []
        for segment in segments {
            if segment.isEmpty || segment == "." {
                continue
            }
            if segment == ".." {
                return .rejected(raw: raw)
            }
            normalized.append(segment)
        }
        guard !normalized.isEmpty else { return .rejected(raw: raw) }
        let path = normalized.joined(separator: "/")
        let ext = (path as NSString).pathExtension.lowercased()
        guard allowedExtensions.contains(ext) else {
            return .rejected(raw: raw)
        }
        return .local(path: path, isSVG: ext == "svg")
    }

    private static func hasURLScheme(_ raw: String) -> Bool {
        guard let colon = raw.firstIndex(of: ":"), colon > raw.startIndex else {
            return false
        }
        let prefix = raw[..<colon]
        guard let first = prefix.first, first.isASCII && first.isLetter else {
            return false
        }
        return prefix.allSatisfy { ch in
            ch.isASCII && (ch.isLetter || ch.isNumber || ch == "+" || ch == "-" || ch == ".")
        }
    }

    private static func stripBase64Whitespace(_ payload: String) -> String {
        String(String.UnicodeScalarView(payload.unicodeScalars.filter { scalar in
            scalar.value != 0x20 && scalar.value != 0x09 && scalar.value != 0x0A && scalar.value != 0x0D
        }))
    }

    private static func isDisallowedInBase64Payload(_ scalar: Unicode.Scalar) -> Bool {
        if scalar.value == 0x09 || scalar.value == 0x0A || scalar.value == 0x0D {
            return false
        }
        return isHiddenOrControl(scalar)
    }

    private static func isHiddenOrControl(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar.properties.generalCategory {
        case .format, .control:
            return true
        default:
            return false
        }
    }
}

enum InlineImageToken: Equatable, Hashable, Sendable {
    case text(String)
    case image(alt: String, source: InlineImageSource)
}

/// Extracts markdown images (`![alt](dest)`) while skipping inline code spans and escapes.
enum InlineImageParser {
    static func split(_ input: String) -> [InlineImageToken] {
        guard !input.isEmpty else { return [] }
        guard input.contains("![") else { return [.text(input)] }

        var tokens: [InlineImageToken] = []
        var textStart = input.startIndex
        var cursor = input.startIndex

        func flushText(upTo end: String.Index) {
            guard textStart < end else { return }
            appendText(String(input[textStart..<end]), to: &tokens)
            textStart = end
        }

        while cursor < input.endIndex {
            let ch = input[cursor]
            if ch == "`" {
                cursor = skipInlineCodeSpan(from: cursor, in: input)
                continue
            }
            if ch == "\\" {
                let next = input.index(after: cursor)
                cursor = next < input.endIndex ? input.index(after: next) : next
                continue
            }
            if ch == "!", let match = parseImage(from: cursor, in: input) {
                flushText(upTo: cursor)
                tokens.append(.image(alt: match.alt, source: InlineImageSource.classify(match.destination)))
                cursor = match.end
                textStart = cursor
                continue
            }
            cursor = input.index(after: cursor)
        }

        flushText(upTo: input.endIndex)
        return tokens
    }

    private static func appendText(_ chunk: String, to tokens: inout [InlineImageToken]) {
        guard !chunk.isEmpty else { return }
        if case let .text(existing) = tokens.last {
            tokens[tokens.count - 1] = .text(existing + chunk)
        } else {
            tokens.append(.text(chunk))
        }
    }

    private static func parseImage(
        from bang: String.Index,
        in input: String
    ) -> (alt: String, destination: String, end: String.Index)? {
        let openBracket = input.index(after: bang)
        guard openBracket < input.endIndex, input[openBracket] == "[" else { return nil }
        let altStart = input.index(after: openBracket)
        guard let closeBracket = findClosingBracket(from: altStart, in: input) else { return nil }
        let openParen = input.index(after: closeBracket)
        guard openParen < input.endIndex, input[openParen] == "(" else { return nil }

        let alt = String(input[altStart..<closeBracket]).trimmingCharacters(in: .whitespacesAndNewlines)
        var destCursor = input.index(after: openParen)
        while destCursor < input.endIndex, input[destCursor].isWhitespace && !input[destCursor].isNewline {
            destCursor = input.index(after: destCursor)
        }
        guard destCursor < input.endIndex else { return nil }

        let destination: String
        let afterDest: String.Index
        if input[destCursor] == "<" {
            let innerStart = input.index(after: destCursor)
            guard let innerEnd = findClosingAngle(from: innerStart, in: input) else { return nil }
            destination = String(input[innerStart..<innerEnd])
            afterDest = input.index(after: innerEnd)
        } else {
            let start = destCursor
            var parenDepth = 0
            var scan = start
            while scan < input.endIndex {
                let c = input[scan]
                if c == "\\", input.index(after: scan) < input.endIndex {
                    scan = input.index(scan, offsetBy: 2)
                    continue
                }
                if c == "(" {
                    parenDepth += 1
                } else if c == ")" {
                    if parenDepth == 0 { break }
                    parenDepth -= 1
                } else if c.isWhitespace {
                    break
                }
                scan = input.index(after: scan)
            }
            guard parenDepth == 0, scan > start else { return nil }
            destination = String(input[start..<scan])
            afterDest = scan
        }

        // Skip optional whitespace and quoted title before closing ')'.
        var tail = afterDest
        while tail < input.endIndex, input[tail].isWhitespace && !input[tail].isNewline {
            tail = input.index(after: tail)
        }
        if tail < input.endIndex, input[tail] == "\"" || input[tail] == "'" {
            let quote = input[tail]
            tail = input.index(after: tail)
            while tail < input.endIndex {
                if input[tail] == "\\", input.index(after: tail) < input.endIndex {
                    tail = input.index(tail, offsetBy: 2)
                    continue
                }
                if input[tail] == quote {
                    tail = input.index(after: tail)
                    break
                }
                if input[tail].isNewline { return nil }
                tail = input.index(after: tail)
            }
            while tail < input.endIndex, input[tail].isWhitespace && !input[tail].isNewline {
                tail = input.index(after: tail)
            }
        }
        guard tail < input.endIndex, input[tail] == ")" else { return nil }
        return (alt, destination, input.index(after: tail))
    }

    private static func findClosingBracket(from start: String.Index, in input: String) -> String.Index? {
        var cursor = start
        var depth = 0
        while cursor < input.endIndex {
            let c = input[cursor]
            if c == "\\", input.index(after: cursor) < input.endIndex {
                cursor = input.index(cursor, offsetBy: 2)
                continue
            }
            if c.isNewline { return nil }
            if c == "[" {
                depth += 1
            } else if c == "]" {
                if depth == 0 { return cursor }
                depth -= 1
            }
            cursor = input.index(after: cursor)
        }
        return nil
    }

    private static func findClosingAngle(from start: String.Index, in input: String) -> String.Index? {
        var cursor = start
        while cursor < input.endIndex {
            let c = input[cursor]
            if c == "\\", input.index(after: cursor) < input.endIndex {
                cursor = input.index(cursor, offsetBy: 2)
                continue
            }
            if c.isNewline || c == "<" { return nil }
            if c == ">" { return cursor }
            cursor = input.index(after: cursor)
        }
        return nil
    }

    private static func skipInlineCodeSpan(from start: String.Index, in input: String) -> String.Index {
        var count = 0
        var scan = start
        while scan < input.endIndex, input[scan] == "`" {
            count += 1
            scan = input.index(after: scan)
        }
        var cursor = scan
        while cursor < input.endIndex {
            if input[cursor] == "\n" {
                let next = input.index(after: cursor)
                if next < input.endIndex, input[next] == "\n" { break }
            }
            if input[cursor] == "`" {
                var run = 0
                var inner = cursor
                while inner < input.endIndex, input[inner] == "`" {
                    run += 1
                    inner = input.index(after: inner)
                }
                if run == count { return inner }
                cursor = inner
                continue
            }
            cursor = input.index(after: cursor)
        }
        return scan
    }
}

/// Renders local workspace images and `data:` images inside answers. Remote image URLs
/// never auto-fetch and only open in the system browser after explicit host confirmation.
struct InlineMediaView: View {
    let alt: String
    let source: InlineImageSource
    var allowsSandbox = true

    @Environment(\.inlineImageLoader) private var loader
    @Environment(\.pictureFolder) private var folder
    @Environment(\.openURL) private var openURL

    @State private var loadedData: Data?
    @State private var loadError = false
    @State private var showSpinner = false
    @State private var retryCount = 0
    @State private var confirmingRemoteURL: URL?
    @State private var confirmingHost: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            content
            if !alt.isEmpty {
                Text(verbatim: alt)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onChange(of: source) { _, _ in
            loadedData = nil
            loadError = false
            showSpinner = false
            retryCount = 0
            confirmingRemoteURL = nil
            confirmingHost = nil
        }
        .confirmationDialog(
            confirmingHost.map(Copy.Docs.openLinkTitle) ?? Copy.Docs.openImageInBrowser,
            isPresented: Binding(
                get: { confirmingRemoteURL != nil },
                set: { if !$0 { confirmingRemoteURL = nil; confirmingHost = nil } }
            ),
            titleVisibility: .visible
        ) {
            if let url = confirmingRemoteURL {
                Button(Copy.Docs.openLink) {
                    openURL(url)
                    confirmingRemoteURL = nil
                    confirmingHost = nil
                }
            }
            Button(Copy.Docs.cancel, role: .cancel) {
                confirmingRemoteURL = nil
                confirmingHost = nil
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        switch source {
        case let .dataRaster(_, data):
            rasterView(data: data)
        case let .dataSVG(svg):
            if allowsSandbox {
                svgSandboxView(svg: svg)
            } else {
                overflowPlaceholder
            }
        case let .local(path, isSVG):
            if isSVG && !allowsSandbox {
                localLinkPlaceholder(path: path)
            } else {
                localView(path: path, isSVG: isSVG)
            }
        case let .remote(_, validatedURL, host):
            remotePlaceholder(validatedURL: validatedURL, host: host)
        case let .rejected(raw):
            // A drawing in SVG runs in a frame of its own, and those are counted before this is known. So it stays a link.
            if case let .local(path, isSVG) = InlineImageSource.inside(folder, raw) {
                if isSVG { localLinkPlaceholder(path: path) } else { localView(path: path, isSVG: false) }
            } else {
                Text(Copy.Docs.couldNotOpenFile)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 6)
            }
        }
    }

    @ViewBuilder
    private func localView(path: String, isSVG: Bool) -> some View {
        if let loadedData {
            if isSVG {
                if loadedData.count <= InlineImageSource.maxSVGBytes,
                   let svg = String(data: loadedData, encoding: .utf8) {
                    svgSandboxView(svg: svg)
                } else {
                    Text(Copy.Docs.previewTooLarge)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                }
            } else {
                rasterView(data: loadedData)
            }
        } else if loader == nil {
            localLinkPlaceholder(path: path)
        } else if loadError {
            HStack(spacing: 12) {
                Text(Copy.Docs.couldNotOpenFile)
                    .type(.label)
                    .foregroundStyle(HG.bad)
                Button(Copy.Docs.tryAgain) {
                    loadError = false
                    retryCount += 1
                }
                .buttonStyle(.quiet(HG.ink, .label))
            }
            .padding(.vertical, 4)
        } else {
            HStack(spacing: 10) {
                if showSpinner {
                    OrbitRing(size: 16, dotSize: 5, lineWidth: 1.4)
                }
                Text(Copy.Docs.loadingPreview)
                    .type(.label)
                    .foregroundStyle(HG.muted)
            }
            .padding(.vertical, 8)
            .task(id: "\(path):\(isSVG):\(retryCount)") {
                showSpinner = false
                let spinnerTask = Task {
                    try? await Task.sleep(for: .milliseconds(400))
                    if !Task.isCancelled { showSpinner = true }
                }
                defer { spinnerTask.cancel() }
                guard let loader else { return }
                do {
                    let bytes = try await loader(path)
                    guard !Task.isCancelled else { return }
                    let cap = isSVG ? InlineImageSource.maxSVGBytes : InlineImageSource.maxRasterBytes
                    guard !bytes.isEmpty, bytes.count <= cap else {
                        loadError = true
                        return
                    }
                    loadedData = bytes
                } catch {
                    guard !Task.isCancelled else { return }
                    loadError = true
                }
            }
        }
    }

    private func localLinkPlaceholder(path: String) -> some View {
        HStack(spacing: 10) {
            FileLink(spot: FileSpot(path: path)) {
                Text(verbatim: PathWords.name(path))
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
        #if os(macOS)
        .help(path)
        #endif
    }

    private var overflowPlaceholder: some View {
        Text(Copy.Docs.previewNotShown)
            .type(.label)
            .foregroundStyle(HG.muted)
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
    }

    private func remotePlaceholder(validatedURL: URL?, host: String?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(Copy.Docs.remoteImageNotLoaded)
                .type(.label)
                .foregroundStyle(HG.muted)
            if let validatedURL, let host {
                Button(Copy.Docs.openImageInBrowser, .outside) {
                    confirmingRemoteURL = validatedURL
                    confirmingHost = host
                }
                .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                .accessibilityHint(host)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
    }

    @ViewBuilder
    private func svgSandboxView(svg: String) -> some View {
        if let policy = WebSandboxPolicy.forCodeFence(language: "svg") {
            let key = MCPAppCardState.contentKey(policy: policy, content: svg)
            MCPAppCard(policy: policy, content: svg)
                .id(key)
        }
    }

    @ViewBuilder
    private func rasterView(data: Data) -> some View {
        if let image = Self.decodeImage(data) {
            OpenPicture(all: [.data(data)]) {
                image
                    .resizable()
                    .scaledToFit()
                    .frame(maxWidth: 640, maxHeight: 420, alignment: .leading)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
                    .accessibilityLabel(alt.isEmpty ? Copy.Screen.labelImage2 : alt)
            }
        } else {
            Text(Copy.Docs.couldNotOpenFile)
                .type(.label)
                .foregroundStyle(HG.muted)
        }
    }

    private static func decodeImage(_ data: Data) -> Image? {
        #if os(macOS)
        guard let nsImage = NSImage(data: data) else { return nil }
        return Image(nsImage: nsImage)
        #elseif os(iOS)
        guard let uiImage = UIImage(data: data) else { return nil }
        return Image(uiImage: uiImage)
        #else
        return nil
        #endif
    }
}
