import Foundation

enum MathSegment: Equatable, Hashable, Sendable {
    case text(String)
    case inlineMath(String)
    case displayMath(String)
}

/// Splits text into plain text, inline math (`$...$`, `\(...\)`), and display math
/// (`$$...$$`, `\[...\]`) while keeping currency, code, escaped delimiters, and
/// incomplete streaming expressions plain.
enum MathParser {
    private enum SearchOutcome {
        case found(String.Index)
        case blankLine
        case eof
    }

    static func split(_ input: String) -> [MathSegment] {
        guard !input.isEmpty else { return [] }
        guard input.contains("$") || input.contains("\\(") || input.contains("\\[") else {
            return [.text(input)]
        }

        var segments: [MathSegment] = []
        var textStart = input.startIndex
        var cursor = input.startIndex
        var atLineStart = true
        var noClosingDoubleDollar = false
        var noClosingBracket = false
        var noClosingParen = false
        var unclosedBacktickLengths: Set<Int> = []

        func flushText(upTo end: String.Index) {
            guard textStart < end else { return }
            appendText(String(input[textStart..<end]), to: &segments)
            textStart = end
        }

        while cursor < input.endIndex {
            if atLineStart, let fenceEnd = matchFencedCodeBlock(from: cursor, in: input) {
                cursor = fenceEnd
                atLineStart = true
                continue
            }

            let ch = input[cursor]

            if ch == "`" {
                let outcome = skipInlineCodeSpan(
                    from: cursor,
                    in: input,
                    unclosedBacktickLengths: &unclosedBacktickLengths
                )
                cursor = outcome.nextCursor
                atLineStart = false
                continue
            }

            if ch == "\\" {
                let next = input.index(after: cursor)
                guard next < input.endIndex else {
                    cursor = next
                    atLineStart = false
                    break
                }
                let escaped = input[next]
                if escaped == "[" {
                    if !noClosingBracket {
                        let bodyStart = input.index(after: next)
                        switch searchClosingSlash(
                            closing: "]",
                            from: bodyStart,
                            in: input,
                            unclosedBacktickLengths: &unclosedBacktickLengths
                        ) {
                        case let .found(closeStart):
                            let body = input[bodyStart..<closeStart].trimmingCharacters(in: .whitespacesAndNewlines)
                            if !body.isEmpty {
                                flushText(upTo: cursor)
                                segments.append(.displayMath(body))
                                cursor = input.index(closeStart, offsetBy: 2)
                                textStart = cursor
                                atLineStart = false
                                continue
                            }
                            cursor = input.index(closeStart, offsetBy: 2)
                            atLineStart = false
                            continue
                        case .blankLine:
                            break
                        case .eof:
                            noClosingBracket = true
                        }
                    }
                    cursor = input.index(after: next)
                    atLineStart = false
                    continue
                }
                if escaped == "(" {
                    if !noClosingParen {
                        let bodyStart = input.index(after: next)
                        switch searchClosingSlash(
                            closing: ")",
                            from: bodyStart,
                            in: input,
                            unclosedBacktickLengths: &unclosedBacktickLengths
                        ) {
                        case let .found(closeStart):
                            let body = input[bodyStart..<closeStart].trimmingCharacters(in: .whitespacesAndNewlines)
                            if !body.isEmpty {
                                flushText(upTo: cursor)
                                segments.append(.inlineMath(body))
                                cursor = input.index(closeStart, offsetBy: 2)
                                textStart = cursor
                                atLineStart = false
                                continue
                            }
                            cursor = input.index(closeStart, offsetBy: 2)
                            atLineStart = false
                            continue
                        case .blankLine:
                            break
                        case .eof:
                            noClosingParen = true
                        }
                    }
                    cursor = input.index(after: next)
                    atLineStart = false
                    continue
                }
                // Skip escaped pairs so `\\$x$` opens math while `\$x$` and `\\(x\)` stay plain.
                cursor = input.index(after: next)
                atLineStart = escaped.isNewline
                continue
            }

            if ch == "$" {
                let next = input.index(after: cursor)
                if next < input.endIndex, input[next] == "$" {
                    if !noClosingDoubleDollar {
                        let bodyStart = input.index(after: next)
                        switch findClosingDoubleDollar(
                            from: bodyStart,
                            in: input,
                            unclosedBacktickLengths: &unclosedBacktickLengths
                        ) {
                        case let .found(closeStart):
                            let body = input[bodyStart..<closeStart].trimmingCharacters(in: .whitespacesAndNewlines)
                            if !body.isEmpty {
                                flushText(upTo: cursor)
                                segments.append(.displayMath(body))
                                cursor = input.index(closeStart, offsetBy: 2)
                                textStart = cursor
                                atLineStart = false
                                continue
                            }
                            cursor = input.index(closeStart, offsetBy: 2)
                            atLineStart = false
                            continue
                        case .blankLine:
                            break
                        case .eof:
                            noClosingDoubleDollar = true
                        }
                    }
                    cursor = input.index(after: next)
                    atLineStart = false
                    continue
                }

                if canOpenSingleDollar(at: cursor, in: input),
                   let closeIdx = findClosingSingleDollar(
                       from: next,
                       openingAt: cursor,
                       in: input,
                       unclosedBacktickLengths: &unclosedBacktickLengths,
                       checkCurrencyPrefix: true
                   ) {
                    let body = input[next..<closeIdx].trimmingCharacters(in: .whitespacesAndNewlines)
                    if !body.isEmpty {
                        flushText(upTo: cursor)
                        segments.append(.inlineMath(body))
                        cursor = input.index(after: closeIdx)
                        textStart = cursor
                        atLineStart = false
                        continue
                    }
                }
                cursor = next
                atLineStart = false
                continue
            }

            atLineStart = ch.isNewline
            cursor = input.index(after: cursor)
        }

        flushText(upTo: input.endIndex)
        return segments
    }

