import Foundation
import Testing
@testable import Shared

struct MainTests {
    @Test func onlyCompleteLineGroupsCanBeRestored() {
        var group = WorkPiece.Lost(path: "f", lines: ["b"], line: 2)
        #expect(group.proposedFile("a\nc\n") == "a\nb\nc\n")
        #expect(group.proposedFile("a\nb\nc\n") == nil)
        group.isBack = true
        #expect(group.proposedFile("a\nc\n") == nil)
        #expect(group.proposedFile("a\nb\nc\n") == "a\nc\n")
        group.more = 1
        #expect(group.proposedFile("a\nb\nc\n") == nil)
    }

    private func marks(_ words: MainWords) -> [Work.Landing.Step: StatusMark.Kind?] {
        Dictionary(uniqueKeysWithValues: words.steps.map { ($0.step, $0.mark) })
    }

    @Test func mainKeepsTheClashLocations() throws {
        let note = "test_a.py, 8-11, 12-15"
        let work = try Made.work("needs_you", "clash", "", [
            "main": ["state": "open", "solutions": [note]]
        ])
        #expect(work.main?.solutions == [note])
        #expect(Made.work("checked_behind").main?.solutions == [])
    }

    @Test func everyStepSaysHowFarItIs() {
        let words = MainWords(Made.work("landing"))
        #expect(words.title == Copy.Main.landing("main"))
        #expect(words.steps.map(\.step) == [.commit, .compare, .takeIn, .check, .merge, .prove])
        #expect(marks(words)[.merge] == .arrived)
        #expect(marks(words)[.prove] == .working)
        #expect(words.since != nil)
    }

    /// The Mac looks at both sides before it commits, so nothing is ticked and open again.
    @Test func nothingIsTickedBeforeItIsCommitted() throws {
        func words(open: Int) throws -> MainWords {
            MainWords(try Made.work("working", "landing", "", [
                "changes": ["files": 2, "open_files": open], "main": ["state": "open", "branch": "main"],
                "landing": ["step": "compare", "line": "Comparing with main", "place": 1],
            ]))
        }
        #expect(marks(try words(open: 2))[.commit] == .working)
        #expect(marks(try words(open: 2))[.compare] == .done)
        #expect(marks(try words(open: 0))[.commit] == .arrived)
        #expect(marks(try words(open: 0))[.compare] == .working)
    }

    @Test func whoeverWaitsHasBegunNothing() {
        let words = MainWords(Made.work("landing_waits"))
        #expect(words.notes == [Made.work("landing_waits").landing?.line])
        #expect(words.steps.allSatisfy { $0.mark == .done })
    }

    @Test func beforeItBeginsTheStepsSayWhatItWillDo() {
        let words = MainWords(Made.work("checked_behind"))
        #expect(words.title == Copy.Main.open("main"))
        #expect(words.steps.map(\.step) == [.commit, .compare, .takeIn, .check, .merge, .prove])
        #expect(words.steps.allSatisfy { $0.mark == nil })
        #expect(words.notes == [Copy.Main.openNote(commits: 0, files: 4, "main"), Copy.Main.behindNote(2, "main")])
        // Without open changes and chosen checks there is less to do.
        #expect(MainWords(Made.work("no_checks")).steps.map(\.step) == [.commit, .compare, .takeIn, .merge, .prove])
        #expect(MainWords(Made.work("not_landed")).steps.map(\.step) == [.compare, .takeIn, .check, .merge, .prove])
    }

    @Test func whyItStoppedStandsOnce() {
        let words = MainWords(Made.work("not_landed"))
        #expect(words.notes == ["Commit router.ts first.", Copy.Main.unchangedNote("main")])
        #expect(MainWords.reason("Git said: no", after: Copy.Main.open("main")) == "Git said: no")
        #expect(MainWords.reason("\(Copy.Main.open("main")): a rule of `main` forbids it…", after: Copy.Main.open("main")) == "A rule of `main` forbids it…")
    }

    @Test func whatHasArrived() {
        let words = MainWords(Made.work("in_main"), isOwnCopy: true)
        #expect(words.title == Copy.Main.isIn(55, "main"))
        #expect(words.facts.map(\.title) == [Copy.Main.merged, Copy.Main.checked, Copy.Main.leftOver])
        #expect(words.facts.last?.value == Copy.Main.copyLeft)
        #expect(MainWords(Made.work("in_main_plain"), isOwnCopy: true).facts.last?.value == Copy.Main.nothingLeft)
        #expect(MainWords(Made.work("in_main_plain")).facts.map(\.title) == [Copy.Main.merged])
    }

    @Test func whatIsMissing() {
        #expect(MainWords(Made.work("lost")).title == Copy.Main.lost(12, "main"))
        // Nothing is announced that does not follow.
        #expect(MainWords(Made.work("lost")).notes == [Copy.Main.lostNote(Made.work("lost").main?.missing ?? 0)])
        #expect(MainWords(Made.work("lost"), piece: WorkPiece(lost: [.init(path: "dates.py", lines: ["a"])])).notes == [Copy.Main.lostNoteWithLines(Made.work("lost").main?.missing ?? 0)])
        #expect(MainWords(Made.work("in_main_unclear")).title == Copy.Main.unclear(4, "main"))
        #expect(MainWords(Made.work("looking")).title == Copy.Main.looking("main"))
    }

    @Test func whatStandsInTheWay() {
        // It says why and offers what helps, also in the moment after a merge has met a clash.
        for (name, action) in [("clash", Work.Action.fixClash), ("checks_failed", .fixChecks)] {
            let words = MainWords(Made.work(name))
            #expect(words.title == Copy.Main.open("main"))
            #expect(words.notes == [MainWords.reason(Made.work(name).line, after: words.title), Copy.Main.unchangedNote("main")], "\(name)")
            #expect(words.steps.isEmpty)
            #expect(Made.work(name).offers(action) != nil)
        }
        #expect(!MainWords(Made.work("not_landed")).steps.isEmpty)
    }

    @Test func laterChangesAreAFact() throws {
        let work = try Made.decode(Work.self, ["state": "done", "why": "in_main", "line": "x", "main": ["state": "in_main", "branch": "main", "lines": 17, "changed": 3]])
        let words = MainWords(work)
        #expect(words.title == Copy.Main.isIn(17, "main"))
        #expect(words.facts == [.init(title: Copy.Main.changedLater, value: CountWords.lines(3))])
    }

    @Test func linesThatCameBack() throws {
        let piece = try Made.decode(WorkPiece.self, ["lost": [["path": "a.py", "lines": ["x"], "more_lines": 12, "is_back": true]]])
        #expect(piece.lost == [.init(path: "a.py", lines: ["x"], more: 12, isBack: true)])
    }

    @Test func aPieceIsReadKindly() throws {
        let piece = try Made.decode(WorkPiece.self, [
            "commits": [["commit": "abc", "title": "Read dates", "added": 12], ["title": "no id"]],
            "lost": [["path": "dates.py", "lines": ["a", "b"], "line": 41, "lost_in": ["commit": "def", "title": "Tidy up", "author": "Sam"]], ["lines": ["x"]]],
        ])
        #expect(piece.commits.map(\.id) == ["abc"])
        #expect(piece.lost.count == 1)
        #expect(piece.lost.first?.by?.title == "Tidy up")
        #expect(piece.landedBy == nil)
    }
}
