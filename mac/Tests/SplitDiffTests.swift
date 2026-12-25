import XCTest

final class SplitDiffTests: XCTestCase {
    private struct ExpectedSide: Equatable {
        let kind: DiffLine.Kind
        let text: String
        let number: Int?

        init(_ kind: DiffLine.Kind, _ text: String, _ number: Int?) {
            self.kind = kind
            self.text = text
            self.number = number
        }

        init(_ line: DiffLine) {
            self.kind = line.kind
            self.text = line.text
            self.number = line.number
        }
    }

    private struct ExpectedRow: Equatable {
        let old: ExpectedSide?
        let new: ExpectedSide?
        let isGap: Bool

        init(old: ExpectedSide?, new: ExpectedSide?, isGap: Bool = false) {
            self.old = old
            self.new = new
            self.isGap = isGap
        }

        init(_ row: SplitRow) {
            self.old = row.old.map(ExpectedSide.init)
            self.new = row.new.map(ExpectedSide.init)
            self.isGap = row.isGap
        }

        static let gap = ExpectedRow(old: nil, new: nil, isGap: true)
    }

    func testChangedLine() {
        let diff = """
        @@ -1,3 +1,3 @@
         alpha
        -beta
        +BETA
         gamma
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "alpha", 1), new: .init(.context, "alpha", 1)),
            ExpectedRow(old: .init(.removed, "beta", 2), new: .init(.added, "BETA", 2)),
            ExpectedRow(old: .init(.context, "gamma", 3), new: .init(.context, "gamma", 3)),
        ])
    }

    func testMoreRemovedThanAdded() {
        let diff = """
        @@ -10,5 +10,3 @@
         keep1
        -del1
        -del2
        -del3
        +add1
         keep2
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "keep1", 10), new: .init(.context, "keep1", 10)),
            ExpectedRow(old: .init(.removed, "del1", 11), new: .init(.added, "add1", 11)),
            ExpectedRow(old: .init(.removed, "del2", 12), new: nil),
            ExpectedRow(old: .init(.removed, "del3", 13), new: nil),
            ExpectedRow(old: .init(.context, "keep2", 14), new: .init(.context, "keep2", 12)),
        ])
    }

    func testMoreAddedThanRemoved() {
        let diff = """
        @@ -4,3 +4,5 @@
         before
        -old
        +new1
        +new2
        +new3
         after
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "before", 4), new: .init(.context, "before", 4)),
            ExpectedRow(old: .init(.removed, "old", 5), new: .init(.added, "new1", 5)),
            ExpectedRow(old: nil, new: .init(.added, "new2", 6)),
            ExpectedRow(old: nil, new: .init(.added, "new3", 7)),
            ExpectedRow(old: .init(.context, "after", 6), new: .init(.context, "after", 8)),
        ])
    }

    func testOnlyAdded() {
        let diff = """
        @@ -1,2 +1,4 @@
         top
        +mid1
        +mid2
         bottom
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "top", 1), new: .init(.context, "top", 1)),
            ExpectedRow(old: nil, new: .init(.added, "mid1", 2)),
            ExpectedRow(old: nil, new: .init(.added, "mid2", 3)),
            ExpectedRow(old: .init(.context, "bottom", 2), new: .init(.context, "bottom", 4)),
        ])
    }

    func testOnlyRemoved() {
        let diff = """
        @@ -1,4 +1,2 @@
         top
        -gone1
        -gone2
         bottom
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "top", 1), new: .init(.context, "top", 1)),
            ExpectedRow(old: .init(.removed, "gone1", 2), new: nil),
            ExpectedRow(old: .init(.removed, "gone2", 3), new: nil),
            ExpectedRow(old: .init(.context, "bottom", 4), new: .init(.context, "bottom", 2)),
        ])
    }

    func testContextNumbersAfterEarlierPlaceThatAddedLines() {
        let diff = """
        @@ -1,2 +1,4 @@
         a
        +b
        +c
         d
        @@ -20,2 +22,3 @@
         x
        +y
         z
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "a", 1), new: .init(.context, "a", 1)),
            ExpectedRow(old: nil, new: .init(.added, "b", 2)),
            ExpectedRow(old: nil, new: .init(.added, "c", 3)),
            ExpectedRow(old: .init(.context, "d", 2), new: .init(.context, "d", 4)),
            .gap,
            ExpectedRow(old: .init(.context, "x", 20), new: .init(.context, "x", 22)),
            ExpectedRow(old: nil, new: .init(.added, "y", 23)),
            ExpectedRow(old: .init(.context, "z", 21), new: .init(.context, "z", 24)),
        ])
    }

    func testGapRowBetweenTwoPlaces() {
        let diff = """
        @@ -1,2 +1,2 @@
        -one
        +ONE
         two
        @@ -10,2 +10,2 @@
         ten
        -eleven
        +ELEVEN
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: .init(.removed, "one", 1), new: .init(.added, "ONE", 1)),
            ExpectedRow(old: .init(.context, "two", 2), new: .init(.context, "two", 2)),
            .gap,
            ExpectedRow(old: .init(.context, "ten", 10), new: .init(.context, "ten", 10)),
            ExpectedRow(old: .init(.removed, "eleven", 11), new: .init(.added, "ELEVEN", 11)),
        ])
    }

    func testNewFile() {
        let diff = """
        diff --git a/fresh.swift b/fresh.swift
        new file mode 100644
        --- /dev/null
        +++ b/fresh.swift
        @@ -0,0 +1,3 @@
        +let a = 1
        +let b = 2
        +let c = 3
        """
        let fileDiff = FileDiff(diff)
        XCTAssertTrue(fileDiff.isNewFile)
        let rows = SplitRows.make(fileDiff.places)
        XCTAssertEqual(rows.map(ExpectedRow.init), [
            ExpectedRow(old: nil, new: .init(.added, "let a = 1", 1)),
            ExpectedRow(old: nil, new: .init(.added, "let b = 2", 2)),
            ExpectedRow(old: nil, new: .init(.added, "let c = 3", 3)),
        ])
    }

    func testEmptyDiff() {
        let rows = SplitRows.make(FileDiff("").places)
        XCTAssertTrue(rows.isEmpty)
    }

    func testNoteLines() {
        let noteText = "No line break at the end of the file"

        let afterRemoved = """
        @@ -1,2 +1,1 @@
         first
        -second
        \\ No newline at end of file
        """
        XCTAssertEqual(SplitRows.make(FileDiff(afterRemoved).places).map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "first", 1), new: .init(.context, "first", 1)),
            ExpectedRow(old: .init(.removed, "second", 2), new: nil),
            ExpectedRow(old: .init(.note, noteText, nil), new: nil),
        ])

        let afterAdded = """
        @@ -1,2 +1,2 @@
         first
        -second
        +SECOND
        \\ No newline at end of file
        """
        XCTAssertEqual(SplitRows.make(FileDiff(afterAdded).places).map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "first", 1), new: .init(.context, "first", 1)),
            ExpectedRow(old: .init(.removed, "second", 2), new: .init(.added, "SECOND", 2)),
            ExpectedRow(old: nil, new: .init(.note, noteText, nil)),
        ])

        let afterContext = """
        @@ -1,2 +1,2 @@
        -first
        +FIRST
         second
        \\ No newline at end of file
        """
        XCTAssertEqual(SplitRows.make(FileDiff(afterContext).places).map(ExpectedRow.init), [
            ExpectedRow(old: .init(.removed, "first", 1), new: .init(.added, "FIRST", 1)),
            ExpectedRow(old: .init(.context, "second", 2), new: .init(.context, "second", 2)),
            ExpectedRow(old: .init(.note, noteText, nil), new: .init(.note, noteText, nil)),
        ])

        let betweenRemovedAndAdded = """
        @@ -1,2 +1,2 @@
         first
        -second
        \\ No newline at end of file
        +SECOND
        """
        XCTAssertEqual(SplitRows.make(FileDiff(betweenRemovedAndAdded).places).map(ExpectedRow.init), [
            ExpectedRow(old: .init(.context, "first", 1), new: .init(.context, "first", 1)),
            ExpectedRow(old: .init(.removed, "second", 2), new: .init(.added, "SECOND", 2)),
            ExpectedRow(old: .init(.note, noteText, nil), new: nil),
        ])
    }

    func testUniqueIDs() {
        let diff = """
        @@ -1,3 +1,4 @@
         one
        -two
        +TWO
        +extra
         three
        @@ -10,2 +11,2 @@
         ten
        -eleven
        +ELEVEN
        \\ No newline at end of file
        """
        let rows = SplitRows.make(FileDiff(diff).places)
        XCTAssertEqual(rows.count, 8)
        XCTAssertEqual(Set(rows.map(\.id)).count, rows.count)
    }
}