    private static func appendText(_ chunk: String, to segments: inout [MathSegment]) {
        guard !chunk.isEmpty else { return }
        if case let .text(existing) = segments.last {
            segments[segments.count - 1] = .text(existing + chunk)
        } else {
            segments.append(.text(chunk))
        }
    }

    private static func canOpenSingleDollar(at index: String.Index, in input: String) -> Bool {
        let next = input.index(after: index)
        guard next < input.endIndex, !input[next].isWhitespace else { return false }
        if index > input.startIndex {
            let prev = input[input.index(before: index)]
            if prev.isASCII && (prev.isLetter || prev.isNumber) {
                return false
            }
        }
        return true
    }

    private static func isValidSingleDollarCloser(
        at closeIdx: String.Index,
        openingAt openIdx: String.Index,
        in input: String,
        unclosedBacktickLengths: inout Set<Int>,
        checkCurrencyPrefix: Bool
    ) -> Bool {
        let prev = input[input.index(before: closeIdx)]
        // Reject whitespace, opening delimiters, and dashes so currency never captures adjacent math.
        if prev.isWhitespace || prev == "(" || prev == "[" || prev == "{"
            || prev == "\"" || prev == "“" || prev == "‘" || prev == "–" || prev == "\u{2014}" {
            return false
        }
        let after = input.index(after: closeIdx)
        if after < input.endIndex {
            let next = input[after]
            if next == "$" || (next.isASCII && next.isNumber) {
                return false
            }
        }
        if checkCurrencyPrefix {
            let afterOpen = input.index(after: openIdx)
            let body = input[afterOpen..<closeIdx]
            let isCurrencyBoundary = looksLikeCurrencyRangePrefix(body)
                || isOpeningEmphasisOrQuoteBeforeMath(
                    prev: prev,
                    closeIdx: closeIdx,
                    afterOpen: afterOpen,
                    in: input
                )
            if isCurrencyBoundary,
               canOpenSingleDollar(at: closeIdx, in: input),
               findClosingSingleDollar(
                   from: after,
                   openingAt: closeIdx,
                   in: input,
                   unclosedBacktickLengths: &unclosedBacktickLengths,
                   checkCurrencyPrefix: false
               ) != nil {
                return false
            }
        }
        return true
    }

    private static func isOpeningEmphasisOrQuoteBeforeMath(
        prev: Character,
        closeIdx: String.Index,
        afterOpen: String.Index,
        in input: String
    ) -> Bool {
        guard prev == "*" || prev == "_" || prev == "~" || prev == "'" else {
            return false
        }
        var runStart = input.index(before: closeIdx)
        while runStart > afterOpen, input[input.index(before: runStart)] == prev {
            runStart = input.index(before: runStart)
        }
        if runStart == input.startIndex {
            return true
        }
        let before = input[input.index(before: runStart)]
        if isOpeningDelimiter(before) {
            return true
        }
        let isEmphasis = prev == "*" || prev == "_" || prev == "~"
        return isEmphasis && runStart > afterOpen && looksLikeCurrencyAmount(input[afterOpen..<runStart])
    }

    private static func isOpeningDelimiter(_ ch: Character) -> Bool {
        ch.isWhitespace || ch == "(" || ch == "[" || ch == "{"
            || ch == "\"" || ch == "“" || ch == "‘" || ch == "–" || ch == "\u{2014}"
            || ch == "-" || ch == "/" || ch == "," || ch == ":" || ch == ";"
    }

