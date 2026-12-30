import XCTest
@testable import Shared

final class MacCheckTests: XCTestCase {
    func testPhoneSetupCannotSkipApprovalOrTreatUnknownAsReady() throws {
        let prepared = try JSONDecoder().decode(MacFacts.self, from: Data(#"{"prepared":false,"mode":"control","locked":false,"recording":true,"accessibility":true}"#.utf8))
        XCTAssertFalse(prepared.canSee || prepared.canControl)
        for mode in ["off", "see", "control", "unknown"] {
            let stale = ScreenAccess(decision: nil, prepared: false, mode: mode)
            XCTAssertEqual(stale.setup(granted: ["screen", "accessibility"]), .phone)
        }
        let off = ScreenAccess(decision: nil, prepared: true, mode: "off")
        XCTAssertEqual(off.setup(granted: ["screen", "accessibility"]), .choose)
        let view = ScreenAccess(decision: nil, prepared: true, mode: "see")
        XCTAssertEqual(view.setup(granted: ["screen"]), .viewOnly)
        let control = ScreenAccess(decision: nil, prepared: true, mode: "control")
        XCTAssertEqual(control.setup(granted: nil), .checking)
        XCTAssertEqual(control.setup(granted: []), .recording)
        XCTAssertEqual(control.setup(granted: ["accessibility"]), .recording)
        XCTAssertEqual(control.setup(granted: ["screen"]), .input)
        XCTAssertEqual(control.setup(granted: ["screen","accessibility"]), .control)
        XCTAssertEqual(ScreenAccess(decision: nil, prepared: true, mode: "invalid").setup(granted: []), .unavailable)
    }

    func testOnlyAVerifiedFullPhoneCanRegisterForRemoteSetup() {
        XCTAssertFalse(DeviceIdentity.legacyDefault().canPrepareScreen)
        XCTAssertFalse(DeviceIdentity(id: "", rights: .all).canPrepareScreen)
        XCTAssertFalse(DeviceIdentity(id: "other", kind: .mac, rights: .all).canPrepareScreen)
        for rights in DeviceRights.assignable {
            XCTAssertEqual(DeviceIdentity(id: "phone", rights: rights).canPrepareScreen, rights == .all)
        }
    }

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
