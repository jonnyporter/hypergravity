import Foundation

/// What a piece of code is. Everything else keeps the colour of plain text.
enum CodePart: UInt8, Sendable, CaseIterable {
    case comment, string, keyword, number
    /// The name something is stored under: a key in JSON or YAML, a tag in HTML, a heading.
    case key
}

/// Finds the pieces of code that get a colour, one line at a time. Each line leaves behind how it
/// ended, so that after a letter was typed only its line has to be read again. It does not
/// understand the code: a mistake in it is worth a colour, never a letter.
struct CodeLanguage: Sendable {
    /// How a line ended: what is still open, the innermost in the lowest byte. Nothing is 0.
    typealias End = UInt64

    struct Quote: Sendable {
        var open: [UInt16]
        var close: [UInt16]
        /// What ends the text inside of it for a while, as `${` … `}` in JavaScript.
        var hole: [UInt16] = []
        var hasEscapes = true
        var spansLines = false

        init(_ open: String, _ close: String? = nil, hole: String = "", hasEscapes: Bool = true, spansLines: Bool = false) {
            (self.open, self.close, self.hole) = (Array(open.utf16), Array((close ?? open).utf16), Array(hole.utf16))
            (self.hasEscapes, self.spansLines) = (hasEscapes, spansLines)
        }
    }

    enum Kind: Sendable { case code, data, tags, prose }

    let name: String
    var kind = Kind.code
    fileprivate(set) var keywords: Set<CodeWord> = []
    fileprivate(set) var values: Set<CodeWord> = []
    var lineComments: [[UInt16]] = []
    var blockOpen: [UInt16] = []
    var blockClose: [UInt16] = []
    var blocksNest = false
    var quotes: [Quote] = []
    /// `#` is only a comment behind a space, as in a shell.
    var commentNeedsSpace = false
    var ignoresCase = false
    /// A slash can open a pattern, which may hold quotes.
    var hasPatterns = false
    /// Letters that belong to words here.
    var wordLetters: [UInt16] = [95, 36]
    /// A word behind `@` is an attribute.
    var hasAttributes = true

    static let longest = 2000

    // MARK: - Reading a line

    /// - Parameters:
    ///   - line: its letters, without the line break.
    ///   - end: how the line before ended, and afterwards how this one did.
    ///   - add: gets each piece, from left to right.
    func read(_ line: UnsafeBufferPointer<UInt16>, _ end: inout End, _ add: (Range<Int>, CodePart) -> Void) {
        guard line.count <= Self.longest else { return }
        switch kind {
        case .code: readCode(line, 0..<line.count, &end, add)
        case .data: readData(line, &end, add)
        case .tags: readTags(line, &end, add)
        case .prose: readProse(line, &end, add)
        }
    }

    // What the lowest byte of `End` says: a kind in the upper three bits, a number below.
    private static let inComment: End = 1 << 5, inQuote: End = 2 << 5, inHole: End = 3 << 5, inTag: End = 4 << 5, inOther: End = 5 << 5

