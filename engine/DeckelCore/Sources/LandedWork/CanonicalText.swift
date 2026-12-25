import Darwin
import Foundation

/// Text without what a formatter changes: spacing, line breaks, commas, semicolons and quote style.
enum Canonical {
    static func line(_ text: String) -> [UInt8] {
        var result: [UInt8] = []
        result.reserveCapacity(text.utf8.count)
        for byte in text.utf8 { if let kept = reduce(byte) { result.append(kept) } }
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

/// One file in canonical form, with its lines counted.
struct CanonicalFile: Sendable {
    private var bytes: [UInt8] = []
    /// `gaps[i]` is true when something was left out right before `bytes[i]`, so a word can start or end there.
    private var gaps: [Bool] = []
    private(set) var counts: [[UInt8]: Int] = [:]

    init(_ data: Data) {
        bytes.reserveCapacity(data.count)
        gaps.reserveCapacity(data.count + 1)
        var line: [UInt8] = []
        var pendingGap = true
        func endLine(_ counts: inout [[UInt8]: Int]) {
            if !line.isEmpty { counts[line, default: 0] += 1 }
            line.removeAll(keepingCapacity: true)
        }
        for byte in data {
            guard let kept = Canonical.reduce(byte) else {
                pendingGap = true
                if byte == 0x0A { endLine(&counts) }
                continue
            }
            bytes.append(kept)
            gaps.append(pendingGap)
            pendingGap = false
            line.append(kept)
        }
        endLine(&counts)
        gaps.append(true)
    }

    func count(_ line: [UInt8]) -> Int { counts[line] ?? 0 }

    /// How often `needle` appears, whatever the line breaks are, but never as part of a longer word or number.
    func occurrences(of needle: [UInt8]) -> Int {
        guard let first = needle.first, let last = needle.last, bytes.count >= needle.count else { return 0 }
        var found = 0
        bytes.withUnsafeBufferPointer { haystack in
            needle.withUnsafeBufferPointer { pattern in
                var start = 0
                while start + pattern.count <= haystack.count,
                      let hit = memmem(haystack.baseAddress! + start, haystack.count - start, pattern.baseAddress!, pattern.count) {
                    let position = UnsafePointer(hit.assumingMemoryBound(to: UInt8.self)) - haystack.baseAddress!
                    let end = position + pattern.count
                    let startsClean = gaps[position] || !Canonical.isWord(first) || !Canonical.isWord(haystack[position - 1])
                    let endsClean = gaps[end] || !Canonical.isWord(last) || !Canonical.isWord(haystack[end])
                    if startsClean && endsClean { found += 1 }
                    start = position + 1
                }
            }
        }
        return found
    }

    /// Counts a line as such, or for longer ones as text that a formatter may have wrapped.
    func countWrapped(_ line: [UInt8]) -> Int {
        let whole = count(line)
        return whole > 0 || !Canonical.isDistinctive(line) ? whole : occurrences(of: line)
    }
}
