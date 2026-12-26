import Foundation

/// Project vocabulary used to format dictated code terms, filenames, and branches.
/// Missing fields decode kindly so older helpers remain compatible.
struct DictationDictionary: Codable, Equatable, Sendable {
    var branch: String?
    var files: [String]
    var terms: [String]
    var updatedAt: String?

    static let empty = DictationDictionary()

    init(
        branch: String? = nil,
        files: [String] = [],
        terms: [String] = [],
        updatedAt: String? = nil
    ) {
        self.branch = branch
        self.files = files
        self.terms = terms
        self.updatedAt = updatedAt
    }

    enum CodingKeys: String, CodingKey {
        case branch, files, terms
        case updatedAt = "updated_at"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        branch = c.kindly(.branch)
        files = c.kindly(all: .files)
        terms = c.kindly(all: .terms)
        updatedAt = c.kindly(.updatedAt)
    }
}

/// Cleaned dictation text paired with the exact raw transcript for one-step undo.
struct DictationCleanup: Equatable, Sendable {
    struct Replacement: Equatable, Sendable {
        let spoken: String
        let replacement: String
    }

    let raw: String
    let cleaned: String
    let replacements: [Replacement]
    let removedFillers: Int

    var didChange: Bool { cleaned != raw }

    /// Restores the exact transcript captured before filler cleanup and dictionary formatting.
    var undone: String { raw }
}

/// Deterministically strips hesitation fillers and stutters and formats known project symbols
/// while preserving meaning words such as "like" and keeping the raw transcript for undo.
enum DictationCleaner {
    private enum RuleKind: Int {
        case exactFile = 0
        case branch = 1
        case fileStem = 2
        case term = 3
    }

    private struct Rule {
        let tokens: [String]
        let replacement: String
        let kind: RuleKind
        let order: Int
        let requiresBranchCue: Bool
        let requiresDotOrSpace: Bool
        let requiresExactText: String?
    }

    private struct WordToken {
        let range: Range<String.Index>
        let text: String
        let lower: String
    }

    private static let fillerAtom = "(?:[Uu]+m+|[Uu]+h+m+|[Uu]+h+|[Ee]+r+m+|[Hh]+m{2,}|[Ee]r)"
    private static let fillerRunRegex = try! NSRegularExpression(
        pattern: "(?<![A-Za-z0-9_'\u{2019}-])\(fillerAtom)(?:(?:[ \\t]*,[ \\t]*|[ \\t]+)\(fillerAtom))*(?![A-Za-z0-9_-])"
    )
    private static let singleWordRepeatRegex = try! NSRegularExpression(
        pattern: "(?i)(?<![A-Za-z0-9_/'\u{2019}-])([A-Za-z]+)(?:(?:[ \\t]*,[ \\t]*|[ \\t]+)\\1)+(?![A-Za-z0-9_/-])"
    )
    private static let hyphenatedWordRegex = try! NSRegularExpression(
        pattern: "[A-Za-z]+(?:-[A-Za-z]+)+"
    )
    private static let wordTokenRegex = try! NSRegularExpression(
        pattern: "[A-Za-z0-9_]+"
    )
    private static let urlRegex = try! NSRegularExpression(
        pattern: "(?i)(?:https?|file|ssh)://\\S+|git@[^\\s:]+:\\S+"
    )

    // Short function words and pronouns commonly repeated with a comma while hesitating.
    private static let commaStutterWords: Set<String> = [
        "a", "an", "and", "but", "for", "he", "i", "in", "is", "it", "my", "of",
        "or", "our", "she", "the", "they", "this", "to", "we", "with", "you",
    ]

    // Words that legitimately repeat in English prose or express deliberate emphasis.
    private static let allowedRepeatedWords: Set<String> = [
        "bad", "bye", "far", "good", "ha", "had", "long", "many", "much",
        "no", "okay", "really", "so", "that", "too", "very", "wait", "well", "yes",
    ]

    // Valid English prefixes that should stay intact unless repeated (for example, "re-read").
    private static let realHyphenPrefixes: Set<String> = [
        "co", "de", "ex", "in", "no", "non", "pre", "pro", "re", "sub", "un",
    ]