    private func readCode(_ line: UnsafeBufferPointer<UInt16>, _ range: Range<Int>, _ end: inout End, _ add: (Range<Int>, CodePart) -> Void) {
        var at = range.lowerBound
        let stop = range.upperBound
        /// The last letter that was no space, to tell a pattern from a division.
        var before: UInt16 = 0
        var wasKeyword = false

        func isHere(_ letters: [UInt16], _ place: Int) -> Bool {
            guard !letters.isEmpty, place + letters.count <= stop else { return false }
            for index in 0..<letters.count where line[place + index] != letters[index] { return false }
            return true
        }

        while at < stop || end != 0 {
            let open = end & 0xFF, number = Int(open & 31)
            if open & 0xE0 == Self.inComment {
                let from = at
                var depth = number
                while at < stop, depth > 0 {
                    if isHere(blockClose, at) {
                        (at, depth) = (at + blockClose.count, depth - 1)
                    } else if blocksNest, isHere(blockOpen, at) {
                        (at, depth) = (at + blockOpen.count, min(depth + 1, 31))
                    } else {
                        at += 1
                    }
                }
                if at > from { add(from..<at, .comment) }
                guard depth == 0 else {
                    end = end & ~0xFF | Self.inComment | End(depth)
                    return
                }
                end >>= 8
                continue
            }
            if open & 0xE0 == Self.inQuote, number < quotes.count {
                let quote = quotes[number]
                let from = at
                var isOpen = true
                while at < stop {
                    if quote.hasEscapes, line[at] == 92, !isHere(quote.hole, at) {
                        at = min(at + 2, stop)
                    } else if isHere(quote.hole, at) {
                        at += quote.hole.count
                        end = end << 8 | Self.inHole | 1
                        break
                    } else if isHere(quote.close, at) {
                        at += quote.close.count
                        end >>= 8
                        isOpen = false
                        break
                    } else {
                        at += 1
                    }
                }
                if at > from { add(from..<at, .string) }
                before = 34
                if at == stop, isOpen { return closeWhatEndsWithTheLine(&end) }
                continue
            }
            guard at < stop else { break }

            let letter = line[at]
            if open & 0xE0 == Self.inHole {
                // Back to the text around it with the bracket that closes the hole.
                let (up, down): (UInt16, UInt16) = Self.holeBrackets(quotes, end)
                if letter == up {
                    end = end & ~0xFF | Self.inHole | End(min(number + 1, 31))
                } else if letter == down {
                    if number <= 1 {
                        end >>= 8
                        add(at..<at + 1, .string)
                        at += 1
                        continue
                    }
                    end = end & ~0xFF | Self.inHole | End(number - 1)
                }
            }
            if letter == 32 || letter == 9 {
                at += 1
                continue
            }
            if lineComments.contains(where: { isHere($0, at) }), !commentNeedsSpace || at == range.lowerBound || Self.isSpace(line[at - 1]) {
                add(at..<stop, .comment)
                at = stop
                break
            }
            if isHere(blockOpen, at) {
                add(at..<at + blockOpen.count, .comment)
                at += blockOpen.count
                end = end << 8 | Self.inComment | 1
                continue
            }
            if let index = quotes.firstIndex(where: { isHere($0.open, at) }) {
                add(at..<at + quotes[index].open.count, .string)
                at += quotes[index].open.count
                end = end << 8 | Self.inQuote | End(index)
                continue
            }
            if hasPatterns, letter == 47, wasKeyword || before == 0 || Self.beforePattern.contains(before), let close = patternEnd(line, at, stop) {
                add(at..<close, .string)
                (at, before, wasKeyword) = (close, 47, false)
                continue
            }
            if Self.isDigit(letter) {
                let from = at
                at += 1
                while at < stop, isWordLetter(line[at]) || (line[at] == 46 && at + 1 < stop && Self.isDigit(line[at + 1])) { at += 1 }
                add(from..<at, .number)
                (before, wasKeyword) = (48, false)
                continue
            }
            if isWordLetter(letter) || (letter == 64 && hasAttributes) {
                let from = at
                at += 1
                while at < stop, isWordLetter(line[at]) { at += 1 }
                let word = CodeWord(UnsafeBufferPointer(rebasing: line[from..<at]), ignoresCase: ignoresCase)
                wasKeyword = false
                if letter == 64 {
                    if at > from + 1 { add(from..<at, .keyword) }
                } else if before == 46 {
                    // A name behind a dot is a name, whatever it is called.
                } else if keywords.contains(word) {
                    add(from..<at, .keyword)
                    wasKeyword = true
                } else if values.contains(word) {
                    add(from..<at, .number)
                }
                before = 97
                continue
            }
            (before, wasKeyword) = (letter, false)
            at += 1
        }
        closeWhatEndsWithTheLine(&end)
    }

    /// A text that nobody closed ends with its line, unless it may go on.
    private func closeWhatEndsWithTheLine(_ end: inout End) {
        while end != 0 {
            let open = end & 0xFF
            if open & 0xE0 == Self.inQuote, Int(open & 31) < quotes.count, !quotes[Int(open & 31)].spansLines { end >>= 8; continue }
            if open & 0xE0 == Self.inHole {
                let outer = end >> 8 & 0xFF
                if outer & 0xE0 == Self.inQuote, Int(outer & 31) < quotes.count, !quotes[Int(outer & 31)].spansLines { end >>= 16; continue }
            }
            return
        }
    }

