import XCTest
@testable import Shared

final class MacCheckTests: XCTestCase {
    func testViewOnlyAndStaleControlActionsFailClosed() throws {
        for lock in [true, false] {
            for recording in [true, false] {
                for accessibility in [true, false] {
                    for mode in ["off", "see", "control", "other"] {
                        let data = try JSONSerialization.data(withJSONObject: [
                            "locked": lock, "recording": recording, "accessibility": accessibility, "mode": mode,
                        ] as [String: Any])
                        let facts = try JSONDecoder().decode(MacFacts.self, from: data)
                        XCTAssertEqual(facts.allows("see"), !lock && recording && ["see", "control"].contains(mode))
                        XCTAssertEqual(facts.allows("control"), !lock && recording && accessibility && mode == "control")
                        XCTAssertFalse(facts.allows("other"))
                    }
                }
            }
        }
    }

    func testQuietMacAndProblemsInReadingOrder() throws {
        let quiet = #"{"locked":false,"question":false,"battery":false,"lid_closed":false,"low_disk":false,"busy":true}"#
        let alert = #"{"locked":true,"question":true,"battery":true,"lid_closed":true,"low_disk":true}"#
        let decoder = JSONDecoder()
        XCTAssertEqual(try decoder.decode(MacFacts.self, from: Data(quiet.utf8)).lines, [ScreenWords.unlocked])
        XCTAssertEqual(try decoder.decode(MacFacts.self, from: Data(alert.utf8)).lines,
                       [ScreenWords.locked, ScreenWords.question, ScreenWords.battery, ScreenWords.shut, ScreenWords.low])
    }

    func testLockExplainsWhatStillWorksAndHidesSetup() throws {
        let sample = #"{"locked":true,"mode":"off","prepared":false,"waiting":[{"session":"s","agent":"A","why":"Proceed?"}]}"#
        let facts = try JSONDecoder().decode(MacFacts.self, from: Data(sample.utf8))
        XCTAssertEqual(facts.lines.first, ScreenWords.locked)
        XCTAssertEqual(facts.waiting?.first?.session, "s")
        XCTAssertFalse(facts.canPrepare)
        XCTAssertNil(facts.hint)
        XCTAssertFalse(facts.canSee)
        let unlocked = try JSONDecoder().decode(MacFacts.self, from: Data(#"{"locked":false,"mode":"off"}"#.utf8))
        XCTAssertTrue(unlocked.canPrepare)
        XCTAssertEqual(unlocked.hint, ScreenWords.setup)
    }

    func testFirstVisitFollowsTheDecisionAndMissingPermissions() throws {
        func read(_ fields: String) throws -> MacFacts {
            try JSONDecoder().decode(MacFacts.self, from: Data(#"{"locked":false,"prepared":true,\#(fields)}"#.utf8))
        }
        let pending = try read(#""mode":"off""#)
        XCTAssertFalse(pending.canPrepare)
        XCTAssertEqual(pending.hint, ScreenWords.setupMac)
        XCTAssertEqual(try read(#""mode":"see""#).hint, ScreenWords.record)
        let see = try read(#""mode":"control","recording":true"#)
        XCTAssertTrue(see.canSee)
        XCTAssertFalse(see.canControl)
        XCTAssertEqual(see.hint, ScreenWords.access)
        let control = try read(#""mode":"control","recording":true,"accessibility":true"#)
        XCTAssertTrue(control.canControl)
        XCTAssertNil(control.hint)
    }

    func testOnlyExplicitPermissionAndAnOpenMacOfferTheScreen() throws {
        func facts(_ json: String) throws -> MacFacts {
            try JSONDecoder().decode(MacFacts.self, from: Data(json.utf8))
        }
        XCTAssertFalse(try facts("{}").canSee)
        XCTAssertFalse(try facts(#"{"mode":"control","recording":true}"#).canSee)
        XCTAssertFalse(try facts(#"{"mode":"control","recording":true,"locked":true}"#).canSee)
        XCTAssertFalse(try facts(#"{"mode":"future","recording":true,"locked":false}"#).canSee)
        let open = try facts(#"{"mode":"see","recording":true,"locked":false,"low_disk":true,"lid_closed":true}"#)
        XCTAssertTrue(open.canSee)
        XCTAssertFalse(open.canControl)
        XCTAssertTrue(open.lines.contains(ScreenWords.shut))
        XCTAssertTrue(open.lines.contains(ScreenWords.low))
        XCTAssertTrue(try facts(#"{"mode":"control","recording":true,"locked":false,"accessibility":true}"#).canControl)
    }
}
