import Foundation

extension TestResults {
    /// Which test failed first and why, or what a compiler or linter found first. Three lines at most.
    public static func firstFailure(in output: String) -> String? {
        let lines = output.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).map { $0.utf8.count < 2000 ? String($0) : $0.prefix(300) + "…" }
        var weak: [String]?
        for (index, line) in lines.enumerated() where mayTell(line) {
            if let found = failure(at: index, line, in: lines) { return joined(found) }
            if weak == nil { weak = sign(at: index, line, in: lines) }
        }
        // Nothing in there looks like a test or a place in a file. The last words are usually the ones that say why.
        return joined(weak ?? lines.filter { $0.contains(where: \.isLetter) }.suffix(3))
    }

    /// The names of the tests that failed, in the words of the tool, each of them once.
    public static func failures(in output: String, most: Int = 20) -> [String]? {
        var names: [String] = [], short: [String] = []
        for line in Self.lines(of: output, with: words) where names.count < most {
            if let found = marksOfTests.lazy.compactMap({ mark in mark.pattern(line)?[mark.name] }).first {
                let name = found.trimmingCharacters(in: CharacterSet(charactersIn: "\" "))
                if !names.contains(name), noName(name) == nil { names.append(name) }
            } else if short.count < most, line.contains("::"), let found = pytestShort(line) {
                short.append(found[1])
            }
        }
        // Pytest can be told to leave out everything but these.
        let found = names.isEmpty ? short : names
        return found.isEmpty ? nil : found
    }

    /// Lines with the sign of a failed test that are about something else.
    private static let noName = Pattern(#"failing tests:?|.*# (?:SKIP|TODO).*|\d+ problems?.*"#)
    private static let marksOfTests: [(pattern: Pattern, name: Int)] = [
        (pytestTest, 1), (unittestTest, 1), (jestTest, 1), (vitestTest, 1), (nodeTest, 1), (tapTest, 1), (bunTest, 1), (denoTest, 1), (cargoTest, 1), (goTest, 1),
        (swiftTest, 1), (xcTest, 2), (mavenTest, 1),
    ]

    private static func joined(_ lines: [String]) -> String? {
        let kept = lines.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }.prefix(3)
        return kept.isEmpty ? nil : kept.map { $0.count > 300 ? $0.prefix(299) + "…" : $0 }.joined(separator: "\n")
    }

    /// Quick, because there can be a hundred thousand lines.
    private static func mayTell(_ line: String) -> Bool {
        var line = line
        return line.withUTF8 { bytes in
            words.contains { memmem(bytes.baseAddress, bytes.count, $0, $0.count) != nil }
        }
    }

    private static let words = [
        "rror", "ERROR", "FAIL", "fail", "●", "✖", "✘", "not ok", " 1) ", "___", "stdout ----", "--> ", " => ", "xception", ".py:", ".go:", ".rb:", ".php:",
        "***", "recorded an issue",
    ].map { Array($0.utf8) }

    /// The next lines that say something.
    private static func following(_ index: Int, in lines: [String], _ most: Int = 2, until isEnd: (String) -> Bool = { _ in false }) -> [String] {
        var found: [String] = []
        for line in lines.dropFirst(index + 1).prefix(40) {
            if isEnd(line) || found.count == most { break }
            if line.contains(where: { $0.isLetter || $0.isNumber }) { found.append(line) }
        }
        return found
    }

    private static let pytestTest = Pattern(#"_{3,} (.+?) _{3,}"#)
    private static let pytestBar = Pattern(#"[_=]{3,} .+ [_=]{3,}"#)
    private static let pytestPlace = Pattern(#"\S+:\d+: .*"#)
    private static let pytestShort = Pattern(#"(?:FAILED|ERROR) (\S+(?:::.+?)?)(?: - (.*))?"#)
    private static let unittestTest = Pattern(#"(?:FAIL|ERROR): (\S+ \(.*\)).*"#)
    private static let exception = Pattern(#"(?:[\w.]+\.)?\w*(?:Error|Exception|Failure)(?::.*)?"#)
    private static let jestTest = Pattern(#"\s*● (?!Console)(.+)"#)
    private static let vitestTest = Pattern(#"\s*FAIL\s+(\S.* > .+)"#)
    private static let nodeTest = Pattern(#"\s*✖ (.+?)(?: \([\d.]+ms\))?"#)
    private static let tapTest = Pattern(#"\s*not ok \d+ - (.+)"#)
    private static let bunTest = Pattern(#"\(fail\) (.+?)(?: \[[\d.]+m?s\])?"#)
    private static let firstOfList = Pattern(#"\s+1\) (.+?)(?: [─-]{3,})?"#)
    private static let denoTest = Pattern(#"(\S.*) => \S+:\d+:\d+"#)
    private static let cargoTest = Pattern(#"---- (.+) stdout ----"#)
    private static let goTest = Pattern(#"\s*--- FAIL: (\S+).*"#)
    private static let swiftTest = Pattern(#"\S+ Test (.+?) recorded an issue.*? at (\S+?): (.*)"#)
    private static let xcTest = Pattern(#"(\S+?:\d+): error: (-\[.+?\]|\S+) : (.*)"#)
    private static let mavenTest = Pattern(#"\[ERROR\]\s+(\S+\.\S+:\d+.*)"#)
    private static let place = Pattern(#"\s*(?:error )?\S*[^\s:(][(:]\d+(?:[:,]\d+\)?)?\)?:? (?:- )?(?:fatal )?error\b.*"#)
    private static let rustError = Pattern(#"error(?:\[E\d+\])?: .*"#)
    private static let arrow = Pattern(#"\s*--> (\S+:\d+:\d+)"#)
    private static let eslint = Pattern(#"\s+(\d+:\d+)\s+error\s+(.+)"#)
    private static let bundler = Pattern(#"(?:[✘X] \[ERROR\]|ERROR in) (.+)"#)
    private static let plainPlace = Pattern(#"\S+\.(?:py|pyi|go|c|cc|cpp|m|rb|php):\d+(?::\d+)?: (?!.*(?:[Ww]arning|: note)).+"#)

    /// Tests by the way each tool marks them, and places in a file.
    private static func failure(at index: Int, _ line: String, in lines: [String]) -> [String]? {
        if let found = pytestTest(line) {
            // The name, the first line that says what was wrong, and where.
            let rest = lines.dropFirst(index + 1).prefix(400)
            let block = rest.prefix { pytestBar($0) == nil }
            return [found[1]] + block.filter { $0.hasPrefix("E  ") }.prefix(1).map { String($0.dropFirst()) } + block.suffix(40).filter { pytestPlace($0) != nil }.suffix(1)
        }
        if let found = pytestShort(line), line.contains("::") || line.contains(".py") { return [found[1], found[2]] }
        if let found = unittestTest(line) {
            // After the way there comes the error itself.
            return [found[1]] + lines.dropFirst(index + 1).prefix(200).filter { exception($0) != nil }.prefix(1)
        }
        if let found = jestTest(line) { return [found[1]] + following(index, in: lines) }
        if let found = vitestTest(line) { return [found[1]] + following(index, in: lines, 1) }
        if let found = nodeTest(line), !found[1].hasPrefix("failing tests") {
            return [found[1]] + lines.dropFirst(index + 1).prefix(400).filter { exception($0.trimmingCharacters(in: .whitespaces).components(separatedBy: " [")[0]) != nil }.prefix(1)
        }
        if let found = tapTest(line), !line.contains("# SKIP"), !line.contains("# TODO") {
            return [found[1]] + lines.dropFirst(index + 1).prefix(30).filter { $0.contains("error:") }.prefix(1)
        }
        if let found = bunTest(line) { return [found[1]] + lines[..<index].suffix(40).filter { $0.hasPrefix("error: ") }.suffix(1) }
        if let found = firstOfList(line) { return [found[1]] + following(index, in: lines) }
        if let found = denoTest(line) { return [found[1]] + following(index, in: lines, 1) }
        if let found = cargoTest(line) { return [found[1]] + following(index, in: lines) }
        if let found = goTest(line) { return [found[1]] + following(index, in: lines) { !$0.hasPrefix(" ") } }
        if let found = swiftTest(line) { return ["\(found[1]) at \(found[2])", found[3]] }
        if let found = xcTest(line) { return ["\(found[2]) at \(found[1])", found[3]] }
        if let found = mavenTest(line) { return [found[1]] }
        if place(line) != nil { return [line] }
        if rustError(line) != nil, let next = lines.dropFirst(index + 1).first, let found = arrow(next) { return [line, found[1]] }
        if let found = arrow(line), index > 0, !lines[index - 1].hasPrefix("warning") { return [lines[index - 1], found[1]] }
        if let found = eslint(line) {
            // The file stands above its messages.
            let file = lines[..<index].suffix(2000).last { !$0.isEmpty && !$0.hasPrefix(" ") }
            return [(file.map { "\($0):" } ?? "") + found[1], found[2].replacingOccurrences(of: #"\s{2,}"#, with: "  ", options: .regularExpression)]
        }
        if let found = bundler(line) { return [found[1]] + following(index, in: lines, 1) }
        if plainPlace(line) != nil { return [line] }
        return nil
    }

    private static let npm = Pattern(#"npm (?:error|ERR!) (Missing script.*)"#)
    private static let make = Pattern(#"g?make(?:\[\d+\])?: \*\*\* .*"#)
    private static let anyError = Pattern(#"\s*(?:\S+: )?(?:fatal error|[Ff]atal|[Ee]rror|ERROR|Failed to compile)\b.*"#)

    /// Signs of something that went wrong, and could also be about something else.
    private static func sign(at index: Int, _ line: String, in lines: [String]) -> [String]? {
        if let found = npm(line) { return [found[1]] }
        // It only says that something failed. What it was stands before.
        if make(line) != nil { return lines[..<index].suffix(20).filter { $0.contains(where: \.isLetter) }.suffix(2) + [line] }
        if exception(line) != nil { return [line] }
        return anyError(line) != nil ? [line] + following(index, in: lines, 1) : nil
    }
}
