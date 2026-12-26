import Foundation
import Testing
@testable import Shared

struct CheckTests {
    private func check(_ name: String, _ state: Work.Checks.State? = nil, passed: Int = 0, failed: Int = 0, isOld: Bool = false, isChosen: Bool = true, first: String? = nil, at: String? = "2026-12-25T17:40:02Z") -> Check {
        Check(id: name, name: name, command: name, isChosen: isChosen, result: state.map {
            Check.Result(state: $0, isOld: isOld, passed: passed, failed: failed, seconds: 12, at: at, firstFailure: first, place: "copy")
        })
    }

    private func words(_ checks: [Check]?, _ work: Work.Checks? = nil) -> ChecksWords {
        ChecksWords(checks.map { CheckList(checks: $0) }, work: work, project: "fieldnotes")
    }

    // MARK: Reading

    @Test func aListIsReadKindly() throws {
        let list = try Made.decode(CheckList.self, ["checks": [
            ["id": "1", "name": "pytest", "command": "pytest", "folder": ".", "is_chosen": true, "result": ["state": "old", "passed": 30, "failed": 2]],
            ["id": "2", "folder": "web"], ["name": "no id"],
        ]])
        #expect(list.checks.map(\.id) == ["1", "2"])
        #expect(!list.byItself)
        // An old result still says how it went.
        #expect(list.checks[0].result?.state == .failed && list.checks[0].result?.isOld == true)
        #expect(list.checks[0].folder == nil && list.checks[1].folder == "web")
        #expect(list.checks[1].name == "2" && !list.checks[1].isChosen)
        #expect(list.chosen.map(\.id) == ["1"])
    }

    // MARK: The words

    @Test func beforeAnythingRan() {
        #expect(words(nil).stage == .looking)
        #expect(words([]).stage == .nothing)
        #expect(words([check("pytest", isChosen: false)]).stage == .choose)
        #expect(words([check("pytest")]).stage == .notRun)
        #expect(words([check("pytest")]).note == Copy.Checks.notRunNote(["pytest"], "fieldnotes"))
    }

    @Test func whileTheyRun() {
        let runs = words([check("ruff", .passed), check("pytest", .running)])
        #expect(runs.stage == .running && runs.title == Copy.Checks.running("pytest"))
        #expect(runs.note == Copy.Checks.inCopy)
        // The state of the work arrives sooner than the list.
        let sooner = words([check("pytest", .passed)], Work.Checks(state: .running, name: "pytest", place: "folder"))
        #expect(sooner.stage == .running && sooner.title == Copy.Checks.running("pytest"))
        #expect(words([check("pytest")], Work.Checks(state: .waiting)).stage == .waiting)
        #expect(words([check("pytest", .waiting)]).stage == .waiting)
    }

    @Test func aResultCountsForWhatWasChecked() {
        let good = words([check("ruff", .passed), check("pytest", .passed, passed: 34)])
        #expect(good.note?.hasSuffix(Copy.Checks.secretChanges) == true)
        #expect(good.stage == .passed && good.title == Copy.Checks.numbers(passed: 34, failed: 0))
        #expect(good.firstFailure == nil)
        let bad = words([check("ruff", .passed), check("pytest", .failed, passed: 32, failed: 2, first: "assert 1 == 2")])
        #expect(bad.stage == .failed && bad.title == Copy.Checks.numbers(passed: 32, failed: 2))
        #expect(bad.firstFailure?.check == "pytest" && bad.firstFailure?.text == "assert 1 == 2")
        #expect(bad.note?.hasPrefix(Copy.Checks.wasInCopy) == true)
    }

    @Test func anOldResultIsNoResult() {
        let old = words([check("pytest", .passed, passed: 34, isOld: true)])
        #expect(old.stage == .old && old.firstFailure == nil)
        #expect(old.note == Copy.Checks.oldNote(Copy.Checks.numbers(passed: 34, failed: 0), TimestampFormatter.short("2026-12-25T17:40:02Z")))
        #expect(words([check("pytest", .passed)], Work.Checks(state: .old)).stage == .old)
        #expect(words([check("pytest", .stopped)]).stage == .stopped)
    }

    @Test func aFailureWithoutNumbersIsNotHiddenByOthers() {
        #expect(ChecksWords.sum([check("pytest", .passed, passed: 34), check("build", .failed)]) == Copy.Checks.failed("build"))
        #expect(ChecksWords.sum([check("lint", .failed), check("build", .failed), check("pytest", .passed)]) == Copy.Checks.someFailed(2, of: 3))
        #expect(ChecksWords.sum([check("build", .passed)]) == Copy.Checks.passed("build"))
        #expect(ChecksWords.sum([check("build", .passed), check("lint", .passed)]) == Copy.Checks.allPassed(2))
    }

