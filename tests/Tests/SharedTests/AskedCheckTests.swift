import XCTest
@testable import Shared

final class AskedCheckTests: XCTestCase {
    private func check(_ kind: String, open: [String] = [], stale: Bool = false) -> AskedCheck {
        AskedCheck(
            isStale: stale,
            points: [
                AskedPoint(id: "1", quote: "Add a test", answer: "missing", note: "No test was added."),
                AskedPoint(id: "2", quote: "Add sign out", answer: "done", path: "app.py", line: 3),
            ],
            verdict: AskedVerdict(kind: kind, total: 2, missing: open.count, unsure: 0), open: open
        )
    }

    func testTheOneLineSaysWhatIsOpen() throws {
        let shown = try XCTUnwrap(AskedShown(AskedAnswer(asked: check("missing", open: ["1"]))))
        XCTAssertEqual(shown.line, "1 of 2 points are missing")
        XCTAssertTrue(shown.needsALook)
        XCTAssertTrue(shown.canFinish)
        XCTAssertFalse(shown.canCheck)
    }

    func testAllThereHasNothingToFinish() throws {
        let shown = try XCTUnwrap(AskedShown(AskedAnswer(asked: check("all_there"))))
        XCTAssertEqual(shown.line, "Everything you asked for is there")
        XCTAssertFalse(shown.canFinish)
    }

    func testAnAnswerFromBeforeOffersToLookAgainAndFinishesNothing() throws {
        let answer = AskedAnswer(asked: check("missing", open: ["1"], stale: true), with: AskedReader(name: "Claude Code, Haiku", free: false))
        let shown = try XCTUnwrap(AskedShown(answer))
        XCTAssertTrue(shown.isStale)
        XCTAssertTrue(shown.canCheck)
        XCTAssertFalse(shown.canFinish)
        XCTAssertEqual(shown.reader, "Reads with Claude Code, Haiku")
    }

    func testBeforeTheFirstCheckItSaysWhoWouldRead() throws {
        XCTAssertNil(AskedShown(nil))
        XCTAssertNil(AskedShown(AskedAnswer()))
        let shown = try XCTUnwrap(AskedShown(AskedAnswer(with: AskedReader(name: "Codex, Mini", free: false))))
        XCTAssertEqual(shown.checkTitle, "Check it")
        XCTAssertEqual(shown.reader, "Reads with Codex, Mini")
    }

    func testTheMessageHasExactlyTheOpenPoints() {
        let message = AskedShown.finishMessage(check("missing", open: ["1"]))
        XCTAssertTrue(message.contains("“Add a test” (No test was added.)"))
        XCTAssertFalse(message.contains("Add sign out"))
    }

    func testAPlaceReadsAsFileAndLine() {
        XCTAssertEqual(check("missing").points[1].placeLabel, "app.py:3")
        XCTAssertEqual(AskedPoint(id: "x", quote: "q", place: "reply").placeLabel, "In the answer")
    }

    func testWhatAnOlderHelperLeavesOutIsNoError() throws {
        let data = Data(#"{"asked": {"points": [{"id": "1", "quote": "q"}]}}"#.utf8)
        let answer = try JSONDecoder().decode(AskedAnswer.self, from: data)
        XCTAssertEqual(answer.asked?.points.first?.mark, .unsure)
        XCTAssertNil(answer.with)
    }

    func testTheEventIsRead() throws {
        let data = Data(#"{"type": "asked_updated", "asked": null}"#.utf8)
        guard case .askedUpdated(nil) = try JSONDecoder().decode(ServerEvent.self, from: data) else {
            return XCTFail("not read")
        }
    }
}
