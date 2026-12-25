import Darwin
import Foundation
import GitWorkspace

/// Text without what a formatter changes: spacing, line breaks, commas, semicolons and quote style.
enum Canonical {
    static func line(_ text: String) -> [UInt8] { line(text.utf8) }

    static func line(_ text: some Collection<UInt8>) -> [UInt8] {
        var result: [UInt8] = []
        result.reserveCapacity(text.count)
        for byte in text { if let kept = reduce(byte) { result.append(kept) } }
        return result
    }

    @inline(__always)
    static func reduce(_ byte: UInt8) -> UInt8? {
        switch byte {
        case 0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, UInt8(ascii: ","), UInt8(ascii: ";"): return nil
        case UInt8(ascii: "'"), UInt8(ascii: "`"): return UInt8(ascii: "\"")
        default: return byte
        }
    }

    /// Everything but the spacing. Two lines with the same letters say the same thing.
    static func letters(_ text: some Collection<UInt8>) -> [UInt8] {
        text.filter { !($0 == 0x20 || (0x09...0x0D).contains($0)) }
    }

    static func isWord(_ byte: UInt8) -> Bool {
        switch byte {
        case UInt8(ascii: "a")...UInt8(ascii: "z"), UInt8(ascii: "A")...UInt8(ascii: "Z"),
             UInt8(ascii: "0")...UInt8(ascii: "9"), UInt8(ascii: "_"), 0x80...0xFF: return true
        default: return false
        }
    }

    /// Blank lines and lone brackets say nothing about whether work arrived.
    static func isSignificant(_ line: [UInt8]) -> Bool { line.contains(where: isWord) }

    /// Lines that appear all over a program. They only count together with their neighbours.
    static func isGeneric(_ line: [UInt8]) -> Bool { genericLines.contains(line) }

    /// Long enough to recognise somewhere else.
    static func isDistinctive(_ line: [UInt8]) -> Bool { line.count >= 8 && !isGeneric(line) }

    private static let genericLines: Set<[UInt8]> = Set([
        "else", "else{", "}else{", "else:", "end", "endif", "#endif", "#else", "fi", "done", "do", "do{", "then", "try", "try{", "try:",
        "finally{", "finally:", "}finally{", "return", "return}", "returnnil", "returnnull", "returntrue", "returnfalse", "returnNone",
        "returnTrue", "returnFalse", "return0", "return1", "break", "continue", "pass", "default:", "begin", "{return}", "});", "})",
        "*/", "/*", "/**", "///", "//", "#", "\"\"\"",
    ].map { Canonical.line($0) })

    static func words(_ lines: [String]) -> Set<String> {
        var result: Set<String> = []
        for text in lines {
            for word in text.split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "_") }) { result.insert(String(word)) }
        }
        return result
    }

    static func hash(_ line: [UInt8]) -> UInt64 {
        // FNV-1a. Only used to look lines up, and a hit is checked against the text.
        var value: UInt64 = 0xcbf2_9ce4_8422_2325
        for byte in line { value = (value ^ UInt64(byte)) &* 0x0000_0100_0000_01b3 }
        return value
    }
}

/// Text by its lines, in canonical form, and what stands where. Lines without any text are left out.
struct CanonicalFile: Sendable {
    struct Line: Sendable {
        /// Its number in the file, beginning with 1.
        var number: Int
        /// Where it begins and ends among all bytes.
        var start: Int, end: Int
        /// The same for its letters.
        var letters: Range<Int>
        /// How far it is moved to the right.
        var indent: Int
        var isSignificant: Bool
    }

    private(set) var lines: [Line] = []
    private(set) var counts: [[UInt8]: Int] = [:]
    private var bytes: [UInt8] = []
    private var letters: [UInt8] = []
    /// `isEdge[i]` is true when a line begins at `bytes[i]`. The end counts as well.
    private var isEdge: [Bool] = []
    private var indexByNumber: [Int: Int] = [:]

    init(_ data: Data) {
        let isText = data.allSatisfy { $0 < 0x80 } || String(data: data, encoding: .utf8) != nil
        var number = 0
        for line in data.split(separator: 0x0A, omittingEmptySubsequences: false) {
            number += 1
            // The same form that a patch has when it is read.
            if isText || line.allSatisfy({ $0 < 0x80 }) { add(line, number) } else { add(Array(DiffParser.text(line).utf8), number) }
        }
        isEdge.append(true)
    }

    init(_ lines: some Sequence<(number: Int, text: String)>) {
        for line in lines { add(line.text.utf8, line.number) }
        isEdge.append(true)
    }

    private mutating func add(_ text: some Collection<UInt8>, _ number: Int) {
        let key = Canonical.line(text)
        guard !key.isEmpty else { return }
        var indent = 0
        for byte in text {
            if byte == 0x20 { indent += 1 } else if byte == 0x09 { indent += 4 } else { break }
        }
        indexByNumber[number] = lines.count
        let first = letters.count
        letters += Canonical.letters(text)
        lines.append(Line(
            number: number, start: bytes.count, end: bytes.count + key.count, letters: first..<letters.count, indent: indent,
            isSignificant: Canonical.isSignificant(key)
        ))
        bytes += key
        isEdge.append(true)
        isEdge.append(contentsOf: repeatElement(false, count: key.count - 1))
        counts[key, default: 0] += 1
    }