    private static func holeBrackets(_ quotes: [Quote], _ end: End) -> (UInt16, UInt16) {
        let outer = Int(end >> 8 & 31)
        return outer < quotes.count && quotes[outer].hole.last == 40 ? (40, 41) : (123, 125)
    }

    /// `( , = : [ ! & | ? { } ; + - * % < > ~ ^`
    private static let beforePattern: Set<UInt16> = Set("(,=:[!&|?{};+-*%<>~^".utf16)

    private func patternEnd(_ line: UnsafeBufferPointer<UInt16>, _ start: Int, _ stop: Int) -> Int? {
        var at = start + 1, isInSet = false
        while at < stop {
            switch line[at] {
            case 92: at += 1
            case 91: isInSet = true
            case 93: isInSet = false
            case 47 where !isInSet:
                at += 1
                while at < stop, isWordLetter(line[at]) { at += 1 }
                return at
            default: break
            }
            at += 1
        }
        return nil
    }

    // MARK: - JSON, YAML, TOML and the like

    /// A name before a colon or an equals sign is a key.
    private func readData(_ line: UnsafeBufferPointer<UInt16>, _ end: inout End, _ add: (Range<Int>, CodePart) -> Void) {
        guard end == 0 else { return readCode(line, 0..<line.count, &end, add) }
        var at = 0
        while at < line.count, Self.isSpace(line[at]) || line[at] == 45 && at + 1 < line.count && Self.isSpace(line[at + 1]) { at += 1 }
        guard at < line.count else { return }
        let isComment = lineComments.contains { $0.count <= line.count - at && zip($0, line[at...]).allSatisfy(==) }
        if isComment { return add(at..<line.count, .comment) }
        // [section]
        if line[at] == 91, name == "toml", let close = line.lastIndex(of: 93) {
            add(at..<close + 1, .key)
            return readCode(line, close + 1..<line.count, &end, add)
        }
        var from = at
        while from < line.count {
            guard let key = keyEnd(line, from) else { break }
            add(key.name, .key)
            from = key.next
            // More than one of them in a line, as in { "a": 1, "b": 2 }.
            guard name == "json" else { break }
            var next = from, isText = false
            while next < line.count, isText || line[next] != 44 {
                if line[next] == 92 { next += 1 } else if line[next] == 34 { isText.toggle() }
                next += 1
            }
            next = min(next + 1, line.count)
            readCode(line, from..<next, &end, add)
            from = next
            if end != 0 { break }
        }
        if from < line.count { readCode(line, from..<line.count, &end, add) }
    }

    private func keyEnd(_ line: UnsafeBufferPointer<UInt16>, _ start: Int) -> (name: Range<Int>, next: Int)? {
        var at = start
        while at < line.count, Self.isSpace(line[at]) || line[at] == 123 || line[at] == 91 || line[at] == 44 { at += 1 }
        guard at < line.count else { return nil }
        let from = at
        if line[at] == 34 || line[at] == 39 {
            let quote = line[at]
            at += 1
            while at < line.count, line[at] != quote { at += line[at] == 92 ? 2 : 1 }
            guard at < line.count else { return nil }
            at += 1
        } else {
            guard name != "json" else { return nil }
            while at < line.count, isWordLetter(line[at]) || line[at] == 46 || line[at] == 47 || (line[at] == 32 && name == "env") { at += 1 }
            guard at > from else { return nil }
        }
        let name = from..<at
        while at < line.count, line[at] == 32 { at += 1 }
        guard at < line.count, line[at] == 58 || line[at] == 61 else { return nil }
        // In YAML a colon needs a space behind it, else it is part of the value.
        if self.name == "yaml", line[at] == 58, at + 1 < line.count, !Self.isSpace(line[at + 1]) { return nil }
        return (name, at + 1)
    }

    // MARK: - HTML and XML

