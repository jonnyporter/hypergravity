import XCTest

final class ContextCommentTests: XCTestCase {
    func testUnchangedLineIsFoundInBothLayouts() {
        let diff = FileDiff.cached("@@ -1,2 +1,2 @@\n-old\n+new\n fruit\n")
        let rows = SplitRows.make(diff.places)
        let lines: [DiffLine?] = diff.places.flatMap { $0.lines.map(Optional.some) }
        for line in [1, 2] {
            let target = ChangesTarget(path: "notes", line: line, side: .context)
            let split = ChangesScrollAnchor.matchingSplitRowOffset(in: rows, path: "notes", target: target)
            let unified = ChangesScrollAnchor.matchingUnifiedLineOffset(in: lines, path: "notes", target: target)
            XCTAssertEqual(split, line == 2 ? 1 : nil)
            XCTAssertEqual(unified, line == 2 ? 2 : nil)
        }
    }
}