    // Common single-word file stems that appear frequently in normal prose and branch names.
    private static let ambiguousFileStems: Set<String> = [
        "add", "all", "and", "any", "app", "audio", "back", "bar", "base", "box", "branch",
        "build", "but", "card", "check", "checks", "close", "code", "color", "colors", "commit",
        "common", "config", "copy", "core", "count", "create", "data", "date", "default",
        "defaults", "delete", "edit", "env", "error", "errors", "file", "files", "first", "font",
        "for", "form", "from", "get", "helper", "helpers", "here", "high", "home", "icon",
        "image", "index", "into", "item", "items", "key", "keys", "last", "less", "line", "lines",
        "link", "list", "load", "log", "logs", "low", "main", "menu", "merge", "model", "models",
        "more", "move", "name", "new", "next", "not", "note", "notes", "old", "one", "open",
        "page", "pages", "plan", "pull", "push", "read", "remove", "reset", "row", "rows", "run",
        "save", "send", "set", "size", "start", "state", "stop", "style", "tab", "task", "test",
        "tests", "text", "that", "the", "theme", "there", "this", "time", "two", "type", "types",
        "update", "user", "users", "util", "utils", "value", "video", "view", "with", "word",
        "words", "work", "write",
    ]

    static func clean(
        _ raw: String,
        dictionary: DictationDictionary = .empty
    ) -> DictationCleanup {
        if raw.isEmpty {
            return DictationCleanup(raw: raw, cleaned: raw, replacements: [], removedFillers: 0)
        }
        if raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return DictationCleanup(raw: raw, cleaned: "", replacements: [], removedFillers: 0)
        }

        let protectedWords = buildProtectedWords(dictionary)
        let capMark = unusedSentinel(base: "\u{E010}", avoiding: raw)
        let openCode = unusedSentinel(base: "\u{E020}", avoiding: raw + capMark)
        let closeCode = unusedSentinel(base: "\u{E021}", avoiding: raw + capMark + openCode)

        // Shield pre-existing inline code spans so cleanup is safe and idempotent.
        let shielded = shieldBackticks(raw, open: openCode, close: closeCode)

        let fillerResult = stripFillers(
            shielded.text,
            capMark: capMark,
            protectedWords: protectedWords
        )
        let unhyphenated = stripHyphenatedStutters(
            fillerResult.text,
            dictionary: dictionary,
            openCode: openCode,
            closeCode: closeCode
        )
        let deduped = stripRepeatedWords(unhyphenated, openCode: openCode, closeCode: closeCode)
        let formatted = applyDictionary(
            deduped,
            dictionary: dictionary,
            openCode: openCode,
            closeCode: closeCode
        )
        let capitalized = applyCapitalizationMarkers(formatted.text, capMark: capMark)
        let normalized = normalizeSpacingAndPunctuation(capitalized)
        let restored = restoreBackticks(normalized, spans: shielded.spans, open: openCode, close: closeCode)

