import Foundation

/// What the output of a test tool says: how many tests passed and failed.
public struct TestResults: Codable, Sendable, Hashable {
    public var passed = 0
    public var failed = 0
    public var skipped = 0
    /// Whether a tool told the numbers. Otherwise they are all zero.
    public var isCounted = false
    /// Three lines at most: which test, and why.
    public var firstFailure: String?
    /// The names of the tests that failed, 20 at most. Nil when the tool does not mark them.
    public var failures: [String]?

    public init() {}

    /// Adds up what all the tools in there say about themselves, since a script can start several.
    public init(reading output: String) {
        var reader = Reader()
        for line in Self.lines(of: output, with: Self.wordsOfSummaries) { reader.read(line) }
        reader.finish()
        self = reader.results
    }

    // MARK: - Counting

    private struct Count: Sendable, Hashable {
        var passed = 0
        var failed = 0
        var skipped = 0
    }

    private mutating func add(_ count: Count) {
        passed += count.passed
        failed += count.failed
        skipped += count.skipped
        isCounted = true
    }

    /// A line with none of these is not looked at, because there can be a hundred thousand.
    private static let wordsOfSummaries = [
        " passed", " failed", " skipped", " passing", " failing", " pending", " pass", " fail", " skip", "pass ", "fail ", "Ran ", "OK", "FAILED", "Tests", "ok ",
        "FAIL\t", "--- ", "Executed ", "Test Suite '", "completed", "Total:", " failure", " error",
    ].map { Array($0.utf8) }

    private struct Summary: Sendable {
        let pattern: Pattern
        let read: @Sendable ([String]) -> Count

        init(_ pattern: String, _ read: @escaping @Sendable ([String]) -> Count) { (self.pattern, self.read) = (Pattern(pattern), read) }

        /// All tests were counted, and then the ones that did not pass.
        static func rest(of all: String, _ failed: Int, _ skipped: Int) -> Count {
            Count(passed: max(0, (Int(all) ?? 0) - failed - skipped), failed: failed, skipped: skipped)
        }
    }

