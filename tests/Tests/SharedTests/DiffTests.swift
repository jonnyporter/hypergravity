import Foundation
import Testing
@testable import Shared

struct DiffTests {
    @Test func plainFolderOffersSessionAndTurnWithoutBranches() {
        let list = ChangeRanges(ranges: ["session": 2, "turn": 0], commits: [])
        #expect(list.choices.map(\.id) == ["session", "turn"])
        #expect(list.selection("pending") == "session")
        #expect(list.selection("turn") == "turn")
    }

    @Test func comparisonFallsBackWhenTheCommitIsGone() {
        let list = ChangeRanges(ranges: ["pending": 2, "main": 4],
                                commits: [.init(id: "app/abc", title: "A change", count: 1)])
        #expect(list.choices.map(\.count) == [2, 4, 1])
        #expect(list.selection("app/abc") == "app/abc")
        #expect(list.selection("turn") == "pending")
        #expect(list.selection("missing") == "pending")
    }

    @Test func whatIsCommittedOpensInsteadOfAnEmptyPage() {
        let list = ChangeRanges(ranges: ["turn": 0, "pending": 0, "main": 3], commits: [])
        #expect(list.selection(nil) == "main")
        #expect(list.selection("pending") == "pending")
        #expect(ChangeRanges(ranges: ["pending": 0, "main": 0], commits: []).selection(nil) == "pending")
    }

    @Test func aShortPreviewStopsReadingAtItsLastRow() {
        let line = DiffLine(id: 0, kind: .added, text: "hello", number: 1)
        var reads = 0
        let places = (0..<400).lazy.map { id in
            reads += 1
            return DiffPlace(id: id, lines: Array(repeating: line, count: 150))
        }
        #expect(DiffPlace.rows(places, limit: 0).isEmpty)
        #expect(reads == 0)
        #expect(DiffPlace.rows(places, limit: 14).count == 14)
        #expect(reads == 1)
        let preview = DiffPlace.rows(places, limit: 151)
        #expect(preview.count == 151)
        #expect(preview[150] == nil)
        #expect(reads == 3)
        #expect(DiffPlace.rows(places, limit: nil).count == 60_399)
    }

    @Test func historyUsesOnlyLinesStillInTheFile() {
        let rows: [DiffLine?] = [
            DiffLine(id: 1, kind: .removed, text: "old", number: 3),
            nil,
            DiffLine(id: 2, kind: .context, text: "same", number: 4),
            DiffLine(id: 3, kind: .added, text: "new", number: 5),
        ]
        let lines = [0, 21, 42, 63, 84].map {
            DiffBlock.tappedLine(y: CGFloat($0), pitch: 21, in: rows)?.currentLine
        }
        #expect(lines == [nil, nil, 4, 5, nil])
    }

    @Test func aGitDiffShowsNoHeaderLines() {
        let raw = """
        diff --git a/src/App.swift b/src/App.swift
        old mode 100644
        new mode 100755
        similarity index 90%
        rename from src/Old.swift
        rename to src/App.swift
        index 1234567..89abcdef 100755
        --- a/src/App.swift
        +++ b/src/App.swift
        @@ -1,3 +1,3 @@
         let a = 1
        -let b = 2
        +let b = 3
         let c = 4
        """

        let diff = FileDiff(raw)
        let lines = diff.places.flatMap(\.lines)

        #expect(diff.places.count == 1)
        #expect(diff.added == 1)
        #expect(diff.removed == 1)
        #expect(!diff.isNewFile)
        #expect(lines.map(\.kind) == [.context, .removed, .added, .context])
        #expect(lines.map(\.text) == ["let a = 1", "let b = 2", "let b = 3", "let c = 4"])
        #expect(lines.map(\.number) == [1, 2, 2, 3])
    }

    @Test func lineNumbersFollowAddedRemovedAndContextAcrossTwoPlaces() {
        let raw = """
        diff --git a/src/File.swift b/src/File.swift
        --- a/src/File.swift
        +++ b/src/File.swift
        @@ -10,3 +10,4 @@ func first() {
         keep1
        -old1
        +new1
        +new2
         keep2
        @@ -30,3 +40,2 @@ func second() {
         keep3
        -old2
         keep4
        """

        let diff = FileDiff(raw)

        #expect(diff.places.count == 2)
        #expect(diff.added == 2)
        #expect(diff.removed == 2)
        #expect(diff.lineCount == 8)

        let first = diff.places[0].lines
        #expect(first.map(\.kind) == [.context, .removed, .added, .added, .context])
        #expect(first.map(\.text) == ["keep1", "old1", "new1", "new2", "keep2"])
        #expect(first.map(\.number) == [10, 11, 11, 12, 13])

        let second = diff.places[1].lines
        #expect(second.map(\.kind) == [.context, .removed, .context])
        #expect(second.map(\.text) == ["keep3", "old2", "keep4"])
        #expect(second.map(\.number) == [40, 31, 41])
    }

