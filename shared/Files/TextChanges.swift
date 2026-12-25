import Foundation

/// Some letters that others take the place of. Places count in UTF-16, as text views do, and
/// are those of the text before.
struct TextChange: Equatable, Codable, Sendable {
    var range: NSRange
    var text: String

    var length: Int { (text as NSString).length }
    /// How much longer the text gets.
    var growth: Int { length - range.length }
}

/// Changes that happen at once, from top to bottom. They don't overlap. Those that touch are
/// one, because nothing can come between them.
struct TextChanges: Equatable, Codable, Sendable {
    private(set) var all: [TextChange] = []

    init(_ changes: [TextChange] = []) {
        all.reserveCapacity(changes.count)
        for change in changes where change.range.length > 0 || !change.text.isEmpty {
            if let last = all.last, last.range.upperBound == change.range.location {
                all[all.count - 1].range.length += change.range.length
                all[all.count - 1].text += change.text
            } else {
                all.append(change)
            }
        }
    }

    var isEmpty: Bool { all.isEmpty }

    func apply(to text: NSMutableString) {
        for change in all.reversed() { text.replaceCharacters(in: change.range, with: change.text) }
    }

    /// The same in fewer pieces: neighbours go together with the letters between them.
    func coarser(_ most: Int, in old: NSString) -> TextChanges {
        guard all.count > most else { return self }
        let size = (all.count + most - 1) / most
        return TextChanges(stride(from: 0, to: all.count, by: size).map { start in
            let group = all[start..<min(start + size, all.count)]
            let range = NSRange(location: group.first!.range.location, length: group.last!.range.upperBound - group.first!.range.location)
            var text = "", at = range.location
            for change in group {
                text += old.substring(with: NSRange(location: at, length: change.range.location - at)) + change.text
                at = change.range.upperBound
            }
            return TextChange(range: range, text: text)
        })
    }

    /// What takes these changes back.
    func inverted(in old: NSString) -> TextChanges {
        var shift = 0
        return TextChanges(all.map { change in
            defer { shift += change.growth }
            return TextChange(
                range: NSRange(location: change.range.location + shift, length: change.length), text: old.substring(with: change.range)
            )
        })
    }

    // MARK: - Moving along

    /// Where a place is afterwards. In letters that were written anew it keeps its distance to
    /// their start.
    ///
    /// - Parameter isEnd: it belongs to the letter before it, or to the one behind it. A cursor
    ///   belongs to its line: whole lines that are put in there go above it.
    func moved(_ place: Int, isEnd: Bool? = nil) -> Int {
        var shift = 0
        for change in all {
            let (start, end) = (change.range.location, change.range.upperBound)
            if place < start { break }
            if place == start, end > start || (isEnd ?? !change.text.hasSuffix("\n")) { break }
            if place < end { return start + shift + min(place - start, change.length) }
            shift += change.growth
        }
        return place + shift
    }

    func moved(_ range: NSRange) -> NSRange {
        guard range.length > 0 else { return NSRange(location: moved(range.location), length: 0) }
        let start = moved(range.location, isEnd: false)
        return NSRange(location: start, length: max(0, moved(range.upperBound, isEnd: true) - start))
    }

    /// The same changes for the text in which `others` have been made. What the others took out
    /// is not taken out again, and what they put in stays.
    ///
    /// - Parameter isFirst: where both put something in the same place, this comes before it.
    func after(_ others: TextChanges, isFirst: Bool) -> TextChanges {
        var result: [TextChange] = []
        for change in all {
            let pieces = others.leaves(change.range)
            if let first = pieces.first {
                result.append(TextChange(range: first, text: change.text))
                for piece in pieces.dropFirst() { result.append(TextChange(range: piece, text: "")) }
            } else if !change.text.isEmpty {
                result.append(TextChange(range: NSRange(location: others.landing(change.range, isFirst: isFirst), length: 0), text: change.text))
            }
        }
        return TextChanges(result)
    }

    /// What is left of a range, at its new places.
    private func leaves(_ range: NSRange) -> [NSRange] {
        guard range.length > 0 else { return [] }
        var pieces: [NSRange] = []
        func add(_ start: Int, _ end: Int) {
            if let last = pieces.last, last.upperBound == start {
                pieces[pieces.count - 1].length += end - start
            } else {
                pieces.append(NSRange(location: start, length: end - start))
            }
        }
        var (at, shift) = (range.location, 0)
        for change in all where change.range.location < range.upperBound {
            let (start, end) = (change.range.location, change.range.upperBound)
            if start > at { add(at + shift, start + shift) }
            at = max(at, end)
            shift += change.growth
        }
        if at < range.upperBound { add(at + shift, range.upperBound + shift) }
        return pieces
    }

    /// Where the letters go in that stood for a range of which nothing is left.
    private func landing(_ range: NSRange, isFirst: Bool) -> Int {
        var shift = 0
        for change in all {
            let (start, end) = (change.range.location, change.range.upperBound)
            if range.location < start { break }
            if range == change.range {
                // Both say something about the very same place. One has to be first.
                if isFirst { break }
                return start + shift + change.length
            }
            // Before what stands for the letters behind it.
            if range.location == start, end > start { break }
            if range.location < end { return start + shift + change.length }
            shift += change.growth
        }
        return range.location + shift
    }
}