    private func readTags(_ line: UnsafeBufferPointer<UInt16>, _ end: inout End, _ add: (Range<Int>, CodePart) -> Void) {
        var at = 0
        func isHere(_ letters: [UInt16], _ place: Int) -> Bool {
            place + letters.count <= line.count && !letters.indices.contains { line[place + $0] | 32 != letters[$0] | 32 }
        }
        while at < line.count {
            let open = end & 0xFF
            if open & 0xE0 == Self.inOther {
                // Another language inside of this one, up to </script> or </style>.
                let inner = Self.inner[Int(open & 31) % Self.inner.count]
                let close = (at..<line.count).first { isHere(inner.close, $0) } ?? line.count
                var innerEnd = end >> 8
                inner.language.readCode(line, at..<close, &innerEnd, add)
                at = close
                if close < line.count { end = 0 } else { end = innerEnd << 8 | open }
                if at < line.count { continue }
                return
            }
            if open & 0xE0 == Self.inComment {
                let close = (at..<line.count).first { isHere(blockClose, $0) }.map { $0 + blockClose.count } ?? line.count
                add(at..<close, .comment)
                if close < line.count || isHere(blockClose, max(at, close - blockClose.count)) { end = 0 }
                at = close
                continue
            }
            if open & 0xE0 == Self.inTag {
                let letter = line[at]
                if letter == 62 {
                    add(at..<at + 1, .key)
                    at += 1
                    let which = Int(open & 31)
                    end = which > 0 ? Self.inOther | End(which - 1) : 0
                } else if letter == 34 || letter == 39 {
                    let close = line[(at + 1)...].firstIndex(of: letter).map { $0 + 1 } ?? line.count
                    add(at..<close, .string)
                    at = close
                } else if letter == 47 {
                    add(at..<at + 1, .key)
                    at += 1
                } else {
                    at += 1
                }
                continue
            }
            if isHere(blockOpen, at) {
                end = Self.inComment | 1
                continue
            }
            if line[at] == 60, at + 1 < line.count, Self.isLetter(line[at + 1]) || line[at + 1] == 47 || line[at + 1] == 33 || line[at + 1] == 63 {
                let from = at
                at += 2
                while at < line.count, isWordLetter(line[at]) || line[at] == 58 || line[at] == 46 { at += 1 }
                add(from..<at, .key)
                let which = Self.inner.firstIndex { isHere($0.open, from) && at - from == $0.open.count }.map { $0 + 1 } ?? 0
                end = Self.inTag | End(which)
                continue
            }
            at += 1
        }
    }

    private static let inner: [(open: [UInt16], close: [UInt16], language: CodeLanguage)] = [
        (Array("<script".utf16), Array("</script".utf16), named("js")!), (Array("<style".utf16), Array("</style".utf16), named("css")!),
    ]

    // MARK: - Markdown

    private func readProse(_ line: UnsafeBufferPointer<UInt16>, _ end: inout End, _ add: (Range<Int>, CodePart) -> Void) {
        var at = 0
        while at < line.count, Self.isSpace(line[at]) { at += 1 }
        let isFence = at + 2 < line.count && (line[at] == 96 || line[at] == 126) && line[at + 1] == line[at] && line[at + 2] == line[at]
        if end & 0xE0 == Self.inOther {
            if isFence {
                end = 0
                return add(at..<line.count, .comment)
            }
            let which = Int(end & 31)
            guard which < Self.fenced.count else { return }
            var inner = end >> 8
            Self.fenced[which].read(line, &inner, add)
            end = inner << 8 | end & 0xFF
            return
        }
        guard at < line.count else { return }
        if isFence {
            var from = at + 3
            while from < line.count, line[from] == line[at] { from += 1 }
            let word = String(decoding: line[from...].prefix { isWordLetter($0) }, as: UTF16.self)
            let which = Self.named(word).flatMap { found in Self.fenced.firstIndex { $0.name == found.name } } ?? 31
            end = Self.inOther | End(which)
            return add(at..<line.count, .comment)
        }
        if line[at] == 35, let space = line[at...].firstIndex(where: { $0 != 35 }), space - at <= 6, Self.isSpace(line[space]) {
            return add(at..<line.count, .key)
        }
        if line[at] == 62 { return add(at..<line.count, .comment) }
        // `code`, and nothing else in a text that is meant to be read.
        while at < line.count {
            if line[at] == 96, let close = line[(at + 1)...].firstIndex(of: 96) {
                add(at..<close + 1, .string)
                at = close + 1
            } else {
                at += 1
            }
        }
    }

