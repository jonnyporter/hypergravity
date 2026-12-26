import SwiftUI

/// Formats files changed by hand into one line with clickable names.
enum ByHand {
    /// Up to three files are named individually; larger sets are counted.
    static let mostNamed = 3

    struct Entry: Equatable, Sendable {
        let path: String
        /// Basename, plus parent folders when another path shares the same name.
        let name: String
    }

    enum Part: Equatable, Sendable {
        case text(String)
        case file(Entry)
    }

    static func entries(_ paths: [String]) -> [Entry] {
        let cleaned = paths.filter { !$0.isEmpty }
        let parts = cleaned.map { $0.split(separator: "/") }
        return zip(cleaned, parts).map { path, own in
            guard !own.isEmpty else { return Entry(path: path, name: path) }
            let count = (1...own.count).first { count in
                parts.filter { $0.suffix(count) == own.suffix(count) }.count == 1
            }
            let name = count.map { own.suffix($0).joined(separator: "/") } ?? path
            return Entry(path: path, name: name)
        }
    }

    static func parts(_ paths: [String]) -> [Part] {
        let cleaned = paths.filter { !$0.isEmpty }
        guard !cleaned.isEmpty else { return [] }
        guard cleaned.count <= mostNamed else { return [.text(Copy.Files.changedByHand(cleaned.count))] }
        let items = entries(cleaned)
        // Markers keep file names distinct from surrounding words in the copy.
        let markers = items.indices.map { "\u{E000}\($0)\u{E001}" }
        let template = Copy.Files.changedByHand(markers)
        let spans = markers.enumerated().compactMap { index, marker in
            template.range(of: marker).map { ($0, items[index]) }
        }.sorted { $0.0.lowerBound < $1.0.lowerBound }
        var result: [Part] = []
        var cursor = template.startIndex
        for (range, entry) in spans {
            if cursor < range.lowerBound { result.append(.text(String(template[cursor..<range.lowerBound]))) }
            result.append(.file(entry))
            cursor = range.upperBound
        }
        if cursor < template.endIndex { result.append(.text(String(template[cursor..<template.endIndex]))) }
        return result
    }

    static func line(_ paths: [String]) -> String? {
        let parts = parts(paths)
        guard !parts.isEmpty else { return nil }
        return parts.map { part in
            switch part {
            case let .text(text): return text
            case let .file(entry): return entry.name
            }
        }.joined()
    }

    static func attributed(_ paths: [String], linked: Bool) -> AttributedString? {
        let parts = parts(paths)
        guard !parts.isEmpty else { return nil }
        var result = AttributedString()
        for part in parts {
            switch part {
            case let .text(text):
                result.append(AttributedString(text))
            case let .file(entry):
                var piece = AttributedString(entry.name)
                piece.font = Sized.mono.font
                if linked, let url = FileSpot(path: entry.path).url {
                    piece.link = url
                    piece.foregroundColor = HG.accentText
                } else {
                    piece.foregroundColor = HG.ink
                }
                result.append(piece)
            }
        }
        return result
    }
}

/// One quiet line naming files changed by hand since the last message, or sent along with one.
struct ByHandLine: View {
    let paths: [String]
    var alignment: TextAlignment = .leading

    @Environment(FileDoor.self) private var door: FileDoor?

    var body: some View {
        if let text = ByHand.attributed(paths, linked: door != nil) {
            Text(text)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .tint(HG.accentText)
                .multilineTextAlignment(alignment)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: frameAlignment)
        }
    }

    private var frameAlignment: Alignment {
        switch alignment {
        case .leading: return .leading
        case .center: return .center
        case .trailing: return .trailing
        }
    }
}
