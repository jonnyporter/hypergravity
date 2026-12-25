import Foundation

/// What running checks print, as it comes. It is kept in blocks of lines, so that only the last
/// one has to be laid out again when more arrives.
@MainActor
final class CheckOutput: ObservableObject {
    struct Block: Equatable, Identifiable, Sendable {
        /// Stays the same when the beginning is dropped.
        let id: Int
        var text: String
        fileprivate(set) var lines = 1
        /// What comes next takes the place of the last line, unless it goes on to a new one.
        fileprivate var startsOver = false
    }

    nonisolated static let blockLines = 40
    /// The end is what one wants to see, so the beginning goes first.
    nonisolated static let mostBlocks = 100

    @Published private(set) var blocks: [String: [Block]] = [:]
    /// The check that printed last.
    @Published private(set) var latest: String?
    private var waiting: [(check: String, text: String)] = []
    private var showing: Task<Void, Never>?

    func add(_ text: String, to check: String) {
        waiting.append((check, text))
        guard showing == nil else { return }
        showing = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(80))
            self?.show()
        }
    }

    func clear() {
        waiting = []
        latest = nil
        if !blocks.isEmpty { blocks = [:] }
    }

    func show() {
        showing = nil
        guard let last = waiting.last?.check else { return }
        var new = blocks
        for (check, text) in waiting { new[check] = Self.adding(text, to: new[check] ?? []) }
        waiting = []
        blocks = new
        if latest != last { latest = last }
    }

    /// A line that starts over, such as a progress bar, takes the place of what it said before.
    nonisolated static func adding(_ text: String, to old: [Block]) -> [Block] {
        var blocks = old
        var last = blocks.popLast() ?? Block(id: 0, text: "")

        func write(_ words: Substring) {
            guard !words.isEmpty else { return }
            if last.startsOver {
                last.text = String(last.text[..<(last.text.lastIndex(of: "\n").map { last.text.index(after: $0) } ?? last.text.startIndex)])
                last.startsOver = false
            }
            last.text += words
        }

        let bytes = text.utf8
        var start = bytes.startIndex
        for index in bytes.indices {
            switch bytes[index] {
            case UInt8(ascii: "\r"):
                write(text[start..<index])
                last.startsOver = true
            case UInt8(ascii: "\n"):
                write(text[start..<index])
                last.startsOver = false
                if last.lines >= blockLines {
                    blocks.append(last)
                    last = Block(id: last.id + 1, text: "")
                } else {
                    last.text += "\n"
                    last.lines += 1
                }
            default: continue
            }
            start = bytes.index(after: index)
        }
        write(text[start...])
        return Array((blocks + [last]).suffix(mostBlocks))
    }
}