        let finalText = restored.trimmingCharacters(in: .whitespacesAndNewlines)
        return DictationCleanup(
            raw: raw,
            cleaned: finalText,
            replacements: formatted.replacements,
            removedFillers: fillerResult.count
        )
    }

    static func clean(
        _ raw: String,
        files: [String],
        terms: [String],
        branch: String? = nil
    ) -> DictationCleanup {
        clean(raw, dictionary: DictationDictionary(branch: branch, files: files, terms: terms))
    }

    // MARK: - Backtick shielding

    private static func unusedSentinel(base: String, avoiding text: String) -> String {
        var candidate = base
        while text.contains(candidate) {
            candidate.append(base)
        }
        return candidate
    }

    private static func shieldBackticks(
        _ text: String,
        open: String,
        close: String
    ) -> (text: String, spans: [String]) {
        var out = ""
        var spans: [String] = []
        var idx = text.startIndex
        while idx < text.endIndex {
            if text[idx] == "`" {
                let next = text.index(after: idx)
                if let end = text[next...].firstIndex(of: "`") {
                    let spanEnd = text.index(after: end)
                    let span = String(text[idx..<spanEnd])
                    out.append(open)
                    out.append(String(spans.count))
                    out.append(close)
                    spans.append(span)
                    idx = spanEnd
                    continue
                }
            }
            out.append(text[idx])
            idx = text.index(after: idx)
        }
        return (out, spans)
    }

    private static func restoreBackticks(
        _ text: String,
        spans: [String],
        open: String,
        close: String
    ) -> String {
        guard !spans.isEmpty else { return text }
        var result = text
        for (i, span) in spans.enumerated() {
            result = result.replacingOccurrences(of: "\(open)\(i)\(close)", with: span)
        }
        return result
    }

    private static func isInsidePlaceholder(
        _ index: String.Index,
        in text: String,
        open: String,
        close: String
    ) -> Bool {
        guard let openRange = text[..<index].range(of: open, options: .backwards) else {
            return false
        }
        return text[openRange.upperBound..<index].range(of: close) == nil
    }

    private static func buildProtectedWords(_ dictionary: DictationDictionary) -> Set<String> {
        var words: Set<String> = []
        for entry in dictionary.terms {
            let trimmed = entry.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { words.insert(trimmed.lowercased()) }
        }
        for file in dictionary.files {
            let name = basename(of: file)
            let stem = stemAndExtension(of: name).stem
            if !stem.isEmpty { words.insert(stem.lowercased()) }
            if !name.isEmpty { words.insert(name.lowercased()) }
        }
        return words
    }

    // MARK: - Filler removal

    private static func stripFillers(
        _ text: String,
        capMark: String,
        protectedWords: Set<String>
    ) -> (text: String, count: Int) {
        let fullRange = NSRange(text.startIndex..<text.endIndex, in: text)
        let matches = fillerRunRegex.matches(in: text, range: fullRange)
        guard !matches.isEmpty else { return (text, 0) }

        var result = text
        var removedCount = 0

        for match in matches.reversed() {
            guard let range = Range(match.range, in: result) else { continue }
            let matched = String(result[range])
            let parts = splitWords(matched)
            guard !parts.isEmpty else { continue }
            if parts.contains(where: { protectedWords.contains($0.lower) }) {
                continue
            }

            let atSentenceStart = isAtSentenceStart(range.lowerBound, in: result)
            // Keep mid-sentence capitalized "Er" in case it is a proper noun or acronym.
            if parts.count == 1 && parts[0].text == "Er" && !atSentenceStart {
                continue
            }

            let leading = scanLeadingComma(before: range.lowerBound, in: result)
            let trailing = scanTrailingComma(after: range.upperBound, in: result)
            let effectiveStart = leading?.commaStart ?? range.lowerBound
            let effectiveEnd = trailing?.afterComma ?? range.upperBound
            let sentenceStart = isAtSentenceStart(effectiveStart, in: result)
            let sentenceEnd = isAtSentenceEnd(effectiveEnd, in: result)

            let startsCapitalized = matched.first?.isUppercase == true
            let marker = (sentenceStart && !sentenceEnd && startsCapitalized) ? capMark : ""

            if sentenceStart && sentenceEnd {
                var dropEnd = skipHorizontalSpaces(from: effectiveEnd, in: result)
                // Drop orphaned sentence punctuation (including ellipses) left behind by the filler.
                while dropEnd < result.endIndex && ".?!\u{2026}".contains(result[dropEnd]) {
                    dropEnd = result.index(after: dropEnd)
                }
                dropEnd = skipHorizontalSpaces(from: dropEnd, in: result)
                let hasMoreOnLine = dropEnd < result.endIndex && result[dropEnd] != "\n"
                let replacement = (hasMoreOnLine && startsCapitalized) ? capMark : ""
                result.replaceSubrange(effectiveStart..<dropEnd, with: replacement)
            } else if sentenceStart {
                let endWithSpaces = skipHorizontalSpaces(from: effectiveEnd, in: result)
                result.replaceSubrange(effectiveStart..<endWithSpaces, with: marker)
            } else if sentenceEnd && leading != nil {
                result.replaceSubrange(effectiveStart..<range.upperBound, with: "")
            } else if leading != nil && trailing != nil {
                let endWithSpaces = skipHorizontalSpaces(from: effectiveEnd, in: result)
                result.replaceSubrange(effectiveStart..<endWithSpaces, with: " ")
            } else if trailing != nil {
                let endWithSpaces = skipHorizontalSpaces(from: effectiveEnd, in: result)
                result.replaceSubrange(range.lowerBound..<endWithSpaces, with: "")
            } else if leading != nil {
                result.replaceSubrange(effectiveStart..<range.upperBound, with: "")
            } else {
                let beforeHasSpace = range.lowerBound > result.startIndex
                    && isHorizontalSpace(result[result.index(before: range.lowerBound)])
                let afterHasSpace = range.upperBound < result.endIndex
                    && isHorizontalSpace(result[range.upperBound])
                if beforeHasSpace && afterHasSpace {
                    let next = result.index(after: range.upperBound)
                    result.replaceSubrange(range.lowerBound..<next, with: "")
                } else {
                    result.replaceSubrange(range, with: "")
                }
            }
            removedCount += parts.count
        }
        return (result, removedCount)
    }

    private static func isHorizontalSpace(_ ch: Character) -> Bool {
        ch == " " || ch == "\t"
    }

    private static func skipHorizontalSpaces(from index: String.Index, in text: String) -> String.Index {
        var idx = index
        while idx < text.endIndex && isHorizontalSpace(text[idx]) {
            idx = text.index(after: idx)
        }
        return idx
    }

    private static func scanLeadingComma(before index: String.Index, in text: String) -> (commaStart: String.Index, dummy: Bool)? {
        var idx = index
        while idx > text.startIndex {
            let prev = text.index(before: idx)
            if isHorizontalSpace(text[prev]) {
                idx = prev
            } else if text[prev] == "," {
                return (prev, true)
            } else {
                return nil
            }
        }
        return nil
    }

    private static func scanTrailingComma(after index: String.Index, in text: String) -> (afterComma: String.Index, dummy: Bool)? {
        let idx = skipHorizontalSpaces(from: index, in: text)
        guard idx < text.endIndex, text[idx] == "," else { return nil }
        return (text.index(after: idx), true)
    }

    private static func isAtSentenceStart(_ index: String.Index, in text: String) -> Bool {
        var idx = index
        while idx > text.startIndex {
            let prev = text.index(before: idx)
            let ch = text[prev]
            if isHorizontalSpace(ch) {
                idx = prev
            } else {
                return ch == "\n" || ch == "." || ch == "?" || ch == "!"
            }
        }
        return true
    }

    private static func isAtSentenceEnd(_ index: String.Index, in text: String) -> Bool {
        let idx = skipHorizontalSpaces(from: index, in: text)
        guard idx < text.endIndex else { return true }
        let ch = text[idx]
        return ch == "\n" || ch == "." || ch == "?" || ch == "!" || ch == ":" || ch == ";"
    }

    // MARK: - Stutter removal

    private static func stripHyphenatedStutters(
        _ text: String,
        dictionary: DictationDictionary,
        openCode: String,
        closeCode: String
    ) -> String {
        let exactDictionaryItems = exactDictionaryLowerSet(dictionary)
        let fullRange = NSRange(text.startIndex..<text.endIndex, in: text)
        let matches = hyphenatedWordRegex.matches(in: text, range: fullRange)
        guard !matches.isEmpty else { return text }

        var result = text
        for match in matches.reversed() {
            guard let range = Range(match.range, in: result) else { continue }
            guard !isInsidePlaceholder(range.lowerBound, in: result, open: openCode, close: closeCode) else { continue }

            // Skip tokens that are part of paths, flags, identifiers, or dotted filenames.
            if range.lowerBound > result.startIndex {
                let prev = result[result.index(before: range.lowerBound)]
                if prev.isLetter || prev.isNumber || prev == "_" || prev == "/" || prev == "-" || prev == "." {
                    continue
                }
            }
            if range.upperBound < result.endIndex {
                let next = result[range.upperBound]
                if next.isLetter || next.isNumber || next == "_" || next == "/" || next == "-" {
                    continue
                }
                if next == "." {
                    let afterDot = result.index(after: range.upperBound)
                    if afterDot < result.endIndex && (result[afterDot].isLetter || result[afterDot].isNumber) {
                        continue
                    }
                }
            }

            let token = String(result[range])
            if exactDictionaryItems.contains(token.lowercased()) {
                continue
            }
            if let collapsed = collapseHyphenatedStutter(token) {
                result.replaceSubrange(range, with: collapsed)
            }
        }
        return result
    }

    private static func exactDictionaryLowerSet(_ dictionary: DictationDictionary) -> Set<String> {
        var set: Set<String> = []
        if let branch = dictionary.branch?.trimmingCharacters(in: .whitespacesAndNewlines), !branch.isEmpty {
            set.insert(branch.lowercased())
            if let tail = branch.split(separator: "/").last {
                set.insert(String(tail).lowercased())
            }
        }
        for file in dictionary.files {
            let trimmed = file.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                set.insert(trimmed.lowercased())
                set.insert(basename(of: trimmed).lowercased())
            }
        }
        for term in dictionary.terms {
            let trimmed = term.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { set.insert(trimmed.lowercased()) }
        }
        return set
    }

    private static func collapseHyphenatedStutter(_ token: String) -> String? {
        let parts = token.split(separator: "-", omittingEmptySubsequences: false).map(String.init)
        guard parts.count >= 2 else { return nil }

        // Identical single-letter repeats such as "I-I" or "a-a".
        if parts.allSatisfy({ $0.count == 1 }) {
            let firstLower = parts[0].lowercased()
            let allSame = parts.allSatisfy { $0.lowercased() == firstLower }
            if allSame && (firstLower == "i" || parts[0].first?.isLowercase == true) {
                return parts[0]
            }
            return nil
        }

        guard let last = parts.last, last.count >= 2 else { return nil }
        let leading = parts.dropLast()

        // Collapse repeated real prefixes such as "re-re-run" or "re-re-read" before checking
        // whether the root starts with the prefix, since "run" does not start with "re".
        if let prefix = leading.last,
           realHyphenPrefixes.contains(prefix.lowercased()),
           leading.count >= 2,
           Set(leading.map { $0.lowercased() }).count == 1 {
            let firstCharIsUpper = parts[0].first?.isUppercase == true
            let rebuiltPrefix = firstCharIsUpper
                ? prefix.prefix(1).uppercased() + prefix.dropFirst().lowercased()
                : prefix
            return "\(rebuiltPrefix)-\(last)"
        }

        let lastLower = last.lowercased()
        guard leading.allSatisfy({ $0.count >= 1 && $0.count <= 3 && $0.count < last.count && lastLower.hasPrefix($0.lowercased()) }) else {
            return nil
        }

        // Preserve a single valid prefix such as "re-read" or "de-dup".
        if let prefix = leading.last, realHyphenPrefixes.contains(prefix.lowercased()) {
            return nil
        }

        if parts[0].first?.isUppercase == true {
            return last.prefix(1).uppercased() + last.dropFirst()
        }
        return last
    }

    private static func stripRepeatedWords(_ text: String, openCode: String, closeCode: String) -> String {
        let fullRange = NSRange(text.startIndex..<text.endIndex, in: text)
        let matches = singleWordRepeatRegex.matches(in: text, range: fullRange)
        guard !matches.isEmpty else { return text }

        var result = text
        for match in matches.reversed() {
            guard let full = Range(match.range, in: result),
                  let firstRange = Range(match.range(at: 1), in: result) else {
                continue
            }
            guard !isInsidePlaceholder(full.lowerBound, in: result, open: openCode, close: closeCode) else { continue }
            let word = String(result[firstRange])
            let lower = word.lowercased()
            if allowedRepeatedWords.contains(lower) {
                continue
            }
            if result[full].contains(",") && !commaStutterWords.contains(lower) {
                continue
            }
            result.replaceSubrange(full, with: word)
        }
        return result
    }

    // MARK: - Dictionary formatting

    private static func applyDictionary(
        _ text: String,
        dictionary: DictationDictionary,
        openCode: String,
        closeCode: String
    ) -> (text: String, replacements: [DictationCleanup.Replacement]) {
        let rules = buildRules(from: dictionary)
        guard !rules.isEmpty else { return (text, []) }

        var byFirstToken: [String: [Rule]] = [:]
        for rule in rules {
            guard let first = rule.tokens.first else { continue }
            byFirstToken[first, default: []].append(rule)
        }
        for key in byFirstToken.keys {
            byFirstToken[key]?.sort { lhs, rhs in
                if lhs.tokens.count != rhs.tokens.count { return lhs.tokens.count > rhs.tokens.count }
                if lhs.kind != rhs.kind { return lhs.kind.rawValue < rhs.kind.rawValue }
                return lhs.order < rhs.order
            }
        }

        let words = splitWords(text)
        guard !words.isEmpty else { return (text, []) }
        let urlRanges = findURLRanges(in: text)

        var edits: [(range: Range<String.Index>, replacement: String, spoken: String)] = []
        var i = 0
        while i < words.count {
            let word = words[i]
            if isInsidePlaceholder(word.range.lowerBound, in: text, open: openCode, close: closeCode)
                || isInsideURL(word.range.lowerBound, ranges: urlRanges)
                || isPrecededByApostrophe(word.range.lowerBound, in: text) {
                i += 1
                continue
            }

            if let exactMatch = matchExactBranchOrFilePath(startingAt: i, words: words, rules: rules, in: text) {
                edits.append(exactMatch.edit)
                i = exactMatch.nextIndex
                continue
            }

            guard let candidates = byFirstToken[word.lower] else {
                i += 1
                continue
            }

            var matched = false
            for rule in candidates {
                guard rule.requiresExactText == nil else { continue }
                let endWordIndex = i + rule.tokens.count
                guard endWordIndex <= words.count else { continue }

                if rule.requiresBranchCue {
                    guard i > 0, words[i - 1].lower == "branch",
                          areSeparatedByHorizontalSpace(from: i - 1, to: i, words: words, in: text) else {
                        continue
                    }
                }

                var ok = true
                for offset in 0..<rule.tokens.count {
                    let candidateWord = words[i + offset]
                    if candidateWord.lower != rule.tokens[offset]
                        || isInsidePlaceholder(candidateWord.range.lowerBound, in: text, open: openCode, close: closeCode)
                        || isInsideURL(candidateWord.range.lowerBound, ranges: urlRanges) {
                        ok = false
                        break
                    }
                    if offset > 0 {
                        let sepOK = rule.requiresDotOrSpace
                            ? areSeparatedByDotOrSpace(from: i + offset - 1, to: i + offset, words: words, in: text)
                            : areSeparatedByHorizontalSpace(from: i + offset - 1, to: i + offset, words: words, in: text)
                        if !sepOK {
                            ok = false
                            break
                        }
                    }
                }
                guard ok else { continue }

                let matchRange = words[i].range.lowerBound..<words[endWordIndex - 1].range.upperBound
                guard !hasDisallowedTokenBoundary(for: matchRange, in: text) else {
                    continue
                }
                let spoken = String(text[matchRange])
                edits.append((matchRange, "`\(rule.replacement)`", spoken))
                i = endWordIndex
                matched = true
                break
            }

            if !matched {
                i += 1
            }
        }

        guard !edits.isEmpty else { return (text, []) }
        var result = text
        for edit in edits.reversed() {
            result.replaceSubrange(edit.range, with: edit.replacement)
        }
        let replacements = edits.map {
            DictationCleanup.Replacement(spoken: $0.spoken, replacement: $0.replacement)
        }
        return (result, replacements)
    }

    private static func findURLRanges(in text: String) -> [Range<String.Index>] {
        let fullRange = NSRange(text.startIndex..<text.endIndex, in: text)
        return urlRegex.matches(in: text, range: fullRange).compactMap { Range($0.range, in: text) }
    }

    private static func isInsideURL(_ index: String.Index, ranges: [Range<String.Index>]) -> Bool {
        ranges.contains { $0.contains(index) }
    }

    private static func hasDisallowedTokenBoundary(for matchRange: Range<String.Index>, in text: String) -> Bool {
        if matchRange.lowerBound > text.startIndex {
            let prev = text[text.index(before: matchRange.lowerBound)]
            if prev == "/" || prev == "-" || prev == "_" || prev == ":" || prev == "." {
                return true
            }
        }
        if matchRange.upperBound < text.endIndex {
            let next = text[matchRange.upperBound]
            if next == "/" || next == "-" || next == "_" || next == ":" {
                return true
            }
            if next == "." {
                let afterDot = text.index(after: matchRange.upperBound)
                if afterDot < text.endIndex {
                    let after = text[afterDot]
                    if after.isLetter || after.isNumber || after == "_" {
                        return true
                    }
                }
            }
        }
        return false
    }

    private static func matchExactBranchOrFilePath(
        startingAt index: Int,
        words: [WordToken],
        rules: [Rule],
        in text: String
    ) -> (edit: (range: Range<String.Index>, replacement: String, spoken: String), nextIndex: Int)? {
        let start = words[index].range.lowerBound
        let dotStart: String.Index? = (start > text.startIndex && text[text.index(before: start)] == ".")
            ? text.index(before: start)
            : nil
        for rule in rules {
            guard let exact = rule.requiresExactText else { continue }
            let candidateStart: String.Index
            if exact.hasPrefix(".") {
                guard let dotStart else { continue }
                candidateStart = dotStart
            } else {
                candidateStart = start
            }
            if candidateStart > text.startIndex {
                let prev = text[text.index(before: candidateStart)]
                if prev.isLetter || prev.isNumber || prev == "_" || prev == "/" || prev == "-" || prev == "." || prev == ":" {
                    continue
                }
            }
            guard let end = text.index(candidateStart, offsetBy: exact.count, limitedBy: text.endIndex),
                  text[candidateStart..<end].caseInsensitiveCompare(exact) == .orderedSame else {
                continue
            }
            if end < text.endIndex {
                let next = text[end]
                if next.isLetter || next.isNumber || next == "_" || next == "/" || next == "-" || next == ":" {
                    continue
                }
                if next == "." {
                    let afterDot = text.index(after: end)
                    if afterDot < text.endIndex {
                        let after = text[afterDot]
                        if after.isLetter || after.isNumber || after == "_" {
                            continue
                        }
                    }
                }
            }
            var nextIndex = index
            while nextIndex < words.count && words[nextIndex].range.upperBound <= end {
                nextIndex += 1
            }
            let spoken = String(text[candidateStart..<end])
            return ((candidateStart..<end, "`\(rule.replacement)`", spoken), max(nextIndex, index + 1))
        }
        return nil
    }

    private static func buildRules(from dictionary: DictationDictionary) -> [Rule] {
        var rules: [Rule] = []
        var order = 0
        let branchLower = dictionary.branch?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

        // Branch rules match explicit slash/hyphen branch names, or the tail after "branch".
        if let rawBranch = dictionary.branch?.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "`", with: ""),
           !rawBranch.isEmpty {
            if rawBranch.contains("/") || rawBranch.contains("-") || rawBranch.contains("_") {
                rules.append(Rule(
                    tokens: splitIdentifierWords(rawBranch),
                    replacement: rawBranch,
                    kind: .branch,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: rawBranch
                ))
                order += 1
            }
            let tail = rawBranch.split(separator: "/").last.map(String.init) ?? rawBranch
            let tailWords = splitIdentifierWords(tail)
            if !tailWords.isEmpty {
                rules.append(Rule(
                    tokens: tailWords,
                    replacement: rawBranch,
                    kind: .branch,
                    order: order,
                    requiresBranchCue: true,
                    requiresDotOrSpace: false,
                    requiresExactText: nil
                ))
                order += 1
            }
        }

        for rawFile in dictionary.files {
            let cleaned = rawFile.trimmingCharacters(in: .whitespacesAndNewlines)
                .replacingOccurrences(of: "`", with: "")
            guard !cleaned.isEmpty else { continue }
            let name = basename(of: cleaned)
            let parts = stemAndExtension(of: name)
            let stemWords = splitIdentifierWords(parts.stem)
            guard !stemWords.isEmpty else { continue }

            // Explicit path form if the file entry included directories, or exact dotfile form.
            if cleaned.contains("/") {
                rules.append(Rule(
                    tokens: splitIdentifierWords(cleaned),
                    replacement: cleaned,
                    kind: .exactFile,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: cleaned
                ))
            }
            if name.hasPrefix(".") {
                rules.append(Rule(
                    tokens: stemWords,
                    replacement: name,
                    kind: .exactFile,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: name
                ))
            }

            if let ext = parts.ext, !ext.isEmpty {
                let extLower = ext.lowercased()
                rules.append(Rule(
                    tokens: stemWords + [extLower],
                    replacement: name,
                    kind: .exactFile,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: true,
                    requiresExactText: nil
                ))
                rules.append(Rule(
                    tokens: stemWords + ["dot", extLower],
                    replacement: name,
                    kind: .exactFile,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: nil
                ))
                let compactStem = parts.stem.lowercased()
                if stemWords.count > 1 && isWordOnly(compactStem) {
                    rules.append(Rule(
                        tokens: [compactStem, extLower],
                        replacement: name,
                        kind: .exactFile,
                        order: order,
                        requiresBranchCue: false,
                        requiresDotOrSpace: true,
                        requiresExactText: nil
                    ))
                    rules.append(Rule(
                        tokens: [compactStem, "dot", extLower],
                        replacement: name,
                        kind: .exactFile,
                        order: order,
                        requiresBranchCue: false,
                        requiresDotOrSpace: false,
                        requiresExactText: nil
                    ))
                }
            }

            let stemLower = parts.stem.lowercased()
            // Compare dot-stripped stem word so dotfiles like ".env.local" respect ambiguousFileStems.
            let bareStemWord = stemWords.first ?? stemLower
            let skipBareStem = stemWords.count == 1
                && (ambiguousFileStems.contains(bareStemWord)
                    || ambiguousFileStems.contains(stemLower)
                    || bareStemWord == branchLower
                    || stemLower == branchLower)
            if !skipBareStem {
                rules.append(Rule(
                    tokens: stemWords,
                    replacement: name,
                    kind: .fileStem,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: nil
                ))
                if stemWords.count > 1 && isWordOnly(stemLower) {
                    rules.append(Rule(
                        tokens: [stemLower],
                        replacement: name,
                        kind: .fileStem,
                        order: order,
                        requiresBranchCue: false,
                        requiresDotOrSpace: false,
                        requiresExactText: nil
                    ))
                }
            }
            order += 1
        }

        for rawTerm in dictionary.terms {
            let term = rawTerm.trimmingCharacters(in: .whitespacesAndNewlines)
                .replacingOccurrences(of: "`", with: "")
            guard term.count >= 2 else { continue }
            let words = splitIdentifierWords(term)
            guard !words.isEmpty else { continue }

            // Multi-word identifiers and underscore terms match spoken words unambiguously.
            if words.count >= 2 || term.contains("_") {
                rules.append(Rule(
                    tokens: words,
                    replacement: term,
                    kind: .term,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: nil
                ))
            }

            let compact = term.lowercased()
            let isSpecialSingleWord = term.contains("_")
                || term.contains(where: { $0.isNumber })
                || term.dropFirst().contains(where: { $0.isUppercase })
            if isSpecialSingleWord && isWordOnly(compact) {
                rules.append(Rule(
                    tokens: [compact],
                    replacement: term,
                    kind: .term,
                    order: order,
                    requiresBranchCue: false,
                    requiresDotOrSpace: false,
                    requiresExactText: nil
                ))
            }
            order += 1
        }

        return rules
    }

    private static func splitWords(_ text: String) -> [WordToken] {
        let fullRange = NSRange(text.startIndex..<text.endIndex, in: text)
        return wordTokenRegex.matches(in: text, range: fullRange).compactMap { match in
            guard let range = Range(match.range, in: text) else { return nil }
            let word = String(text[range])
            return WordToken(range: range, text: word, lower: word.lowercased())
        }
    }

    private static func isWordOnly(_ text: String) -> Bool {
        !text.isEmpty && text.allSatisfy { $0.isLetter || $0.isNumber || $0 == "_" }
    }

    private static func isPrecededByApostrophe(_ index: String.Index, in text: String) -> Bool {
        guard index > text.startIndex else { return false }
        let prev = text[text.index(before: index)]
        return prev == "'" || prev == "\u{2019}"
    }

    private static func areSeparatedByHorizontalSpace(
        from leftIndex: Int,
        to rightIndex: Int,
        words: [WordToken],
        in text: String
    ) -> Bool {
        let gap = text[words[leftIndex].range.upperBound..<words[rightIndex].range.lowerBound]
        return !gap.isEmpty && gap.allSatisfy(isHorizontalSpace)
    }

    private static func areSeparatedByDotOrSpace(
        from leftIndex: Int,
        to rightIndex: Int,
        words: [WordToken],
        in text: String
    ) -> Bool {
        let gap = text[words[leftIndex].range.upperBound..<words[rightIndex].range.lowerBound]
        return gap == "." || (!gap.isEmpty && gap.allSatisfy(isHorizontalSpace))
    }

    private static func splitIdentifierWords(_ raw: String) -> [String] {
        let chunks = raw.split { !$0.isLetter && !$0.isNumber }.map(String.init)
        var words: [String] = []
        for chunk in chunks {
            let chars = Array(chunk)
            var current = ""
            for i in chars.indices {
                let ch = chars[i]
                if i > 0 {
                    let prev = chars[i - 1]
                    let next: Character? = (i + 1 < chars.count) ? chars[i + 1] : nil
                    let startsNewFromLower = (prev.isLowercase || prev.isNumber) && ch.isUppercase
                    let endsAcronym = prev.isUppercase && ch.isUppercase && (next?.isLowercase == true)
                    if startsNewFromLower || endsAcronym {
                        words.append(current.lowercased())
                        current = ""
                    }
                }
                current.append(ch)
            }
            if !current.isEmpty {
                words.append(current.lowercased())
            }
        }
        return words
    }

    private static func basename(of path: String) -> String {
        let trimmed = path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let last = trimmed.split(separator: "/").last else { return path }
        return String(last)
    }

    private static func stemAndExtension(of name: String) -> (stem: String, ext: String?) {
        guard let dot = name.lastIndex(of: "."), dot != name.startIndex else {
            return (name, nil)
        }
        let stem = String(name[..<dot])
        let ext = String(name[name.index(after: dot)...])
        return (stem, ext.isEmpty ? nil : ext)
    }

    // MARK: - Final cleanup

    private static func applyCapitalizationMarkers(_ text: String, capMark: String) -> String {
        guard text.contains(capMark) else { return text }
        var result = text
        while let range = result.range(of: capMark) {
            let after = range.upperBound
            if after < result.endIndex && result[after].isLowercase {
                let upper = String(result[after]).uppercased()
                result.replaceSubrange(range.lowerBound...after, with: upper)
            } else {
                result.replaceSubrange(range, with: "")
            }
        }
        return result
    }

    private static func normalizeSpacingAndPunctuation(_ text: String) -> String {
        let lines = text.split(separator: "\n", omittingEmptySubsequences: false).map { line -> String in
            var s = String(line)
            while s.contains("  ") {
                s = s.replacingOccurrences(of: "  ", with: " ")
            }
            s = s.replacingOccurrences(of: "\t", with: " ")
            while s.contains("  ") {
                s = s.replacingOccurrences(of: "  ", with: " ")
            }
            for mark in [",", ".", "?", "!", ":", ";"] {
                s = s.replacingOccurrences(of: " \(mark)", with: mark)
            }
            while s.contains(",,") {
                s = s.replacingOccurrences(of: ",,", with: ",")
            }
            s = s.replacingOccurrences(of: ", ,", with: ",")
            s = s.trimmingCharacters(in: .whitespaces)
            if s.hasPrefix(",") {
                s = String(s.dropFirst()).trimmingCharacters(in: .whitespaces)
            }
            if isPunctuationOnly(s) {
                return ""
            }
            return s
        }
        return lines.joined(separator: "\n")
    }

    private static func isPunctuationOnly(_ text: String) -> Bool {
        !text.isEmpty && text.allSatisfy { $0.isPunctuation || $0.isWhitespace }
    }
}