// MARK: - Undo and redo

/// What was typed, so that it can be taken back. The one of a text view keeps places that are
/// wrong after somebody else has changed the text above them. This one is moved along.
struct EditHistory: Equatable, Codable, Sendable {
    struct Entry: Equatable, Codable, Sendable {
        /// Turns the text as it was after this step into the one before it.
        var back: TextChanges
        /// What was selected before.
        var selection: NSRange
    }

    enum Kind: Equatable, Sendable {
        /// A letter after the other, or one taken out after the other.
        case typing, deleting
        /// Part of a word that is being composed, as in Japanese.
        case composing
        /// Pasted, moved, indented and the like. A step of its own.
        case other
    }

    private(set) var undo: [Entry] = []
    private(set) var redo: [Entry] = []
    private var last: (kind: Kind, at: TimeInterval)?

    private enum CodingKeys: String, CodingKey { case undo, redo }

    static func == (a: EditHistory, b: EditHistory) -> Bool { a.undo == b.undo && a.redo == b.redo }

    static let most = 1000
    static let mostLetters = 8_000_000
    /// After such a pause something new begins.
    static let pause: TimeInterval = 2

    /// - Parameters:
    ///   - range: what was replaced, in the text before.
    ///   - old: what stood there.
    mutating func add(
        _ range: NSRange, old: String, new: String, selection: NSRange, kind: Kind, now: TimeInterval = ProcessInfo.processInfo.systemUptime
    ) {
        let length = (new as NSString).length
        guard range.length > 0 || length > 0 else { return }
        redo = []
        if let last, let entry = undo.last, entry.back.all.count == 1, continues(last, kind, range, old, new, entry.back.all[0], now) {
            let joined = Self.joined(entry.back.all[0], range, old as NSString, length)
            let isNothing = joined.range.length == 0 && joined.text.isEmpty
            if isNothing { undo.removeLast() } else { undo[undo.count - 1].back = TextChanges([joined]) }
            self.last = isNothing ? nil : (kind, now)
            return
        }
        undo.append(Entry(back: TextChanges([TextChange(range: NSRange(location: range.location, length: length), text: old)]), selection: selection))
        last = (kind, now)
        trim()
    }

    /// The next thing that is typed is a step of its own.
    mutating func pauseHere() { last = nil }

    private func continues(
        _ last: (kind: Kind, at: TimeInterval), _ kind: Kind, _ range: NSRange, _ old: String, _ new: String, _ step: TextChange, _ now: TimeInterval
    ) -> Bool {
        let touches = range.location <= step.range.upperBound && range.upperBound >= step.range.location
        guard touches, last.kind == kind else { return false }
        switch kind {
        case .composing: return true
        case .other: return false
        case .deleting: return now - last.at < Self.pause && new.isEmpty && !old.contains("\n") && step.range.length == 0
        case .typing: return now - last.at < Self.pause && old.isEmpty && !new.contains("\n") && range.location == step.range.upperBound
        }
    }

    /// Two steps as one: what stood there before both of them.
    private static func joined(_ step: TextChange, _ range: NSRange, _ old: NSString, _ length: Int) -> TextChange {
        let head = old.substring(to: max(0, min(step.range.location - range.location, old.length)))
        let tail = old.substring(from: min(max(0, step.range.upperBound - range.location), old.length))
        let start = min(step.range.location, range.location)
        let end = max(step.range.upperBound, range.upperBound) + length - range.length
        return TextChange(range: NSRange(location: start, length: end - start), text: head + step.text + tail)
    }

    mutating func takeUndo() -> Entry? {
        last = nil
        return undo.popLast()
    }

    mutating func takeRedo() -> Entry? {
        last = nil
        return redo.popLast()
    }

    /// The step that was taken is made. `back` makes it once more.
    mutating func took(_ back: TextChanges, selection: NSRange, wasUndo: Bool) {
        let entry = Entry(back: back, selection: selection)
        if wasUndo { redo.append(entry) } else { undo.append(entry) }
    }

    /// Somebody else has changed the text. Everything moves along.
    mutating func outside(_ changes: TextChanges) {
        last = nil
        undo = Self.moved(undo, changes)
        redo = Self.moved(redo, changes)
    }

    /// The newest entry belongs to the text as it is now, each one below it to the text that the
    /// one above leads to.
    private static func moved(_ entries: [Entry], _ changes: TextChanges) -> [Entry] {
        var outside = changes
        var result: [Entry] = []
        for entry in entries.reversed() {
            let back = entry.back.after(outside, isFirst: true)
            outside = outside.after(entry.back, isFirst: false)
            if !back.isEmpty { result.append(Entry(back: back, selection: outside.moved(entry.selection))) }
        }
        return result.reversed()
    }

    private mutating func trim() {
        if undo.count > Self.most { undo.removeFirst(undo.count - Self.most) }
        var letters = 0
        for (index, entry) in undo.enumerated().reversed() {
            letters += entry.back.all.reduce(0) { $0 + $1.text.utf8.count }
            if letters > Self.mostLetters { return undo.removeFirst(index + 1) }
        }
    }
}
