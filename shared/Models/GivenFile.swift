import Foundation
import UniformTypeIdentifiers

/// A document that goes along with a message. In a draft it stands at the end of the text, as a long paste does, so whatever
/// keeps a draft keeps its documents too: a page that closes, a message that waits, one that couldn't be sent. What the
/// document says is not in there. `GivenFiles` has a copy until it has arrived.
struct GivenFile: Equatable, Identifiable, Sendable {
    static let most = 20

    var id = UUID()
    let name: String
    let size: Int

    init(id: UUID = UUID(), name: String, size: Int) {
        let line = name.split(whereSeparator: \.isNewline).joined(separator: " ").trimmingCharacters(in: .whitespaces)
        (self.id, self.name, self.size) = (id, line, max(0, size))
    }

    /// Nobody sees this. The size comes first, because a name can have anything in it.
    var block: String { "~~~File-\(id)\n\(size) \(name)\n~~~End-\(id)" }

    private static let mark = "~~~File-"

    /// Takes the next one out of a text. Mostly they stand at its end, but something can have been written behind them.
    static func take(from text: inout String) -> GivenFile? {
        var from = text.startIndex
        while let mark = text.range(of: mark, range: from..<text.endIndex) {
            from = mark.upperBound
            let rest = text[mark.upperBound...]
            guard mark.lowerBound == text.startIndex || text[..<mark.lowerBound].hasSuffix("\n\n"),
                  let line = rest.firstIndex(of: "\n"), let id = UUID(uuidString: String(rest[..<line])),
                  let end = rest.range(of: "\n~~~End-\(id)") else { continue }
            let about = rest[rest.index(after: line)..<end.lowerBound]
            guard let space = about.firstIndex(of: " "), let size = Int(about[..<space]), !about.contains(where: \.isNewline)
            else { continue }
            let before = text[..<mark.lowerBound].dropLast(2), after = text[end.upperBound...]
            let file = GivenFile(id: id, name: String(about[about.index(after: space)...]), size: size)
            text = String(before) + (before.isEmpty ? String(after.drop(while: \.isNewline)) : String(after))
            return file
        }
        return nil
    }

    /// A model looks at it. A drawing in lines is no picture, but text that it can read.
    static func isPicture(_ file: URL) -> Bool {
        guard let type = UTType(filenameExtension: file.pathExtension) else { return false }
        return type.conforms(to: .image) && type != .svg
    }

    var icon: Icon { MadeFiles.kind(of: entry).icon }

    /// What stands under its name: "PDF, 1.2 MB", and how far it is.
    func note(_ state: GivenFiles.State? = nil) -> String {
        switch state {
        case let .sending(part): Copy.Given.sending(Copy.Limits.percent(Int(part * 100)), of: AppLanguage.bytes(Int64(size), style: .file))
        case .arrived(hidesValues: true): Copy.Given.hidden(MadeFiles.note(entry))
        case .failed: Copy.Given.failed
        case .arrived, nil: MadeFiles.note(entry)
        }
    }

    private var entry: FolderFile { FolderFile(name: name, path: name, isFolder: false, size: size > 0 ? Int64(size) : nil) }
}

extension PastedDraft {
    /// What a message says without its documents.
    var said: String {
        var words = self
        words.given = []
        return words.message
    }

    /// Where there is only one line for it, such as in the closed box: what somebody wrote, or what goes along.
    var line: String {
        let words = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        return words.isEmpty ? given.first?.name ?? files.first?.name ?? "" : words
    }

    /// For a name: what somebody wrote, or the document alone.
    static func name(of draft: String) -> String {
        let draft = PastedDraft(draft)
        let said = draft.said
        return said.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? draft.given.first?.name ?? "" : said
    }

    static func add(_ files: [GivenFile], to draft: String) -> String {
        var draft = PastedDraft(draft)
        draft.given += files.prefix(max(0, GivenFile.most - draft.given.count))
        return draft.message
    }

    /// Other words for the same documents.
    func saying(_ words: String) -> String {
        var next = PastedDraft(words)
        next.given = given
        return next.message
    }
}