    private static let summaries: [Summary] = [
        // pytest: ==== 3 failed, 34 passed, 2 skipped in 0.12s ====
        Summary(#"=*\s*((?:\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)(?:, )?)+) in [\d.]+s(?: \([\d:]+\))?\s*=*"#) { found in
            let told = numbers(before: found[1])
            return Count(passed: told["passed", "xfailed", "xpassed"], failed: told["failed", "error", "errors"], skipped: told["skipped"])
        },
        // vitest: Tests  2 failed | 34 passed | 1 skipped (37)
        Summary(#"Tests\s+(\d+ .*)\(\d+\)"#) { found in
            let told = numbers(before: found[1])
            return Count(passed: told["passed"], failed: told["failed"], skipped: told["skipped", "todo"])
        },
        // jest: Tests:       2 failed, 1 skipped, 34 passed, 37 total
        Summary(#"Tests:\s+(\d+ .*), \d+ total"#) { found in
            let told = numbers(before: found[1])
            return Count(passed: told["passed"], failed: told["failed"], skipped: told["skipped", "todo"])
        },
        // node: ℹ pass 34, or # pass 34
        Summary(#"[ℹ#] (pass|fail|skipped|todo) (\d+)"#) { found in
            let count = Int(found[2]) ?? 0
            return Count(passed: found[1] == "pass" ? count : 0, failed: found[1] == "fail" ? count : 0, skipped: found[1] == "pass" || found[1] == "fail" ? 0 : count)
        },
        // mocha: 34 passing (12ms), bun: 34 pass, playwright: 34 passed (12.3s)
        Summary(#"(\d+) (passing|pass|passed|flaky|failing|fail|failed|pending|skip|skipped|todo|did not run)(?: \([\d.]+ ?m?s?\))?"#) { found in
            let count = Int(found[1]) ?? 0
            if found[2].hasPrefix("pass") || found[2] == "flaky" { return Count(passed: count) }
            return found[2].hasPrefix("fail") ? Count(failed: count) : Count(skipped: count)
        },
        // cargo: test result: ok. 34 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out
        Summary(#"test result: .*"#) { found in
            let told = numbers(before: found[0])
            return Count(passed: told["passed"], failed: told["failed"], skipped: told["ignored"])
        },
        // cargo nextest: Summary [   0.12s] 37 tests run: 34 passed (1 slow), 2 failed, 1 skipped
        Summary(#"Summary \[.*\] .*tests? run: (.*)"#) { found in
            let told = numbers(before: found[1])
            return Count(passed: told["passed"], failed: told["failed"], skipped: told["skipped"])
        },
        // phpunit: Tests: 37, Assertions: 50, Failures: 2.
        Summary(#"Tests: \d+, Assertions: .*"#) { found in
            let told = numbers(after: found[0])
            return Summary.rest(of: String(told["tests"]), told["failures", "errors"], told["skipped", "incomplete"])
        },
        Summary(#"OK \((\d+) tests?, \d+ assertions?\)"#) { Count(passed: Int($0[1]) ?? 0) },
        // maven, once for each module. The lines for each class tell the time as well.
        Summary(#"(?:\[\w+\] )?(Tests run: \d+, Failures: \d+, Errors: \d+, Skipped: \d+)"#) { found in
            let told = numbers(after: found[1])
            return Summary.rest(of: String(told["run"]), told["failures", "errors"], told["skipped"])
        },
        // gradle, which only says it when something failed: 37 tests completed, 2 failed
        Summary(#"(\d+) tests? completed(.*)"#) { found in
            let told = numbers(before: found[2])
            return Summary.rest(of: found[1], told["failed"], told["skipped"])
        },
        // dotnet, once for each project: Failed!  - Failed:     2, Passed:    34, Skipped:     1, Total:    37
        Summary(#"(?:Passed|Failed)!\s+- (.*Total:.*)"#) { found in
            let told = numbers(after: found[1])
            return Count(passed: told["passed"], failed: told["failed"], skipped: told["skipped"])
        },
        // rspec and mix: 37 examples, 2 failures, 1 pending
        Summary(#"(?:\d+ [a-z]+, )*(\d+) (?:examples?|tests?), (\d+) failures?(.*)"#) { found in
            Summary.rest(of: found[1], Int(found[2]) ?? 0, numbers(before: found[3])["pending", "skipped", "excluded"])
        },
        // deno: ok | 34 passed | 0 failed | 1 ignored (12ms)
        Summary(#"(?:ok|FAILED) \| (\d+ passed.*)"#) { found in
            let told = numbers(before: found[1])
            return Count(passed: told["passed"], failed: told["failed"], skipped: told["ignored"])
        },
        // dart and flutter: 00:01 +34 ~1 -2: Some tests failed.
        Summary(#"[\d:]+ \+(\d+)(?: ~(\d+))?(?: -(\d+))?: (?:All tests passed!|Some tests failed\.)"#) { found in
            Count(passed: Int(found[1]) ?? 0, failed: Int(found[3]) ?? 0, skipped: Int(found[2]) ?? 0)
        },
        // ctest: 95% tests passed, 2 tests failed out of 37
        Summary(#"\d+% tests passed, (\d+) tests? failed out of (\d+)"#) { Summary.rest(of: $0[2], Int($0[1]) ?? 0, 0) },
    ]

    private static let unittestCount = Pattern(#"Ran (\d+) tests? in [\d.]+s"#)
    private static let unittestEnd = Pattern(#"(?:OK|FAILED)(?: \((.*)\))?"#)
    private static let goPackage = Pattern(#"(ok|FAIL)\s+\S+\s+(?:\(cached\)|[\d.]+s|\[.* failed\]).*"#)
    private static let goTest = Pattern(#"--- (PASS|FAIL|SKIP): \S+ \([\d.]+s\)"#)
    private static let swiftRun = Pattern(#"\S+ Test run with (\d+) tests?.* (passed|failed) after .*"#)
    private static let swiftTest = Pattern(#"\S+ Test (?:"|[^\s"(]+\().* (failed after .*|skipped(?:: .*|\.)?)"#)
    private static let xctestSuite = Pattern(#"Test Suite '(?:All|Selected) tests' (?:passed|failed) at .*"#)
    private static let xctestCount = Pattern(#"Executed (\d+) tests?, with (?:(\d+) tests? skipped and )?(\d+) failures?.*"#)

    /// Goes from line to line. Some tools need more than one to say it.
    private struct Reader {
        var results = TestResults()
        private var unittest: Int?
        private var xctest: Count?
        private var isAboutAll = false
        private var swiftTests = Count()
        /// Go only tells which packages passed, unless it was asked for every test.
        private var packages = Count()
        private var tests = Count()

        mutating func read(_ line: String) {
            if let found = goPackage(line) {
                if found[1] == "ok" { packages.passed += 1 } else { packages.failed += 1 }
                return
            }
            if let found = goTest(line) {
                if found[1] == "PASS" { tests.passed += 1 } else if found[1] == "FAIL" { tests.failed += 1 } else { tests.skipped += 1 }
                return
            }
            let text = line.trimmingCharacters(in: .whitespaces)
            if let found = unittestCount(text) {
                unittest = Int(found[1])
            } else if let ran = unittest, let found = unittestEnd(text) {
                // Failures that were expected are fine, and successes that were not expected are none.
                let told = numbers(after: found[1].replacingOccurrences(of: "expected failures", with: "expected"))
                results.add(Summary.rest(of: String(ran), told["failures", "errors", "successes"], told["skipped"]))
                unittest = nil
            } else if let found = swiftRun(text) {
                // How many failed only stands in the lines before.
                results.add(Summary.rest(of: found[1], found[2] == "failed" ? max(1, swiftTests.failed) : 0, swiftTests.skipped))
                swiftTests = Count()
            } else if let found = swiftTest(text) {
                if found[1].hasPrefix("failed") { swiftTests.failed += 1 } else { swiftTests.skipped += 1 }
            } else if xctestSuite(text) != nil {
                isAboutAll = true
            } else if let found = xctestCount(text) {
                // XCTest says it for each suite, and at the end for all of them.
                let count = Summary.rest(of: found[1], Int(found[3]) ?? 0, Int(found[2]) ?? 0)
                if isAboutAll, count != Count() { results.add(count) }
                if isAboutAll { xctest = nil } else if count != Count() { xctest = count }
                isAboutAll = false
            } else if let (summary, found) = summaries.lazy.compactMap({ summary in summary.pattern(text).map { (summary, $0) } }).first {
                results.add(summary.read(found))
            }
        }

        mutating func finish() {
            if let xctest { results.add(xctest) }
            // With every test told, the packages would count them once more. Go tells failed tests always.
            if tests.passed > 0 { results.add(tests) } else if packages != Count() { results.add(packages) }
        }
    }

    /// Numbers with the word that follows, such as "3 failed, 34 passed".
    private static func numbers(before text: String) -> Told { Told(numberThenWord, text, number: 1, word: 2) }
    /// Numbers with the word in front, such as "Failures: 2".
    private static func numbers(after text: String) -> Told { Told(wordThenNumber, text, number: 2, word: 1) }
    private static let numberThenWord = Pattern(anywhere: #"(\d+) ([A-Za-z]+)"#)
    private static let wordThenNumber = Pattern(anywhere: #"([A-Za-z]+)[:=]\s*(\d+)"#)

    private struct Told {
        private var counts: [String: Int] = [:]

        init(_ pattern: Pattern, _ text: String, number: Int, word: Int) {
            for found in pattern.all(in: text) { counts[found[word].lowercased(), default: 0] += Int(found[number]) ?? 0 }
        }

        subscript(words: String...) -> Int { words.reduce(0) { $0 + (counts[$1] ?? 0) } }
    }

    // MARK: - Reading lines

    /// A regular expression for a whole line, or for something in it. Compiled once, since it is used for thousands.
    struct Pattern: Sendable {
        private let expression: NSRegularExpression

        init(_ line: String) { expression = try! NSRegularExpression(pattern: "\\A(?:\(line))\\z") }
        init(anywhere pattern: String) { expression = try! NSRegularExpression(pattern: pattern) }

        /// What stands in the line and in each group. A group that is not there is empty.
        func callAsFunction(_ line: String) -> [String]? {
            expression.firstMatch(in: line, range: NSRange(line.startIndex..., in: line)).map { Self.groups(of: $0, in: line) }
        }

        func all(in text: String) -> [[String]] {
            expression.matches(in: text, range: NSRange(text.startIndex..., in: text)).map { Self.groups(of: $0, in: text) }
        }

        private static func groups(of match: NSTextCheckingResult, in text: String) -> [String] {
            (0..<match.numberOfRanges).map { Range(match.range(at: $0), in: text).map { String(text[$0]) } ?? "" }
        }
    }

    /// The lines that have one of these words in them. What a tool says is never as long as some lines in a log.
    static func lines(of output: String, with words: [[UInt8]]) -> [String] {
        var output = output, found: [String] = []
        output.withUTF8 { bytes in
            guard var start = bytes.baseAddress else { return }
            let end = start + bytes.count
            while start < end {
                let next = UnsafePointer(memchr(start, 0x0A, end - start)?.assumingMemoryBound(to: UInt8.self)) ?? end
                var line = UnsafeBufferPointer(start: start, count: next - start)
                start = next + 1
                if line.last == 0x0D { line = .init(rebasing: line.dropLast()) }
                // Of a progress line that was written over again and again, only the last state counts.
                if memchr(line.baseAddress, 0x0D, line.count) != nil, let last = line.lastIndex(of: 0x0D) { line = .init(rebasing: line[(last + 1)...]) }
                if line.count < 2000, words.contains(where: { memmem(line.baseAddress, line.count, $0, $0.count) != nil }) {
                    found.append(String(decoding: line, as: UTF8.self))
                }
            }
        }
        return found
    }

    /// Without colours and other signs for a terminal.
    public static func plain(_ text: String) -> String {
        var text = text
        guard text.withUTF8({ memchr($0.baseAddress, 0x1B, $0.count) }) != nil else { return text }
        var kept: [UInt8] = []
        var bytes = text.utf8.makeIterator()
        while let byte = bytes.next() {
            guard byte == 0x1B else { kept.append(byte); continue }
            switch bytes.next() {
            case UInt8(ascii: "["):
                while let next = bytes.next(), !(0x40...0x7E).contains(next) {}
            case UInt8(ascii: "]"):
                // Up to a bell, or an escape and a backslash.
                while let next = bytes.next(), next != 0x07 { if next == 0x1B { _ = bytes.next(); break } }
            default: break
            }
        }
        return String(decoding: kept, as: UTF8.self)
    }
}