    func count(_ line: [UInt8]) -> Int { counts[line] ?? 0 }
    func index(of number: Int) -> Int? { indexByNumber[number] }
    func key(_ index: Int) -> [UInt8] { Array(bytes[lines[index].start..<lines[index].end]) }
    func numbers(of key: [UInt8]) -> [Int] { counts[key] == nil ? [] : lines.indices.filter { self.key($0) == key }.map { lines[$0].number } }

    /// The lines from the first to the last of these numbers.
    func range(of numbers: [Int]) -> ClosedRange<Int>? {
        guard let first = numbers.first.flatMap(index), let last = numbers.last.flatMap(index), first <= last else { return nil }
        return first...last
    }

    /// The nearest lines above and below that say something.
    func neighbours(_ index: Int) -> (above: [UInt8]?, below: [UInt8]?) {
        let above = lines[..<index].lastIndex(where: \.isSignificant), below = lines[(index + 1)...].firstIndex(where: \.isSignificant)
        return (above.map(key), below.map(key))
    }
    func text(_ range: ClosedRange<Int>) -> [UInt8] { Array(bytes[lines[range.lowerBound].start..<lines[range.upperBound].end]) }

    func letters(_ range: ClosedRange<Int>) -> [UInt8] { Array(letters[lines[range.lowerBound].letters.lowerBound..<lines[range.upperBound].letters.upperBound]) }

    /// Whether these lines have a line of the work letter by letter. Where only the line breaks are others, a comma after the
    /// last entry of a list goes with them.
    func hasLetters(_ line: [UInt8], in range: ClosedRange<Int>, isWrapped: Bool) -> Bool {
        var here = letters(range)
        guard isWrapped else { return here == line }
        let comma = UInt8(ascii: ","), closing = [UInt8](")]}".utf8)
        let wanted = line.last == comma ? Array(line.dropLast()) : line
        if Self.contains(here, wanted) { return true }
        for index in here.indices.dropLast().reversed() where here[index] == comma && closing.contains(here[index + 1]) { here.remove(at: index) }
        return Self.contains(here, wanted)
    }

    private static func contains(_ text: [UInt8], _ part: [UInt8]) -> Bool {
        part.isEmpty || memmem(text, text.count, part, part.count) != nil
    }

    /// Where the text stands as whole lines, whatever the line breaks in it are. Part of a longer line is something else.
    func places(of needle: [UInt8]) -> [ClosedRange<Int>] {
        hits(needle, most: .max).filter { isEdge[$0] && isEdge[$0 + needle.count] }.map { index(at: $0)...index(at: $0 + needle.count - 1) }
    }

    /// Counts a line as such, or for longer ones also as text that a formatter wrapped.
    func countWrapped(_ line: [UInt8]) -> Int {
        let whole = count(line)
        return whole > 0 || !Canonical.isDistinctive(line) ? whole : places(of: line).count
    }

    /// The smallest runs of whole lines around these lines that the other text has as whole lines as well. So one line can
    /// have become three, or three can have become one, and the neighbours have to hold the rest of it.
    func same(_ range: ClosedRange<Int>, in other: CanonicalFile, most: Int = 1000) -> [(own: ClosedRange<Int>, other: ClosedRange<Int>)] {
        let start = lines[range.lowerBound].start, stop = lines[range.upperBound].end
        var result: [(own: ClosedRange<Int>, other: ClosedRange<Int>)] = []
        search: for hit in other.hits(text(range), most: most) {
            var low = 0, high = 0
            while !(isEdge[start - low] && other.isEdge[hit - low]) {
                guard start > low, hit > low, bytes[start - low - 1] == other.bytes[hit - low - 1] else { continue search }
                low += 1
            }
            let end = hit + stop - start
            while !(isEdge[stop + high] && other.isEdge[end + high]) {
                guard stop + high < bytes.count, end + high < other.bytes.count, bytes[stop + high] == other.bytes[end + high] else { continue search }
                high += 1
            }
            result.append((index(at: start - low)...index(at: stop + high - 1), other.index(at: hit - low)...other.index(at: end + high - 1)))
        }
        return result.sorted { ($0.own.count, $0.other.lowerBound) < ($1.own.count, $1.other.lowerBound) }
    }

    /// The line that this one belongs to: the nearest one above it that is less far to the right, or a title such as `[server]`.
    func heading(_ index: Int) -> [UInt8]? {
        for above in lines[..<index].indices.reversed() where lines[above].isSignificant {
            if lines[above].indent < lines[index].indent { return key(above) }
            if lines[index].indent == 0, lines[above].indent == 0, bytes[lines[above].start] == UInt8(ascii: "["), bytes[lines[above].end - 1] == UInt8(ascii: "]") {
                return key(above)
            }
        }
        return nil
    }

    private func index(at byte: Int) -> Int {
        var low = 0, high = lines.count - 1
        while low < high {
            let middle = (low + high + 1) / 2
            if lines[middle].start <= byte { low = middle } else { high = middle - 1 }
        }
        return low
    }

    private func hits(_ needle: [UInt8], most: Int) -> [Int] {
        guard !needle.isEmpty, bytes.count >= needle.count else { return [] }
        var found: [Int] = []
        bytes.withUnsafeBufferPointer { haystack in
            needle.withUnsafeBufferPointer { pattern in
                var start = 0
                while found.count < most, start + pattern.count <= haystack.count,
                      let hit = memmem(haystack.baseAddress! + start, haystack.count - start, pattern.baseAddress!, pattern.count) {
                    let position = UnsafePointer(hit.assumingMemoryBound(to: UInt8.self)) - haystack.baseAddress!
                    found.append(position)
                    start = position + 1
                }
            }
        }
        return found
    }
}