    private static func looksLikeCurrencyRangePrefix(_ body: Substring) -> Bool {
        guard let last = body.last,
              last == "-" || last == "/" || last == "," || last == ":" || last == ";" else {
            return false
        }
        return looksLikeCurrencyAmount(body.dropLast())
    }

    private static func looksLikeCurrencyAmount(_ amount: Substring) -> Bool {
        guard let first = amount.first, let amountLast = amount.last,
              first.isASCII && first.isNumber,
              amountLast.isASCII && amountLast.isNumber else {
            return false
        }
        var seenDot = false
        var prevWasSep = false
        for ch in amount {
            if ch.isASCII && ch.isNumber {
                prevWasSep = false
            } else if ch == "," && !seenDot && !prevWasSep {
                prevWasSep = true
            } else if ch == "." && !seenDot && !prevWasSep {
                seenDot = true
                prevWasSep = true
            } else {
                return false
            }
        }
        return true
    }

    /// Stops at the first unescaped `$` so currency like `$5 to $10` cannot pair with a later formula.
    private static func findClosingSingleDollar(
        from start: String.Index,
        openingAt openIdx: String.Index,
        in input: String,
        unclosedBacktickLengths: inout Set<Int>,
        checkCurrencyPrefix: Bool
    ) -> String.Index? {
        var cursor = start
        var atLineStart = false
        while cursor < input.endIndex {
            if atLineStart, let fenceEnd = matchFencedCodeBlock(from: cursor, in: input) {
                cursor = fenceEnd
                atLineStart = true
                continue
            }
            let ch = input[cursor]
            if ch == "`" {
                let outcome = skipInlineCodeSpan(
                    from: cursor,
                    in: input,
                    unclosedBacktickLengths: &unclosedBacktickLengths
                )
                cursor = outcome.nextCursor
                atLineStart = false
                continue
            }
            if ch == "\\" {
                let next = input.index(after: cursor)
                if next < input.endIndex {
                    if input[next].isNewline {
                        cursor = next
                        continue
                    }
                    atLineStart = false
                    cursor = input.index(after: next)
                } else {
                    cursor = next
                }
                continue
            }
            if isBlankLineBreak(at: cursor, in: input) {
                return nil
            }
            if ch == "$" {
                return isValidSingleDollarCloser(
                    at: cursor,
                    openingAt: openIdx,
                    in: input,
                    unclosedBacktickLengths: &unclosedBacktickLengths,
                    checkCurrencyPrefix: checkCurrencyPrefix
                ) ? cursor : nil
            }
            atLineStart = ch.isNewline
            cursor = input.index(after: cursor)
        }
        return nil
    }

    private static func findClosingDoubleDollar(
        from start: String.Index,
        in input: String,
        unclosedBacktickLengths: inout Set<Int>
    ) -> SearchOutcome {
        var cursor = start
        var atLineStart = false
        while cursor < input.endIndex {
            if atLineStart, let fenceEnd = matchFencedCodeBlock(from: cursor, in: input) {
                cursor = fenceEnd
                atLineStart = true
                continue
            }
            let ch = input[cursor]
            if ch == "`" {
                let outcome = skipInlineCodeSpan(
                    from: cursor,
                    in: input,
                    unclosedBacktickLengths: &unclosedBacktickLengths
                )
                cursor = outcome.nextCursor
                atLineStart = false
                continue
            }
            if ch == "\\" {
                let next = input.index(after: cursor)
                if next < input.endIndex {
                    if input[next].isNewline {
                        cursor = next
                        continue
                    }
                    atLineStart = false
                    cursor = input.index(after: next)
                } else {
                    cursor = next
                }
                continue
            }
            if isBlankLineBreak(at: cursor, in: input) {
                return .blankLine
            }
            if ch == "$" {
                let next = input.index(after: cursor)
                if next < input.endIndex, input[next] == "$" {
                    return .found(cursor)
                }
            }
            atLineStart = ch.isNewline
            cursor = input.index(after: cursor)
        }
        return .eof
    }