    private static let fenced: [CodeLanguage] = all.filter { $0.kind != .prose }.prefix(31).map { $0 }

    // MARK: - Letters

    fileprivate static func isSpace(_ letter: UInt16) -> Bool { letter == 32 || letter == 9 }
    fileprivate static func isDigit(_ letter: UInt16) -> Bool { letter >= 48 && letter <= 57 }
    fileprivate static func isLetter(_ letter: UInt16) -> Bool { (letter | 32) >= 97 && (letter | 32) <= 122 }

    private func isWordLetter(_ letter: UInt16) -> Bool {
        Self.isLetter(letter) || Self.isDigit(letter) || letter > 127 || wordLetters.contains(letter)
    }
}

/// A word of up to 16 letters as two numbers, so that looking it up costs nothing.
struct CodeWord: Hashable, Sendable {
    private var parts = SIMD2<UInt64>(0, 0)

    init(_ letters: UnsafeBufferPointer<UInt16>, ignoresCase: Bool) {
        guard letters.count <= 16, letters.allSatisfy({ $0 < 128 }) else { return }
        for (index, letter) in letters.enumerated() {
            let small = ignoresCase && letter >= 65 && letter <= 90 ? letter | 32 : letter
            parts[index / 8] |= UInt64(small) << UInt64(index % 8 * 8)
        }
    }

    static func words(_ text: String) -> Set<CodeWord> {
        Set(text.split(separator: " ").map { word in
            Array(word.utf16).withUnsafeBufferPointer { CodeWord($0, ignoresCase: false) }
        })
    }
}

// MARK: - The languages

extension CodeLanguage {
    private init(_ name: String, _ kind: Kind = .code, _ keywords: String = "", values: String = "true false null", line: [String] = ["//"],
                 block: (String, String)? = ("/*", "*/"), _ quotes: [Quote] = [Quote("\""), Quote("'")], _ change: (inout CodeLanguage) -> Void = { _ in }) {
        self.name = name
        self.kind = kind
        self.keywords = CodeWord.words(keywords)
        self.values = CodeWord.words(values)
        lineComments = line.map { Array($0.utf16) }
        if let block { (blockOpen, blockClose) = (Array(block.0.utf16), Array(block.1.utf16)) }
        self.quotes = quotes
        change(&self)
    }

    private static let script = "as async await break case catch class const continue debugger default delete do else enum export extends finally for from function get if implements import in infer instanceof interface keyof let namespace new of package private protected public readonly return satisfies set static super switch this throw try type typeof var void while with yield abstract declare is"
    private static let cLike = "alignas auto bool break case catch char class const constexpr continue decltype default delete do double else enum explicit extern final float for friend goto if inline int long namespace new noexcept operator override private protected public register return short signed sizeof static struct switch template this throw try typedef typename union unsigned using virtual void volatile while"

