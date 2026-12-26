import XCTest

@MainActor
final class RulesMacTests: XCTestCase {
    func testRuleDetailFromDecisionsAndNewRuleMenu() throws {
        let window = WindowModel()
        window.showDecisions()
        window.showRules("daily")
        XCTAssertEqual(window.place, .rules)
        XCTAssertEqual(window.selectedRule, "daily")
        XCTAssertEqual(AppCommand.rules.keys, "⌃⌘R")
        #if HG_TESTING
        let defaults = try TestDefaults.make(in: self)
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let desk = Desk(app: AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper)))
        desk.setCurrentForTesting(window)
        XCTAssertEqual(desk.title(.newSession), Copy.Rules.newRule)
        desk.perform(.newSession)
        XCTAssertEqual(window.newRuleRequest, 1)
        window.showMac()
        XCTAssertEqual(desk.title(.newSession), AppCommand.newSession.title)
        #endif
        let single = WindowModel(session: "session")
        single.showRules("daily")
        XCTAssertEqual(single.place, .session("session"))
    }

    func testOpenRuleFileStaysInItsProject() {
        let path = ".hypergravity/rules/daily.toml"
        let key = FileKey(place: .project("/project"), path: path)
        XCTAssertEqual(RulesView.file(path, project: "/project"), key)
        XCTAssertEqual(RulesView.file("/project/" + path, project: "/project"), key)
        XCTAssertNil(RulesView.file("/project2/" + path, project: "/project"))
        XCTAssertNil(RulesView.file(".hypergravity/rules/../other.toml", project: "/project"))
    }

    func testAcceptingFirstSuggestionDeclaresMissingFile() throws {
        let data = try JSONEncoder().encode(RuleSuggestionAcceptRequest())
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertTrue(body["expected_hash"] is NSNull)
        XCTAssertEqual(body["enable"] as? Bool, false)
    }
}
