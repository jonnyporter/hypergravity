import Foundation

/// Converts assistant answers, unified diffs, file change lists, and morning reports
/// into plain spoken text without code blocks, file paths, or hashes.
enum SpeechScript {
    /// Per-file change summary used when a caller already has parsed line counts.
    struct FileChange: Equatable, Sendable {
        let path: String
        let added: Int
        let removed: Int

        init(path: String, added: Int, removed: Int) {
            self.path = path
            self.added = added
            self.removed = removed
        }
    }

    /// Morning report shape matching `GET /api/night/report`.
    /// Missing fields decode kindly so older helpers remain compatible.
    struct MorningReport: Codable, Equatable, Sendable {
        struct ReadyItem: Codable, Equatable, Sendable {
            let title: String
            let proof: String?

            init(title: String, proof: String? = nil) {
                self.title = title
                self.proof = proof
            }

            enum CodingKeys: String, CodingKey { case title, proof }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                title = c.kindly(.title) ?? ""
                proof = c.kindly(.proof)
            }
        }

        struct WaitingItem: Codable, Equatable, Sendable {
            let title: String
            let question: String?
            let why: String?

            init(title: String, question: String? = nil, why: String? = nil) {
                self.title = title
                self.question = question
                self.why = why
            }

            enum CodingKeys: String, CodingKey { case title, question, why }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                title = c.kindly(.title) ?? ""
                question = c.kindly(.question)
                why = c.kindly(.why)
            }
        }

        struct StoppedItem: Codable, Equatable, Sendable {
            let title: String
            let reason: String?

            init(title: String, reason: String? = nil) {
                self.title = title
                self.reason = reason
            }

            enum CodingKeys: String, CodingKey { case title, reason }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                title = c.kindly(.title) ?? ""
                reason = c.kindly(.reason)
            }
        }

        struct Cost: Codable, Equatable, Sendable {
            let durationSeconds: Double?
            let localTasks: Int
            let estimatedUSD: Double?

            init(durationSeconds: Double? = nil, localTasks: Int = 0, estimatedUSD: Double? = nil) {
                self.durationSeconds = durationSeconds
                self.localTasks = localTasks
                self.estimatedUSD = estimatedUSD
            }

            enum CodingKeys: String, CodingKey {
                case durationSeconds = "duration_seconds"
                case localTasks = "local_tasks"
                case estimatedUSD = "estimated_usd"
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                durationSeconds = c.kindly(.durationSeconds)
                localTasks = c.kindly(.localTasks) ?? 0
                estimatedUSD = c.kindly(.estimatedUSD)
            }
        }

        let stopReason: String?
        let ready: [ReadyItem]
        let needsYou: [WaitingItem]
        let notDone: [StoppedItem]
        let cost: Cost?

        init(
            stopReason: String? = nil,
            ready: [ReadyItem] = [],
            needsYou: [WaitingItem] = [],
            notDone: [StoppedItem] = [],
            cost: Cost? = nil
        ) {
            self.stopReason = stopReason
            self.ready = ready
            self.needsYou = needsYou
            self.notDone = notDone
            self.cost = cost
        }

        enum CodingKeys: String, CodingKey {
            case ready, cost
            case stopReason = "stop_reason"
            case needsYou = "needs_you"
            case notDone = "not_done"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            stopReason = c.kindly(.stopReason)
            ready = c.kindly(all: .ready)
            needsYou = c.kindly(all: .needsYou)
            notDone = c.kindly(all: .notDone)
            cost = c.kindly(.cost)
        }
    }

    private static let removedMark = "\u{E030}"
    private static let maxSpokenReportItems = 3

    private static let knownExtensions: Set<String> = [
        "c", "cjs", "cpp", "css", "csv", "docx", "entitlements", "go", "h", "hpp",
        "html", "java", "jpeg", "jpg", "js", "json", "jsx", "kt", "lock", "m", "m4a",
        "md", "mjs", "mm", "pdf", "plist", "png", "pptx", "py", "rb", "rs", "scss",
        "sh", "sql", "svg", "swift", "toml", "ts", "tsx", "txt", "xcodeproj", "xlsx",
        "xml", "yaml", "yml",
    ]

    private static let wellKnownExtensionlessFiles: Set<String> = [
        "brewfile", "cartfile", "changelog", "codeowners", "contributing", "dockerfile",
        "fastfile", "gemfile", "license", "makefile", "podfile", "procfile", "rakefile",
        "readme", "vagrantfile",
    ]

    private static let knownDirectoryPrefixes: Set<String> = [
        "android", "assets", "bin", "build", "cmd", "components", "config", "configs",
        "dist", "docs", "etc", "fixtures", "home", "internal", "ios", "lib", "libs",
        "mac", "migrations", "models", "modules", "opt", "packages", "pkg", "public",
        "routes", "scripts", "server", "shared", "spec", "src", "static", "tests",
        "tmp", "usr", "var", "views",
    ]

    private static let markdownImageRegex = try! NSRegularExpression(pattern: "!\\[([^\\]]*)\\]\\([^)]+\\)")
    private static let markdownLinkRegex = try! NSRegularExpression(pattern: "\\[([^\\]]+)\\]\\([^)]+\\)")
    private static let htmlTagRegex = try! NSRegularExpression(pattern: "</?[A-Za-z][^>]{0,120}>")
    private static let callRegex = try! NSRegularExpression(
        pattern: "^[$_A-Za-z][\\w$]*(?:(?:\\.|::|->|#)[$_A-Za-z][\\w$]*)*\\([^()`]*\\)$"
    )
    private static let commandWordRegex = try! NSRegularExpression(pattern: "^-{0,2}[A-Za-z0-9][\\w.:/@+-]*$")
    private static let inlineCodeRegex = try! NSRegularExpression(pattern: "`([^`\\n]+)`")
    private static let urlRegex = try! NSRegularExpression(
        pattern: "(?i)(?:https?|file|ssh)://\\S+|git@[^\\s:]+:\\S+"
    )
    private static let uuidRegex = try! NSRegularExpression(
        pattern: "(?i)\\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\\b"
    )
    private static let labeledHashRegex = try! NSRegularExpression(
        pattern: "(?i)\\b(?:sha-?(?:1|256|512)|md5):[0-9a-f]{6,128}\\b"
    )
    private static let hashRangeRegex = try! NSRegularExpression(
        pattern: "(?i)\\b[0-9a-f]{7,64}\\.{2,3}[0-9a-f]{7,64}\\b"
    )
    private static let hexLiteralRegex = try! NSRegularExpression(
        pattern: "(?i)(?<![A-Za-z0-9_])0x[0-9a-f]{7,64}(?![A-Za-z0-9_])"
    )
    private static let bareHashRegex = try! NSRegularExpression(
        pattern: "(?<![A-Za-z0-9_])([0-9A-Fa-f]{7,64})(?![A-Za-z0-9_])"
    )
    private static let pathTokenRegex = try! NSRegularExpression(
        pattern: "(?<![A-Za-z0-9_:/])((?:~|\\.{1,2})?/(?:[A-Za-z0-9._-]+/?)+(?::\\d+(?::\\d+)?)?|[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+(?::\\d+(?::\\d+)?)?)"
    )
    private static let bareFileRegex = try! NSRegularExpression(
        pattern: "(?<![A-Za-z0-9_/.-])(\\.env(?:\\.[A-Za-z0-9_-]+)?|[A-Za-z0-9_-]+(?:\\.[A-Za-z0-9_-]+)*\\.([A-Za-z0-9]{1,12}))(?::\\d+(?::\\d+)?)?(?![A-Za-z0-9_/-]|\\.[A-Za-z0-9])"
    )
    private static let bulletPrefixRegex = try! NSRegularExpression(
        pattern: "^[ \\t]*(?:[-*+]|\\d+[.)])[ \\t]+"
    )
    private static let headingPrefixRegex = try! NSRegularExpression(
        pattern: "^[ \\t]*#{1,6}[ \\t]+"
    )
    private static let proofLineDeltaRegex = try! NSRegularExpression(
        pattern: "(?:^|,\\s*)\\+\\d+\\s+-\\d+(?:\\s*,\\s*|\\s*$)"
    )
    private static let danglingCommitRegex = try! NSRegularExpression(
        pattern: "(?i)\\b(?:(?:in|at|from|of|by|with|for)\\s+)?(?:commit|revision|hash|sha)\\s+\(removedMark)"
    )
    private static let danglingPrepositionRegex = try! NSRegularExpression(
        pattern: "(?i)\\b(?:in|at|from|with|for|of|by|on|to|is|was)\\s+\(removedMark)(?=[\\s.,?!;:]|$)"
    )
    private static let emptyParensRegex = try! NSRegularExpression(
        pattern: "\\([\\s,;\(removedMark)]*\\)|\\[[\\s,;\(removedMark)]*\\]"
    )

    // MARK: - Public entry points

    /// A streaming answer may end inside a sentence, a link or a code span.
    static func liveSentences(_ text: String, final: Bool) -> [String] {
        let limit = 4096
        let prefix = String(text.prefix(limit))
        let complete = final && prefix.utf8.count == text.utf8.count
        let prose = stripBlocksAndFormatLines(prefix, live: true).text
        return SpeechParts.sentences(of: prose).compactMap { sentence in
            let end = sentence.last { !$0.isWhitespace && !"”’\"')*".contains($0) }
            guard complete || ".?!。？！".contains(end ?? " ") else { return nil }
            guard !sentence.contains("`"), !sentence.contains("/"), !sentence.contains("\\"),
                  !sentence.contains("["), !sentence.contains("]"), !sentence.contains("{"),
                  !sentence.contains("}"), !sentence.contains(" = "), !sentence.contains("()"),
                  sentence.range(of: #"(?:\b\w+\(|^\s*(?:func|def|class|import|const|var|let)\s+\w+\s*[:=(])"#,
                                 options: .regularExpression) == nil else { return nil }
            let result = answer(sentence)
            guard result.contains(where: { $0.isLetter || $0.isNumber }),
                  result != Copy.Screen.labelCodeOmitted, result != Copy.Screen.labelTableOmitted else { return nil }
            return result
        }
    }

    static func answer(_ text: String) -> String {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }

        if looksLikeStandaloneDiff(trimmed) {
            return diff(trimmed)
        }

        let blockPass = stripBlocksAndFormatLines(trimmed)
        var s = blockPass.text

        s = replacing(markdownImageRegex, in: s) { match, src in
            captured(1, in: match, of: src) ?? ""
        }
        s = replacing(markdownLinkRegex, in: s) { match, src in
            captured(1, in: match, of: src) ?? ""
        }
        s = replacing(htmlTagRegex, in: s) { _, _ in " " }

        var removedCode = blockPass.removedCode
        s = replacing(inlineCodeRegex, in: s) { match, src in
            guard let inner = captured(1, in: match, of: src) else { return "" }
            let spoken = speakInlineCode(inner)
            if spoken == removedMark {
                removedCode = true
            }
            return spoken
        }

        for marker in ["**", "__", "~~", "*"] {
            s = s.replacingOccurrences(of: marker, with: "")
        }

        s = scrubPathsHashesAndURLs(s)
        s = cleanupRemovedArtifacts(s)
        // Each line is a paragraph now. The voice pauses longer between two of them.
        s = s.split(separator: "\n").map { finalizeSpeechText(String($0)) }.filter { !$0.isEmpty }.joined(separator: "\n")

        if s.isEmpty {
            if removedCode { return Copy.Screen.labelCodeOmitted }
            if blockPass.removedTable { return Copy.Screen.labelTableOmitted }
            return ""
        }
        return s
    }

    static func diff(_ rawDiff: String) -> String {
        let files = parseUnifiedDiff(rawDiff)
        return changes(files)
    }

    static func changes(_ files: [FileChange]) -> String {
        guard !files.isEmpty else { return Copy.Screen.labelNoChanges2 }

        if files.count == 1, let only = files.first {
            let name = spokenFileName(from: only.path)
            let subject = name.isEmpty ? Copy.ReadAloud.oneFileChanged : Copy.ReadAloud.oneFileChangedOther("\(name)")
            switch (only.added > 0, only.removed > 0) {
            case (true, true):
                return Copy.Screen.labelAddedAndRemoved("\(subject)", "\(spokenLines(only.added))", "\(spokenCount(only.removed))")
            case (true, false):
                return Copy.Screen.labelAdded("\(subject)", "\(spokenLines(only.added))")
            case (false, true):
                return Copy.Screen.labelRemoved("\(subject)", "\(spokenLines(only.removed))")
            case (false, false):
                return "\(subject)."
            }
        }

        let countWord = spokenCount(files.count, capitalize: true)
        let biggest = files.max { ($0.added + $0.removed) < ($1.added + $1.removed) }
        if let biggest, (biggest.added + biggest.removed) > 0 {
            let name = spokenFileName(from: biggest.path)
            if !name.isEmpty {
                return Copy.Screen.labelFilesChangedTheBiggestIs("\(countWord)", "\(name)")
            }
        }
        return Copy.Screen.labelFilesChanged("\(countWord)")
    }

    static func morningReport(_ report: MorningReport) -> String {
        let total = report.ready.count + report.needsYou.count + report.notDone.count
        let scrubbedStop = report.stopReason.map(answer).flatMap { $0.isEmpty ? nil : $0 }

        var sentences: [String] = []
        if total == 0 {
            sentences.append(Copy.ReadAloud.lastNightNothingRan)
            if let scrubbedStop {
                sentences.append(stoppedSentence(scrubbedStop))
            }
            if let cost = report.cost, let costLine = spokenCost(cost) {
                sentences.append(costLine)
            }
            return sentences.joined(separator: " ")
        }

        var counts: [String] = []
        if !report.ready.isEmpty { counts.append(Copy.ReadAloud.ready(report.ready.count, spokenCount(report.ready.count))) }
        if !report.needsYou.isEmpty { counts.append(Copy.ReadAloud.needsYou(report.needsYou.count, spokenCount(report.needsYou.count))) }
        if !report.notDone.isEmpty { counts.append(Copy.ReadAloud.notDone(report.notDone.count, spokenCount(report.notDone.count))) }
        sentences.append(Copy.ReadAloud.lastNight("\(joinNaturalList(counts))"))

        if let scrubbedStop {
            sentences.append(stoppedSentence(scrubbedStop))
        }

        if !report.ready.isEmpty {
            sentences.append(spokenReadySection(report.ready))
        }
        if !report.needsYou.isEmpty {
            sentences.append(spokenWaitingSection(report.needsYou))
        }
        if !report.notDone.isEmpty {
            sentences.append(spokenNotDoneSection(report.notDone, stopReason: scrubbedStop))
        }
        if let cost = report.cost, let costLine = spokenCost(cost) {
            sentences.append(costLine)
        }

        return sentences.joined(separator: " ")
    }

    static func morningReport(text: String) -> String {
        answer(text)
    }

    // MARK: - Block stripping

    private static func looksLikeStandaloneDiff(_ text: String) -> Bool {
        let lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        let hasGitHeader = lines.contains { $0.hasPrefix("diff --git ") }
        let hasUnifiedPair = lines.contains { $0.hasPrefix("--- ") }
            && lines.contains { $0.hasPrefix("+++ ") }
            && lines.contains { $0.hasPrefix("@@ ") }
        guard hasGitHeader || hasUnifiedPair else { return false }

        // Treat as a standalone diff when every non-empty line belongs to the diff.
        var inDiff = false
        for i in lines.indices {
            let line = lines[i]
            if line.isEmpty { continue }
            let nextLine = (i + 1 < lines.count) ? lines[i + 1] : nil
            if isDiffStartLine(line, nextLine: nextLine) {
                inDiff = true
                continue
            }
            if inDiff && isDiffBodyLine(line) {
                continue
            }
            return false
        }
        return inDiff
    }

    private static func stripBlocksAndFormatLines(
        _ text: String, live: Bool = false
    ) -> (text: String, removedCode: Bool, removedTable: Bool) {
        let lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        var out: [String] = []
        /// The end of the last line as it was written, while the next one may go on with its sentence.
        var open: String?
        var fence: String?
        var inDiff = false
        func endParagraph() {
            open = nil
            if let last = out.popLast() { out.append(last.hasSuffix("\n") ? last : last + "\n") }
        }
        var removedCode = false
        var removedTable = false
        var i = 0

        while i < lines.count {
            let line = lines[i]
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if let activeFence = fence {
                if trimmed.hasPrefix(activeFence) {
                    fence = nil
                }
                i += 1
                continue
            }

            if trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") {
                fence = String(trimmed.prefix(3))
                removedCode = true
                replaceTrailingColonWithPeriod(&out)
                endParagraph()
                i += 1
                continue
            }

            if inDiff {
                // Check raw emptiness so a single-space blank context line stays inside the hunk.
                if line.isEmpty || !isDiffBodyLine(line) {
                    inDiff = false
                } else {
                    i += 1
                    continue
                }
            }

            let nextLine = (i + 1 < lines.count) ? lines[i + 1] : nil
            if isDiffStartLine(line, nextLine: nextLine) {
                inDiff = true
                removedCode = true
                replaceTrailingColonWithPeriod(&out)
                endParagraph()
                i += 1
                continue
            }

            if isMarkdownTableRow(trimmed) {
                removedTable = true
                endParagraph()
                i += 1
                continue
            }

            if trimmed.isEmpty || isHorizontalRule(trimmed) {
                endParagraph()
                i += 1
                continue
            }

            var cleaned = line
            if cleaned.hasPrefix(">") {
                while cleaned.hasPrefix(">") {
                    cleaned.removeFirst()
                }
                cleaned = cleaned.trimmingCharacters(in: .whitespaces)
            }
            if live {
                if !line.hasPrefix("    "), !line.hasPrefix("\t"),
                   bulletPrefixRegex.firstMatch(in: cleaned, range: NSRange(cleaned.startIndex..., in: cleaned)) == nil,
                   !trimmed.hasPrefix("•"), !trimmed.hasPrefix("#"), !trimmed.hasPrefix("$ ") {
                    let safe = replacing(inlineCodeRegex, in: cleaned) { _, _ in removedMark }
                    let prose = safe.prefix { $0 != "`" }
                    out.append(String(prose) + "\n")
                }
                i += 1
                continue
            }
            let quoted = cleaned
            cleaned = replacing(headingPrefixRegex, in: cleaned) { _, _ in "" }
            let isHeading = cleaned != quoted
            cleaned = replacing(bulletPrefixRegex, in: cleaned) { _, _ in "" }
            let isPlain = cleaned == quoted
            cleaned = cleaned.trimmingCharacters(in: .whitespaces)
            guard !cleaned.isEmpty else {
                i += 1
                continue
            }

            if isPlain, let before = open, goesOn(before, with: cleaned) {
                out.removeLast()
                cleaned = before + " " + cleaned
            }
            open = cleaned
            if let last = cleaned.last, !".?!,:;".contains(last) {
                cleaned.append(".")
            }
            out.append(cleaned)
            if isHeading { endParagraph() }
            i += 1
        }

        return (out.joined(separator: " "), removedCode, removedTable)
    }

    /// Whether a line break only stands where the line was full, in the middle of a sentence.
    private static func goesOn(_ line: String, with next: String) -> Bool {
        guard let last = line.last, let first = next.first, !".?!:;".contains(last) else { return false }
        return first.isLowercase || last == "," || line.count >= 60
    }

    private static func isDiffStartLine(_ line: String, nextLine: String?) -> Bool {
        if line.hasPrefix("diff --git ") { return true }
        return line.hasPrefix("--- ") && (nextLine?.hasPrefix("+++ ") == true)
    }

    private static func isDiffBodyLine(_ line: String) -> Bool {
        line.hasPrefix("diff --git ")
            || line.hasPrefix("index ")
            || line.hasPrefix("--- ")
            || line.hasPrefix("+++ ")
            || line.hasPrefix("@@ ")
            || line.hasPrefix("+")
            || line.hasPrefix("-")
            || line.hasPrefix(" ")
            || line.hasPrefix("\\ No newline")
            || line.hasPrefix("Binary files ")
            || line.hasPrefix("new file mode")
            || line.hasPrefix("deleted file mode")
            || isGitHeader(line)
            || line.hasPrefix("similarity index")
            || line.hasPrefix("dissimilarity index ")
            || line.hasPrefix("rename from ")
            || line.hasPrefix("rename to ")
    }

    // Git extended headers are protocol fields inside a diff.
    private static func isGitHeader(_ line: String) -> Bool {
        let fields = line.split(separator: " ", maxSplits: 2)
        guard fields.count == 3 else { return false }
        switch (fields[0], fields[1]) {
        case ("new", "mode"), ("old", "mode"):
            return fields[2].count == 6 && Int(fields[2], radix: 8) != nil
        case ("copy", "from"), ("copy", "to"):
            return true
        default:
            return false
        }
    }

    private static func isMarkdownTableRow(_ trimmed: String) -> Bool {
        guard trimmed.contains("|") else { return false }
        if trimmed.hasPrefix("|") && trimmed.hasSuffix("|") {
            return true
        }
        let cells = trimmed.split(separator: "|", omittingEmptySubsequences: false)
        guard cells.count >= 2 else { return false }
        let isSeparator = cells.allSatisfy { cell in
            let c = cell.trimmingCharacters(in: .whitespaces)
            return !c.isEmpty && c.allSatisfy { $0 == "-" || $0 == ":" }
        }
        return isSeparator
    }

    private static func isHorizontalRule(_ trimmed: String) -> Bool {
        guard trimmed.count >= 3 else { return false }
        let compact = trimmed.filter { $0 != " " && $0 != "\t" }
        guard compact.count >= 3, let first = compact.first, "-*_".contains(first) else { return false }
        return compact.allSatisfy { $0 == first }
    }

    private static func replaceTrailingColonWithPeriod(_ lines: inout [String]) {
        guard let last = lines.popLast() else { return }
        if last.hasSuffix(":") || last.hasSuffix(":\n") {
            lines.append(last.trimmingCharacters(in: .newlines).dropLast() + ".")
        } else {
            lines.append(last)
        }
    }

    // MARK: - Inline scrubbing

    private static func speakInlineCode(_ inner: String) -> String {
        let trimmed = inner.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }

        if isHashLike(trimmed) || isURLLike(trimmed) {
            return removedMark
        }
        if let called = spokenCall(trimmed) ?? spokenCommand(trimmed) {
            return called
        }
        if looksLikeCodeExpression(trimmed) {
            return removedMark
        }
        if isFileOrPathLike(trimmed) {
            let spoken = spokenFileName(from: trimmed)
            return spoken.isEmpty ? removedMark : spoken
        }
        // Keep short plain words and identifiers spoken cleanly without backticks.
        return trimmed.replacingOccurrences(of: "_", with: " ")
    }

    /// `store.loadUser(id)` is called "store loadUser". Without the name its sentence says nothing.
    private static func spokenCall(_ text: String) -> String? {
        let whole = NSRange(text.startIndex..., in: text)
        guard callRegex.firstMatch(in: text, range: whole) != nil, let end = text.firstIndex(of: "(") else { return nil }
        return text[..<end].split { !$0.isLetter && !$0.isNumber }.joined(separator: " ")
    }

    /// A short command, such as `npm run build` or `git push --force`, is read like words.
    private static func spokenCommand(_ text: String) -> String? {
        let words = text.split(whereSeparator: \.isWhitespace).map(String.init)
        guard (1...5).contains(words.count), words.count > 1 || text.hasPrefix("-"), words.allSatisfy({ word in
            commandWordRegex.firstMatch(in: word, range: NSRange(word.startIndex..., in: word)) != nil
        }) else { return nil }
        return words.map { word in
            let bare = String(word.drop { $0 == "-" })
            return isFileOrPathLike(bare) ? spokenFileName(from: bare) : bare.replacingOccurrences(of: "_", with: " ")
        }.joined(separator: " ")
    }

    private static func scrubPathsHashesAndURLs(_ text: String) -> String {
        var s = text
        s = replacing(urlRegex, in: s) { match, src in
            guard let full = Range(match.range, in: src) else { return removedMark }
            let (_, trailing) = splitTrailingPunctuation(String(src[full]), characters: ".,;:!?)")
            return removedMark + trailing
        }
        s = replacing(uuidRegex, in: s) { _, _ in removedMark }
        s = replacing(labeledHashRegex, in: s) { _, _ in removedMark }
        s = replacing(hashRangeRegex, in: s) { _, _ in removedMark }

        s = replacing(pathTokenRegex, in: s) { match, src in
            guard let raw = captured(1, in: match, of: src) else { return "" }
            let (token, trailing) = splitTrailingPunctuation(raw, characters: ".:")
            guard shouldReplacePathToken(token) else { return raw }
            let spoken = spokenFileName(from: token)
            return (spoken.isEmpty ? removedMark : spoken) + trailing
        }

        s = replacing(bareFileRegex, in: s) { match, src in
            guard let token = captured(1, in: match, of: src) else { return "" }
            let lower = token.lowercased()
            if lower == "a.m" || lower == "p.m" {
                return String(src[Range(match.range, in: src)!])
            }
            if lower.hasPrefix(".env") {
                return Copy.Screen.labelEnvironmentFile
            }
            guard let ext = captured(2, in: match, of: src),
                  knownExtensions.contains(ext.lowercased()) else {
                return String(src[Range(match.range, in: src)!])
            }
            let spoken = spokenFileName(from: token)
            return spoken.isEmpty ? removedMark : spoken
        }

        s = replacing(hexLiteralRegex, in: s) { _, _ in removedMark }
        s = replacing(bareHashRegex, in: s) { match, src in
            guard let token = captured(1, in: match, of: src) else { return "" }
            return isBareCommitHash(token) ? removedMark : token
        }

        return s
    }

    private static func cleanupRemovedArtifacts(_ text: String) -> String {
        var s = text
        s = replacing(emptyParensRegex, in: s) { _, _ in "" }
        s = replacing(danglingCommitRegex, in: s) { _, _ in removedMark }
        s = replacing(danglingPrepositionRegex, in: s) { _, _ in "" }
        s = s.replacingOccurrences(of: removedMark, with: "")
        return s
    }

    private static func finalizeSpeechText(_ text: String) -> String {
        var s = text
        s = s.replacingOccurrences(of: "\u{2014}", with: ", ")
        s = s.replacingOccurrences(of: "\u{2013}", with: ", ")
        s = s.replacingOccurrences(of: " -- ", with: ", ")
        s = s.replacingOccurrences(of: "!", with: ".")
        s = s.replacingOccurrences(of: "\u{2192}", with: " to ")
        // Small pictures such as a check mark say nothing that the words don't.
        s.unicodeScalars.removeAll { $0.properties.isEmojiPresentation || (0x2700...0x27BF).contains($0.value) || $0.value == 0xFE0F }

        while s.contains("  ") {
            s = s.replacingOccurrences(of: "  ", with: " ")
        }
        s = s.replacingOccurrences(of: "\t", with: " ")
        s = s.replacingOccurrences(of: "\n", with: " ")
        while s.contains("  ") {
            s = s.replacingOccurrences(of: "  ", with: " ")
        }

        for mark in [",", ".", "?", ":", ";"] {
            s = s.replacingOccurrences(of: " \(mark)", with: mark)
        }
        s = s.replacingOccurrences(of: ",.", with: ".")
        s = s.replacingOccurrences(of: ":.", with: ".")
        s = s.replacingOccurrences(of: ";.", with: ".")
        s = s.replacingOccurrences(of: ":,", with: ",")
        s = s.replacingOccurrences(of: ",?", with: "?")
        while s.contains(",,") {
            s = s.replacingOccurrences(of: ",,", with: ",")
        }
        while s.contains("..") {
            s = s.replacingOccurrences(of: "..", with: ".")
        }

        s = s.trimmingCharacters(in: .whitespacesAndNewlines)
        while s.hasPrefix(",") || s.hasPrefix(".") || s.hasPrefix(":") || s.hasPrefix(";") {
            s.removeFirst()
            s = s.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        if s.hasSuffix(":") || s.hasSuffix(",") || s.hasSuffix(";") {
            s.removeLast()
            s = s.trimmingCharacters(in: .whitespacesAndNewlines)
            if !s.isEmpty && !".?".contains(s.last!) {
                s.append(".")
            }
        }
        if let first = s.first, first.isLowercase {
            s = first.uppercased() + s.dropFirst()
        }
        return s
    }

    private static func isHashLike(_ text: String) -> Bool {
        let lower = text.lowercased()
        if lower.hasPrefix("sha256:") || lower.hasPrefix("sha-256:")
            || lower.hasPrefix("sha1:") || lower.hasPrefix("sha-1:")
            || lower.hasPrefix("sha512:") || lower.hasPrefix("md5:") {
            return true
        }
        let full = NSRange(text.startIndex..<text.endIndex, in: text)
        if let m = uuidRegex.firstMatch(in: text, range: full), m.range == full {
            return true
        }
        if let m = hashRangeRegex.firstMatch(in: text, range: full), m.range == full {
            return true
        }
        return isBareCommitHash(text)
    }

    private static func isBareCommitHash(_ token: String) -> Bool {
        let isPrefixedHex = token.lowercased().hasPrefix("0x")
        let body = isPrefixedHex ? String(token.dropFirst(2)) : token
        guard (7...64).contains(body.count) else { return false }
        let isHex = body.allSatisfy {
            ("0"..."9").contains($0) || ("a"..."f").contains($0) || ("A"..."F").contains($0)
        }
        guard isHex else { return false }
        let hasDigit = body.contains { ("0"..."9").contains($0) }
        let hasHexLetter = body.contains { ("a"..."f").contains($0) || ("A"..."F").contains($0) }
        // Require both digits and hex letters for unprefixed short tokens so words like
        // "facade" and dates like "20261226" stay untouched.
        return isPrefixedHex || body.count >= 32 || (hasDigit && hasHexLetter)
    }

    private static func isURLLike(_ text: String) -> Bool {
        let lower = text.lowercased()
        return lower.hasPrefix("https://")
            || lower.hasPrefix("http://")
            || lower.hasPrefix("file://")
            || lower.hasPrefix("ssh://")
            || lower.hasPrefix("git@")
    }

    private static func looksLikeCodeExpression(_ text: String) -> Bool {
        let codeChars = CharacterSet(charactersIn: "{}()[];=<>$*\\|&^~`")
        if text.rangeOfCharacter(from: codeChars) != nil {
            return true
        }
        if text.contains("->") || text.contains("::") || text.hasPrefix("--") || text.hasPrefix("-") {
            return true
        }
        let words = text.split { $0.isWhitespace }
        return words.count > 2
    }

    private static func isFileOrPathLike(_ text: String) -> Bool {
        if shouldReplacePathToken(text) {
            return true
        }
        if text.lowercased().hasPrefix(".env") {
            return true
        }
        let base = stripLineSuffix(text).split(separator: "/").last.map(String.init) ?? text
        if let dot = base.lastIndex(of: "."), dot != base.startIndex {
            let ext = base[base.index(after: dot)...].lowercased()
            if knownExtensions.contains(ext) {
                return true
            }
        }
        return false
    }

    private static func shouldReplacePathToken(_ token: String) -> Bool {
        if token.hasPrefix("/") || token.hasPrefix("./") || token.hasPrefix("../") || token.hasPrefix("~/") {
            return true
        }
        let segments = token.split(separator: "/").map(String.init)
        guard segments.count >= 2 else { return false }

        // Keep numeric dates such as 12/26/2026 intact.
        if segments.allSatisfy({ !$0.isEmpty && $0.allSatisfy(\.isNumber) }) {
            return false
        }

        if let last = segments.last {
            let stripped = stripLineSuffix(last)
            let strippedLower = stripped.lowercased()
            if strippedLower.hasPrefix(".env") || wellKnownExtensionlessFiles.contains(strippedLower) {
                return true
            }
            if let dot = stripped.lastIndex(of: "."), dot != stripped.startIndex {
                let ext = stripped[stripped.index(after: dot)...].lowercased()
                if knownExtensions.contains(ext) {
                    return true
                }
            }
        }

        if let first = segments.first, first == first.lowercased(), knownDirectoryPrefixes.contains(first) {
            return true
        }

        return segments.contains { seg in
            seg.contains("_") || seg.hasPrefix(".")
        }
    }

    // MARK: - Unified diff parsing

    private static func splitTrailingPunctuation(_ raw: String, characters: String) -> (String, String) {
        var body = raw
        var trailing = ""
        while let last = body.last, characters.contains(last) {
            trailing.insert(last, at: trailing.startIndex)
            body.removeLast()
        }
        return (body, trailing)
    }

    private static func parseUnifiedDiff(_ rawDiff: String) -> [FileChange] {
        let lines = rawDiff.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        var order: [String] = []
        var counts: [String: (added: Int, removed: Int)] = [:]
        var currentPath: String?
        var pendingOldPath: String?
        var inHunk = false

        func register(_ path: String) {
            let clean = path.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !clean.isEmpty, clean != "/dev/null" else { return }
            if counts[clean] == nil {
                counts[clean] = (0, 0)
                order.append(clean)
            }
            currentPath = clean
        }

        for line in lines {
            if line.hasPrefix("diff --git ") {
                inHunk = false
                pendingOldPath = nil
                if let path = parseDiffGitPath(line) {
                    register(path)
                }
                continue
            }
            if line.hasPrefix("Binary files ") {
                inHunk = false
                pendingOldPath = nil
                if let path = parseBinaryDiffPath(line) {
                    register(path)
                }
                continue
            }
            if line.hasPrefix("--- ") {
                inHunk = false
                let path = stripDiffPrefix(String(line.dropFirst(4)))
                pendingOldPath = (path == "/dev/null") ? nil : path
                continue
            }
            if line.hasPrefix("+++ ") {
                inHunk = false
                let path = stripDiffPrefix(String(line.dropFirst(4)))
                if path != "/dev/null" {
                    register(path)
                } else if let pendingOldPath {
                    register(pendingOldPath)
                }
                pendingOldPath = nil
                continue
            }
            if line.hasPrefix("@@ ") {
                inHunk = true
                continue
            }
            guard inHunk, let path = currentPath else { continue }
            if line.hasPrefix("+") {
                counts[path, default: (0, 0)].added += 1
            } else if line.hasPrefix("-") {
                counts[path, default: (0, 0)].removed += 1
            }
        }

        return order.map { path in
            let entry = counts[path] ?? (0, 0)
            return FileChange(path: path, added: entry.added, removed: entry.removed)
        }
    }

    private static func parseDiffGitPath(_ line: String) -> String? {
        let rest = String(line.dropFirst("diff --git ".count))
        if let bRange = rest.range(of: " b/") {
            return String(rest[bRange.upperBound...])
        }
        return nil
    }

    private static func parseBinaryDiffPath(_ line: String) -> String? {
        guard let andRange = line.range(of: " and "),
              let differRange = line.range(of: " differ", options: .backwards) else {
            return nil
        }
        let target = String(line[andRange.upperBound..<differRange.lowerBound])
        return stripDiffPrefix(target)
    }

    private static func stripDiffPrefix(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix("a/") || trimmed.hasPrefix("b/") {
            return String(trimmed.dropFirst(2))
        }
        return trimmed
    }

    // MARK: - Morning report formatting

    private static func stoppedSentence(_ reason: String) -> String {
        let body = reason.hasSuffix(".") ? String(reason.dropLast()) : reason
        guard !body.isEmpty else { return "" }
        let chars = Array(body)
        let shouldLower = chars.count == 1 || (chars[0].isUppercase && !chars[1].isUppercase)
        let text = shouldLower ? body.prefix(1).lowercased() + body.dropFirst() : body
        return Copy.Screen.labelStoppedBecause("\(text)")
    }

    private static func spokenReadySection(_ items: [MorningReport.ReadyItem]) -> String {
        let shown = items.prefix(maxSpokenReportItems).map { item -> String in
            let title = cleanSentenceFragment(item.title)
            if let proof = item.proof {
                let cleanedProof = cleanProof(proof)
                if !cleanedProof.isEmpty {
                    return "\(title), \(cleanedProof)"
                }
            }
            return title
        }.filter { !$0.isEmpty }
        return formatSection(heading: Copy.Screen.labelReady, shown: shown, remaining: items.count - shown.count)
    }

    private static func spokenWaitingSection(_ items: [MorningReport.WaitingItem]) -> String {
        let shown = items.prefix(maxSpokenReportItems).map { item -> String in
            let title = cleanSentenceFragment(item.title)
            if let question = item.question.map(answer), !question.isEmpty {
                return "\(title). \(question)"
            }
            return title
        }.filter { !$0.isEmpty }
        return formatSection(heading: Copy.Screen.labelNeedsYou, shown: shown, remaining: items.count - shown.count)
    }

    private static func spokenNotDoneSection(
        _ items: [MorningReport.StoppedItem],
        stopReason: String?
    ) -> String {
        let shown = items.prefix(maxSpokenReportItems).map { item -> String in
            let title = cleanSentenceFragment(item.title)
            if let reason = item.reason.map(answer), !reason.isEmpty {
                // Skip repeating the shift stop reason when it matches the lone stopped task.
                let isDuplicateStop = items.count == 1
                    && stopReason?.lowercased() == reason.lowercased()
                if !isDuplicateStop {
                    return "\(title). \(reason)"
                }
            }
            return title
        }.filter { !$0.isEmpty }
        return formatSection(heading: Copy.Screen.labelNotDone, shown: shown, remaining: items.count - shown.count)
    }

    private static func formatSection(heading: String, shown: [String], remaining: Int) -> String {
        guard !shown.isEmpty else { return "" }
        let body = shown.map { item -> String in
            if let last = item.last, ".?!".contains(last) { return item }
            return "\(item)."
        }.joined(separator: " ")
        if remaining > 0 {
            return Copy.Screen.labelAndMore3("\(heading)", "\(body)", "\(spokenCount(remaining))")
        }
        return "\(heading): \(body)"
    }

    private static func cleanProof(_ raw: String) -> String {
        let withoutDeltas = replacing(proofLineDeltaRegex, in: raw) { _, _ in "" }
        let cleaned = answer(withoutDeltas)
        guard !cleaned.isEmpty else { return "" }
        let body = cleaned.hasSuffix(".") ? String(cleaned.dropLast()) : cleaned
        return body.prefix(1).lowercased() + body.dropFirst()
    }

    private static func cleanSentenceFragment(_ raw: String) -> String {
        let cleaned = answer(raw)
        return cleaned.hasSuffix(".") ? String(cleaned.dropLast()) : cleaned
    }

    static func spokenCost(_ cost: MorningReport.Cost) -> String? {
        var parts: [String] = []
        if let seconds = cost.durationSeconds, seconds > 0, let rounded = Int(exactly: seconds.rounded()) {
            parts.append(Copy.ReadAloud.totalTime("\(spokenDuration(rounded))"))
        }
        if let usd = cost.estimatedUSD, usd.isFinite, usd > 0 {
            let formatted = AppLanguage.current == "en" ? String(format: "%.2f", usd) : usd.formatted(.number.grouping(.never).precision(.fractionLength(2)).locale(AppLanguage.locale))
            parts.append(Copy.ReadAloud.about("\(formatted)"))
        } else if cost.localTasks > 0 {
            parts.append(Copy.ReadAloud.labelFree)
        }
        guard !parts.isEmpty else { return nil }
        let line = parts.joined(separator: ", ")
        return (line.prefix(1).uppercased() + line.dropFirst()) + "."
    }

    private static func spokenDuration(_ totalSeconds: Int) -> String {
        if totalSeconds < 60 { return Copy.Screen.labelUnderAMinute }
        let totalMinutes = totalSeconds / 60
        let hours = totalMinutes / 60
        let minutes = totalMinutes % 60
        let h = Copy.ReadAloud.hours(hours)
        let m = Copy.ReadAloud.minutes(minutes)
        if hours == 0 { return m }
        if minutes == 0 { return h }
        return Copy.ReadAloud.duration(h, m)
    }

    // MARK: - Formatting helpers

    private static func spokenFileName(from path: String) -> String {
        let withoutLine = stripLineSuffix(path.trimmingCharacters(in: .whitespacesAndNewlines))
        let trimmed = withoutLine.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let last = trimmed.split(separator: "/").last.map(String.init), !last.isEmpty else {
            return ""
        }
        if last.lowercased().hasPrefix(".env") {
            return Copy.Screen.labelEnvironmentFile
        }
        let stem: String
        if let dot = last.lastIndex(of: "."), dot != last.startIndex {
            stem = String(last[..<dot])
        } else {
            stem = last
        }
        let readable = stem
            .replacingOccurrences(of: "_", with: " ")
            .replacingOccurrences(of: "-", with: " ")
            .replacingOccurrences(of: ".", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        var collapsed = readable
        while collapsed.contains("  ") {
            collapsed = collapsed.replacingOccurrences(of: "  ", with: " ")
        }
        return collapsed
    }

    private static func stripLineSuffix(_ raw: String) -> String {
        let parts = raw.split(separator: ":", omittingEmptySubsequences: false).map(String.init)
        var end = parts.count
        while end > 1 && !parts[end - 1].isEmpty && parts[end - 1].allSatisfy(\.isNumber) {
            end -= 1
        }
        return parts[0..<end].joined(separator: ":")
    }

    private static func spokenCount(_ value: Int, capitalize: Bool = false) -> String {
        if AppLanguage.current != "en" {
            let formatter = NumberFormatter()
            formatter.locale = AppLanguage.locale
            formatter.numberStyle = .spellOut
            let spoken = formatter.string(from: NSNumber(value: value)) ?? CountWords.number(value)
            return capitalize ? String(spoken.prefix(1)).uppercased(with: AppLanguage.locale) + spoken.dropFirst() : spoken
        }
        let words = [
            "zero", "one", "two", "three", "four", "five", "six",
            "seven", "eight", "nine", "ten", "eleven", "twelve",
        ]
        let raw = (0..<words.count).contains(value) ? words[value] : String(value)
        return capitalize ? (raw.prefix(1).uppercased() + raw.dropFirst()) : raw
    }

    private static func spokenLines(_ count: Int) -> String {
        Copy.ReadAloud.lines(count, spokenCount(count))
    }

    private static func joinNaturalList(_ items: [String]) -> String {
        if AppLanguage.current != "en" {
            return items.formatted(.list(type: .and).locale(AppLanguage.locale))
        }
        switch items.count {
        case 0: return ""
        case 1: return items[0]
        case 2: return Copy.Screen.labelAnd("\(items[0])", "\(items[1])")
        default:
            return items.dropLast().joined(separator: ", ") + ", and " + items.last!
        }
    }

    private static func captured(_ group: Int, in match: NSTextCheckingResult, of source: String) -> String? {
        let range = match.range(at: group)
        guard range.location != NSNotFound, let swiftRange = Range(range, in: source) else {
            return nil
        }
        return String(source[swiftRange])
    }

    private static func replacing(
        _ regex: NSRegularExpression,
        in text: String,
        with transform: (NSTextCheckingResult, String) -> String
    ) -> String {
        let fullRange = NSRange(text.startIndex..<text.endIndex, in: text)
        let matches = regex.matches(in: text, range: fullRange)
        guard !matches.isEmpty else { return text }

        var result = text
        for match in matches.reversed() {
            guard let range = Range(match.range, in: result) else { continue }
            let replacement = transform(match, result)
            result.replaceSubrange(range, with: replacement)
        }
        return result
    }
}