    private static func searchClosingSlash(
        closing: Character,
        from start: String.Index,
        in input: String,
        unclosedBacktickLengths: inout Set<Int>
    ) -> SearchOutcome {
        var cursor = start
        var atLineStart = false
        while cursor < input.endIndex {
            if atLineStart, let fenceEnd = matchFencedCodeBlock(from: cursor, in: input) {
                cursor = fenceEnd
                atLineStart = true
                continue
            }
            let ch = input[cursor]
            if ch == "`" {
                let outcome = skipInlineCodeSpan(
                    from: cursor,
                    in: input,
                    unclosedBacktickLengths: &unclosedBacktickLengths
                )
                cursor = outcome.nextCursor
                atLineStart = false
                continue
            }
            if ch == "\\" {
                let next = input.index(after: cursor)
                guard next < input.endIndex else { return .eof }
                if input[next] == closing {
                    return .found(cursor)
                }
                if input[next].isNewline {
                    cursor = next
                    continue
                }
                atLineStart = false
                cursor = input.index(after: next)
                continue
            }
            if isBlankLineBreak(at: cursor, in: input) {
                return .blankLine
            }
            atLineStart = ch.isNewline
            cursor = input.index(after: cursor)
        }
        return .eof
    }

    private static func skipInlineCodeSpan(
        from start: String.Index,
        in input: String,
        unclosedBacktickLengths: inout Set<Int>
    ) -> (nextCursor: String.Index, matched: Bool) {
        let tickCount = countRun(of: "`", from: start, in: input)
        if !unclosedBacktickLengths.contains(tickCount) {
            switch findClosingBackticks(length: tickCount, from: start, in: input) {
            case let .found(spanEnd):
                return (spanEnd, true)
            case .blankLine:
                break
            case .eof:
                unclosedBacktickLengths.insert(tickCount)
            }
        }
        return (input.index(start, offsetBy: tickCount), false)
    }

    private static func isBlankLineBreak(at index: String.Index, in input: String) -> Bool {
        guard input[index].isNewline else { return false }
        var cursor = input.index(after: index)
        while cursor < input.endIndex {
            let ch = input[cursor]
            if ch.isNewline { return true }
            if ch == " " || ch == "\t" {
                cursor = input.index(after: cursor)
            } else {
                return false
            }
        }
        return false
    }

    private static func countRun(of target: Character, from start: String.Index, in input: String) -> Int {
        var count = 0
        var cursor = start
        while cursor < input.endIndex, input[cursor] == target {
            count += 1
            cursor = input.index(after: cursor)
        }
        return count
    }

    private static func findClosingBackticks(
        length: Int,
        from start: String.Index,
        in input: String
    ) -> SearchOutcome {
        var cursor = input.index(start, offsetBy: length)
        while cursor < input.endIndex {
            if isBlankLineBreak(at: cursor, in: input) {
                return .blankLine
            }
            if input[cursor] == "`" {
                let run = countRun(of: "`", from: cursor, in: input)
                if run == length {
                    return .found(input.index(cursor, offsetBy: run))
                }
                cursor = input.index(cursor, offsetBy: run)
                continue
            }
            cursor = input.index(after: cursor)
        }
        return .eof
    }

    private static func matchFencedCodeBlock(from lineStart: String.Index, in input: String) -> String.Index? {
        var cursor = lineStart
        var spaces = 0
        while cursor < input.endIndex, input[cursor] == " " {
            spaces += 1
            cursor = input.index(after: cursor)
        }
        guard spaces <= 3, cursor < input.endIndex else { return nil }
        let fenceChar = input[cursor]
        guard fenceChar == "`" || fenceChar == "~" else { return nil }
        let fenceLen = countRun(of: fenceChar, from: cursor, in: input)
        guard fenceLen >= 3 else { return nil }

        var infoCursor = input.index(cursor, offsetBy: fenceLen)
        while infoCursor < input.endIndex, !input[infoCursor].isNewline {
            if fenceChar == "`", input[infoCursor] == "`" {
                return nil
            }
            infoCursor = input.index(after: infoCursor)
        }
        if infoCursor >= input.endIndex {
            return input.endIndex
        }
        var line = input.index(after: infoCursor)
        while line < input.endIndex {
            var c = line
            var lead = 0
            while c < input.endIndex, input[c] == " " {
                lead += 1
                c = input.index(after: c)
            }
            if lead <= 3, c < input.endIndex, input[c] == fenceChar {
                let closeLen = countRun(of: fenceChar, from: c, in: input)
                if closeLen >= fenceLen {
                    var tail = input.index(c, offsetBy: closeLen)
                    while tail < input.endIndex, input[tail] == " " || input[tail] == "\t" {
                        tail = input.index(after: tail)
                    }
                    if tail >= input.endIndex {
                        return input.endIndex
                    }
                    if input[tail].isNewline {
                        return input.index(after: tail)
                    }
                }
            }
            while line < input.endIndex, !input[line].isNewline {
                line = input.index(after: line)
            }
            if line < input.endIndex {
                line = input.index(after: line)
            }
        }
        return input.endIndex
    }
}