    static let all: [CodeLanguage] = [
        CodeLanguage(
            "swift", .code,
            "actor any as associatedtype async await borrowing break case catch class consuming continue convenience default defer deinit didSet do dynamic else enum extension fallthrough fileprivate final for func get guard if import in indirect infix init inout internal is isolated lazy let macro mutating nonisolated nonmutating open operator optional override package postfix precedencegroup prefix private protocol public repeat required rethrows return self Self sending set some static struct subscript super switch throw throws try typealias unowned var weak where while willSet",
            values: "true false nil",
            [Quote("\"\"\"", hole: "\\(", spansLines: true), Quote("#\"", "\"#", hasEscapes: false), Quote("\"", hole: "\\(")]
        ) { $0.blocksNest = true; $0.wordLetters = [95] },
        CodeLanguage(
            "py", .code,
            "and as assert async await break case class continue def del elif else except finally for from global if import in is lambda match nonlocal not or pass raise return self try type while with yield",
            values: "True False None", line: ["#"], block: nil,
            [Quote("\"\"\"", spansLines: true), Quote("'''", spansLines: true), Quote("\""), Quote("'")]
        ),
        CodeLanguage("js", .code, script, values: "true false null undefined NaN Infinity", [Quote("`", hole: "${", spansLines: true), Quote("\""), Quote("'")]) {
            $0.hasPatterns = true
        },
        CodeLanguage("json", .data, "", [Quote("\"")]),
        CodeLanguage("yaml", .data, "", values: "true false null yes no on off True False", line: ["#"], block: nil) {
            $0.commentNeedsSpace = true; $0.wordLetters = [95, 45, 36, 42, 38]
        },
        CodeLanguage(
            "toml", .data, "", values: "true false", line: ["#", ";"], block: nil,
            [Quote("\"\"\"", spansLines: true), Quote("'''", hasEscapes: false, spansLines: true), Quote("\""), Quote("'", hasEscapes: false)]
        ) { $0.wordLetters = [95, 45]; $0.commentNeedsSpace = true },
        CodeLanguage("env", .data, "", values: "true false", line: ["#"], block: nil) { $0.commentNeedsSpace = true; $0.hasAttributes = false },
        CodeLanguage(
            "sh", .code,
            "alias break case cd continue declare do done echo elif else esac eval exec exit export fi for function if in local read readonly return set shift source then trap unset until while",
            values: "true false", line: ["#"], block: nil
        ) { $0.commentNeedsSpace = true; $0.wordLetters = [95, 45]; $0.hasAttributes = false },
        CodeLanguage("html", .tags, "", line: [], block: ("<!--", "-->")) { $0.wordLetters = [95, 45] },
        CodeLanguage("css", .code, "important media import keyframes supports font-face layer container include mixin extend use if else each for function return", values: "none auto inherit initial unset") {
            $0.wordLetters = [95, 45]
        },
        CodeLanguage("md", .prose, "", line: [], block: nil, []),
        CodeLanguage(
            "go", .code,
            "any bool break byte case chan const continue default defer else error fallthrough float32 float64 for func go goto if import int int32 int64 interface map package range return rune select string struct switch type uint uint32 uint64 var",
            values: "true false nil iota", [Quote("`", hasEscapes: false, spansLines: true), Quote("\""), Quote("'")]
        ),
        CodeLanguage(
            "rs", .code,
            "as async await break const continue crate dyn else enum extern fn for if impl in let loop macro match mod move mut pub ref return self Self static struct super trait type unsafe use where while",
            values: "true false None", [Quote("r#\"", "\"#", hasEscapes: false, spansLines: true), Quote("\"", spansLines: true)]
        ) { $0.blocksNest = true; $0.wordLetters = [95] },
        CodeLanguage(
            "rb", .code,
            "alias and begin break case class def defined do else elsif end ensure for if in module next not or redo rescue retry return self super then undef unless until when while yield require attr_accessor attr_reader private",
            values: "true false nil", line: ["#"], block: nil, [Quote("\"", hole: "#{"), Quote("'")]
        ) { $0.wordLetters = [95, 63] },
        CodeLanguage(
            "php", .code,
            "abstract and array as break callable case catch class clone const continue declare default do echo else elseif enum extends final finally fn for foreach function global if implements include instanceof interface match namespace new or private protected public readonly require require_once return static switch throw trait try use var while yield",
            line: ["//", "#"]
        ),
        CodeLanguage("c", .code, cLike + " include define ifdef ifndef endif elif pragma undef nil self interface implementation property end selector", values: "true false NULL nullptr YES NO") {
            $0.wordLetters = [95]
        },
        CodeLanguage(
            "java", .code,
            "abstract as boolean break byte case catch char class companion const constructor continue data default do double else enum extends final finally float for fun if implements import in init inline instanceof int interface internal is lateinit long native new object open override package private protected public record return sealed short static super suspend switch synchronized this throw throws transient try typealias val var void volatile when where while yield",
            [Quote("\"\"\"", spansLines: true), Quote("\""), Quote("'")]
        ),
        CodeLanguage(
            "cs", .code,
            "abstract as async await base bool break byte case catch char checked class const continue decimal default delegate do double else enum event explicit extern finally fixed float for foreach get if implicit in int interface internal is lock long namespace new object operator out override params partial private protected public readonly record ref return sbyte sealed set short sizeof static string struct switch this throw try typeof uint ulong unsafe ushort using var virtual void volatile where while yield",
            [Quote("@\"", "\"", hasEscapes: false, spansLines: true), Quote("\""), Quote("'")]
        ),
        CodeLanguage(
            "gd", .code,
            "and as assert await break breakpoint class class_name const continue elif else enum extends for func if in is match not or pass return self signal static super var void while",
            values: "true false null PI TAU INF NAN", line: ["#"], block: nil, [Quote("\"\"\"", spansLines: true), Quote("\""), Quote("'")]
        ),
        CodeLanguage(
            "sql", .code,
            "add all alter and as asc begin between by cascade case check column commit constraint create cross default delete desc distinct drop else end exists foreign from full group having if in index inner insert into is join key left like limit not offset on or order outer primary references returning right rollback select set table then transaction union unique update using values view when where with",
            line: ["--"], [Quote("'", hasEscapes: false, spansLines: true), Quote("\"")]
        ) { $0.ignoresCase = true },
        CodeLanguage(
            "docker", .code, "add arg as cmd copy entrypoint env expose from healthcheck label maintainer onbuild run shell stopsignal user volume workdir",
            values: "", line: ["#"], block: nil
        ) { $0.ignoresCase = true; $0.commentNeedsSpace = true; $0.wordLetters = [95, 45] },
        CodeLanguage("make", .code, "define else endef endif export ifdef ifeq ifndef ifneq include override unexport", values: "", line: ["#"], block: nil) {
            $0.wordLetters = [95, 45]
        },
        CodeLanguage(
            "lua", .code, "and break do else elseif end for function goto if in local not or repeat return then until while", values: "true false nil",
            line: ["--"], block: ("--[[", "]]"), [Quote("[[", "]]", hasEscapes: false, spansLines: true), Quote("\""), Quote("'")]
        ),
        CodeLanguage(
            "hcl", .code, "data dynamic for for_each in locals module output provider resource terraform variable if else", line: ["#", "//"]
        ) { $0.wordLetters = [95, 45] },
        CodeLanguage(
            "metal", .code, cLike + " constant device fragment half half2 half3 half4 float2 float3 float4 float4x4 uint uint2 kernel sampler texture2d thread threadgroup vertex vec2 vec3 vec4 mat3 mat4 uniform varying in out inout layout",
            values: "true false"
        ),
    ]