    @Test func whatOnlyTheMacKnowsIsSaid() {
        func failed(_ line: String?, reason: String? = nil, first: String? = nil) -> Check {
            Check(id: "1", name: "Tests", isChosen: true, result: Check.Result(state: .failed, firstFailure: first, line: line, reason: reason))
        }
        #expect(ChecksWords.sum([failed("npm is not installed", reason: "no_program")]) == "npm is not installed")
        #expect(ChecksWords.sum([failed("Tests couldn’t start")]) == "Tests couldn’t start")
        // The first failure says more than that it failed.
        #expect(ChecksWords.sum([failed("Tests failed", first: "error: no such module")]) == Copy.Checks.failed("Tests"))
        #expect(ChecksWords.sum([failed(nil)]) == Copy.Checks.failed("Tests"))
        #expect(ChecksWords.sum([failed("Tests timed out", reason: "time", first: "error: x")]) == "Tests timed out")
    }

    @Test func theRowOfOneCheck() {
        #expect(check("pytest", .passed, passed: 34).outcome == Copy.Checks.rowPassed(34))
        #expect(check("pytest", .failed).outcome == Copy.Checks.rowFailed(0))
        #expect(check("pytest").outcome == nil)
        #expect(check("pytest", .passed).mark == .arrived)
        #expect(check("pytest", .passed, isOld: true).mark == .done)
        #expect(check("pytest", .failed).mark == .failed)
        #expect(Check(id: "1", name: "Tests", command: "npm test", folder: "web").words == Copy.Checks.command("npm test", in: "web"))
    }

    // MARK: A command of one's own

    @Test func rulesAndGapsFitIntoANarrowBox() {
        let rule = String(repeating: "=", count: 28)
        #expect(CheckOutput.tidy("\(rule) test session starts \(rule)") == "=== test session starts ===")
        #expect(CheckOutput.tidy("tests/test_dates.py ........FF" + String(repeating: " ", count: 43) + "[ 41%]") == "tests/test_dates.py ........FF  [ 41%]")
        // What stands at the left keeps its place, and a short line is left alone.
        let code = "            return datetime.strptime(text.strip(), form).date()"
        #expect(CheckOutput.tidy(code) == code)
        #expect(CheckOutput.tidy("a      b ---------") == "a      b ---------")
        let blocks = CheckOutput.adding("\(rule) FAILURES \(rule)\nassert 1 == 2\n", to: [])
        #expect(blocks.map(\.text) == ["=== FAILURES ===\nassert 1 == 2\n"])
    }

    @Test func aPhoneMayNotChangeTheCommand() {
        #expect("  npm test \u{2014} \u{2014}watch\n".asCommand == "npm test -- --watch")
        #expect("echo \u{201C}it\u{2019}s\u{201D}".asCommand == "echo \"it's\"")
        #expect(" \n".asCommand.isEmpty)
    }

    @Test func whatMayRunIsNamedOrWritten() throws {
        let body = try JSONEncoder().encode([ChosenCheck.known("c1"), .own("make test")])
        #expect(String(decoding: body, as: UTF8.self) == #"["c1",{"command":"make test"}]"#)
    }

    // MARK: What they print

    private func text(_ pieces: String...) -> [CheckOutput.Block] { pieces.reduce([]) { CheckOutput.adding($1, to: $0) } }

    @Test func piecesJoinIntoLines() {
        #expect(text("one\ntw", "o\n").map(\.text) == ["one\ntwo\n"])
        #expect(text("one\r\ntwo").map(\.text) == ["one\ntwo"])
        #expect(text("a\nb\nc").first?.lines == 3)
    }

    @Test func aLineThatStartsOverTakesItsOwnPlace() {
        #expect(text("tests\n10%", "\r50%", "\r100%\ndone").map(\.text) == ["tests\n100%\ndone"])
        // As in a terminal it stays until something is written over it.
        #expect(text("tests\n50%\r").map(\.text) == ["tests\n50%"])
        #expect(text("tests\n50%\r", "done").map(\.text) == ["tests\ndone"])
        // The end of a line can come in two pieces, or be written twice.
        #expect(text("one", "\r", "\ntwo").map(\.text) == ["one\ntwo"])
        #expect(text("one\r\r\ntwo").map(\.text) == ["one\ntwo"])
    }

    @Test func onlyTheEndIsKept() {
        let line = (0..<CheckOutput.blockLines).map { "line \($0)" }.joined(separator: "\n")
        let blocks = text(line, "\nnext")
        #expect(blocks.map(\.id) == [0, 1])
        #expect(blocks[1].text == "next")
        let many = (0..<(CheckOutput.mostBlocks + 3)).reduce([CheckOutput.Block]()) { blocks, _ in
            CheckOutput.adding(String(repeating: "x\n", count: CheckOutput.blockLines), to: blocks)
        }
        #expect(many.count == CheckOutput.mostBlocks)
        // The ones that stay keep their numbers.
        #expect(many.last!.id - many.first!.id == CheckOutput.mostBlocks - 1)
        #expect(many.first!.id > 0)
    }

    @MainActor
    @Test func outputOfEveryCheckStaysApart() {
        let output = CheckOutput()
        output.add("a", to: "ruff")
        output.add("b\n", to: "pytest")
        output.add("c", to: "pytest")
        output.show()
        #expect(output.blocks["ruff"]?.map(\.text) == ["a"])
        #expect(output.blocks["pytest"]?.map(\.text) == ["b\nc"])
        #expect(output.latest == "pytest")
        output.clear()
        #expect(output.blocks.isEmpty && output.latest == nil)
    }
}
