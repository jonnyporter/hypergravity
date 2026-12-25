import Foundation

/// Where each line of a text begins, counted in UTF-16 as text views do. Lines count from 0 here.
struct LineStarts: Equatable, Sendable {
    private(set) var starts: [Int] = [0]
    private(set) var length = 0

    init() {}

    init(_ text: NSString) {
        starts += Self.breaks(in: text, NSRange(location: 0, length: text.length), at: 0)
        length = text.length
    }

    var count: Int { starts.count }

    func line(at place: Int) -> Int {
        var (low, high) = (0, starts.count)
        while high - low > 1 {
            let middle = (low + high) / 2
            if starts[middle] <= place { low = middle } else { high = middle }
        }
        return low
    }

    /// The letters of a line without its break.
    func range(of line: Int) -> NSRange {
        let start = starts[line]
        return NSRange(location: start, length: (line + 1 < starts.count ? starts[line + 1] - 1 : length) - start)
    }

    /// The letters of whole lines, with the break behind the last one if there is one.
    func range(of lines: Range<Int>) -> NSRange {
        guard !lines.isEmpty else { return NSRange(location: lines.lowerBound < count ? starts[lines.lowerBound] : length, length: 0) }
        let start = starts[lines.lowerBound]
        return NSRange(location: start, length: (lines.upperBound < count ? starts[lines.upperBound] : length) - start)
    }

    func lines(in range: NSRange) -> ClosedRange<Int> { line(at: range.location)...line(at: range.upperBound) }

    /// - Returns: the lines that went and how many stand there now. The first one of them is the
    ///   line in which the change begins.
    @discardableResult
    mutating func replace(_ range: NSRange, with text: NSString, at new: NSRange) -> (old: Range<Int>, count: Int) {
        let first = line(at: range.location), last = line(at: range.upperBound)
        let breaks = Self.breaks(in: text, new, at: range.location)
        let growth = new.length - range.length
        if growth != 0 {
            starts.withUnsafeMutableBufferPointer { all in
                for index in last + 1..<max(all.count, last + 1) { all[index] += growth }
            }
        }
        if last > first || !breaks.isEmpty { starts.replaceSubrange(first + 1..<last + 1, with: breaks) }
        length += growth
        return (first..<last + 1, breaks.count + 1)
    }

    private static func breaks(in text: NSString, _ range: NSRange, at place: Int) -> [Int] {
        guard range.length > 0 else { return [] }
        var found: [Int] = []
        var letters = [unichar](repeating: 0, count: min(range.length, 1 << 16))
        var done = 0
        while done < range.length {
            let count = min(letters.count, range.length - done)
            text.getCharacters(&letters, range: NSRange(location: range.location + done, length: count))
            for index in 0..<count where letters[index] == 10 { found.append(place + done + index + 1) }
            done += count
        }
        return found
    }
}

extension TextChanges {
    /// Changes of lines as changes of letters. In a line that was changed only what differs is
    /// touched, so that a cursor in it keeps its place.
    init(_ changes: [LineChange], in text: NSString, _ lines: LineStarts) {
        var all: [TextChange] = []
        for change in changes {
            let first = min(max(change.line - 1, 0), lines.count), last = min(first + max(change.count, 0), lines.count)
            if first == last {
                guard !change.lines.isEmpty else { continue }
                let isAtEnd = first == lines.count
                let joined = Lines.join(change.lines)
                all.append(TextChange(range: lines.range(of: first..<first), text: isAtEnd ? "\n" + joined : joined + "\n"))
            } else if change.lines.isEmpty {
                var range = lines.range(of: first..<last)
                // The last lines go together with the break before them.
                if last == lines.count, first > 0 { range = NSRange(location: range.location - 1, length: range.length + 1) }
                if range.length > 0 { all.append(TextChange(range: range, text: "")) }
            } else if change.lines.count == last - first {
                for (index, line) in change.lines.enumerated() {
                    if let part = Self.difference(lines.range(of: first + index), line, in: text) { all.append(part) }
                }
            } else {
                var range = lines.range(of: first..<last)
                if last < lines.count { range.length -= 1 }
                if let part = Self.difference(range, Lines.join(change.lines), in: text) { all.append(part) }
            }
        }
        self.init(all)
    }

    /// Only what differs between a range of a text and what is to stand there.
    static func difference(_ range: NSRange, _ text: String, in old: NSString) -> TextChange? {
        let new = text as NSString
        let most = min(range.length, new.length)
        var start = 0
        while start < most, old.character(at: range.location + start) == new.character(at: start) { start += 1 }
        if start == range.length, start == new.length { return nil }
        // Not through the middle of a letter that is made of several characters.
        while start > 0, !isBorder(old, range.location + start, range) || !isBorder(new, start, NSRange(location: 0, length: new.length)) { start -= 1 }
        var end = 0
        while end < most - start, old.character(at: range.upperBound - end - 1) == new.character(at: new.length - end - 1) { end += 1 }
        while end > 0, !isBorder(old, range.upperBound - end, range) || !isBorder(new, new.length - end, NSRange(location: 0, length: new.length)) { end -= 1 }
        return TextChange(
            range: NSRange(location: range.location + start, length: range.length - start - end),
            text: new.substring(with: NSRange(location: start, length: new.length - start - end))
        )
    }

    private static func isBorder(_ text: NSString, _ place: Int, _ range: NSRange) -> Bool {
        place <= range.location || place >= range.upperBound || text.rangeOfComposedCharacterSequence(at: place).location == place
    }
}