    private static let byName: [String: CodeLanguage] = {
        let names: [String: String] = [
            "swift": "swift", "py": "py pyi python python3 pyw", "js": "js mjs cjs jsx ts tsx mts cts javascript typescript",
            "json": "json jsonc json5 webmanifest resolved ipynb jsonl", "yaml": "yaml yml", "toml": "toml ini cfg conf properties editorconfig gitconfig godot tscn tres import",
            "env": "env envrc", "sh": "sh bash zsh fish shell console zshrc bashrc profile zprofile command", "html": "html htm xml svg plist vue svelte xhtml storyboard xib entitlements xcscheme",
            "css": "css scss sass less", "md": "md markdown mdx", "go": "go", "rs": "rs rust ron", "rb": "rb ruby gemfile rakefile podfile fastfile brewfile podspec gemspec",
            "php": "php", "c": "c h cc cpp cxx hpp hh m mm ino", "java": "java kt kts kotlin scala groovy gradle dart", "cs": "cs csharp",
            "gd": "gd gdscript", "sql": "sql", "docker": "dockerfile containerfile", "make": "makefile mk gnumakefile justfile", "lua": "lua",
            "hcl": "tf hcl tfvars", "metal": "metal glsl frag vert wgsl hlsl gdshader shader",
        ]
        var found: [String: CodeLanguage] = [:]
        for language in all { for name in (names[language.name] ?? "").split(separator: " ") { found[String(name)] = language } }
        return found
    }()

    /// By what stands behind the three signs that open code in a conversation.
    static func named(_ name: String) -> CodeLanguage? { byName[name.lowercased()] }

    static func of(path: String) -> CodeLanguage? {
        let name = (path as NSString).lastPathComponent.lowercased()
        if name.hasPrefix(".env") || name.hasSuffix(".env") { return byName["env"] }
        if name.hasPrefix("dockerfile") { return byName["dockerfile"] }
        let ending = (name as NSString).pathExtension
        return byName[ending.isEmpty ? name.trimmingCharacters(in: ["."]) : ending] ?? byName[name]
    }
}