    @Test func changesThatLieApartAreCutInTheMiddle() {
        let close = FileDiff("@@ -1,5 +1,5 @@\n-a\n+b\n one\n two\n three\n-c\n+d")
        #expect(close.places.count == 1)
        #expect(close.stops.count == 1)

        let apart = FileDiff("@@ -1,7 +1,7 @@\n zero\n-a\n+b\n one\n two\n three\n four\n five\n-c\n+d\n end")
        #expect(apart.places.count == 1)
        #expect(apart.stops.map { $0.lines.map(\.text) } == [
            ["zero", "a", "b", "one", "two"], ["three", "four", "five", "c", "d", "end"],
        ])
        #expect(apart.stops.map(\.id) == [0, 1])
        #expect(apart.stops.flatMap(\.lines) == apart.places.flatMap(\.lines))
    }

    @Test func removedDoubleDashAndAddedDoublePlusInsideAPlaceCountAsChanges() {
        let raw = """
        diff --git a/query.sql b/query.sql
        --- a/query.sql
        +++ b/query.sql
        @@ -4,2 +4,2 @@
        --- old comment
        +++ new marker
         select 1
        """

        let diff = FileDiff(raw)
        let lines = diff.places.flatMap(\.lines)

        #expect(diff.added == 1)
        #expect(diff.removed == 1)
        #expect(lines.map(\.kind) == [.removed, .added, .context])
        #expect(lines.map(\.text) == ["-- old comment", "++ new marker", "select 1"])
        #expect(lines.map(\.number) == [4, 4, 5])
    }

    @Test func aNewFileFromDevNullMarksIsNewFile() {
        let raw = """
        diff --git a/src/New.swift b/src/New.swift
        new file mode 100644
        index 0000000..1111111
        --- /dev/null
        +++ b/src/New.swift
        @@ -0,0 +1,2 @@
        +let first = 1
        +let second = 2
        """

        let diff = FileDiff(raw)
        let lines = diff.places.flatMap(\.lines)

        #expect(diff.isNewFile)
        #expect(diff.added == 2)
        #expect(diff.removed == 0)
        #expect(lines.map(\.kind) == [.added, .added])
        #expect(lines.map(\.text) == ["let first = 1", "let second = 2"])
        #expect(lines.map(\.number) == [1, 2])
    }

    @Test func aNewFileWithoutModeHeaderStillMarksIsNewFile() {
        let raw = """
        --- /dev/null
        +++ b/notes.txt
        @@ -0,0 +1,1 @@
        +hello
        """

        let diff = FileDiff(raw)

        #expect(diff.isNewFile)
        #expect(diff.added == 1)
        #expect(diff.removed == 0)
        #expect(diff.places.flatMap(\.lines).map(\.number) == [1])
    }

    @Test func aDiffWithoutHunkMarksKeepsLinesWithoutNumbers() {
        let raw = " keep\n-old\n+new\n"

        let diff = FileDiff(raw)
        let lines = diff.places.flatMap(\.lines)

        #expect(diff.places.count == 1)
        #expect(diff.added == 1)
        #expect(diff.removed == 1)
        #expect(lines.map(\.kind) == [.context, .removed, .added])
        #expect(lines.map(\.text) == ["keep", "old", "new"])
        #expect(lines.allSatisfy { $0.number == nil })
    }

    @Test func windowsLineEndsLeaveNoCarriageReturns() {
        let raw = [
            "diff --git a/a.txt b/a.txt",
            "--- a/a.txt",
            "+++ b/a.txt",
            "@@ -1,2 +1,2 @@",
            " keep",
            "-old",
            "+new",
            "",
        ].joined(separator: "\r\n")

        let diff = FileDiff(raw)
        let lines = diff.places.flatMap(\.lines)

        #expect(diff.places.count == 1)
        #expect(diff.added == 1)
        #expect(diff.removed == 1)
        #expect(lines.map(\.text) == ["keep", "old", "new"])
        #expect(lines.allSatisfy { !$0.text.contains("\r") })
    }

    @Test func noNewlineAtEndOfFileBecomesANoteWithoutChangingCounts() {
        let raw = """
        --- a/a.txt
        +++ b/a.txt
        @@ -1,1 +1,1 @@
        -old
        \\ No newline at end of file
        +new
        \\ No newline at end of file
        """

        let diff = FileDiff(raw)
        let lines = diff.places.flatMap(\.lines)

        #expect(diff.added == 1)
        #expect(diff.removed == 1)
        #expect(lines.map(\.kind) == [.removed, .note, .added, .note])
        #expect(lines.map(\.text) == [
            "old",
            "No line break at end of file",
            "new",
            "No line break at end of file",
        ])
        #expect(lines.map(\.number) == [1, nil, 1, nil])
    }

    @Test func emptyTextProducesAnEmptyDiff() {
        let diff = FileDiff("")

        #expect(diff.isEmpty)
        #expect(diff.places.isEmpty)
        #expect(diff.lineCount == 0)
        #expect(diff.added == 0)
        #expect(diff.removed == 0)
        #expect(!diff.isNewFile)
    }
}
