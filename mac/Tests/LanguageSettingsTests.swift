import AppKit
import Foundation
import Observation
import XCTest

final class LanguageSettingsTests: XCTestCase {
    @MainActor func testChoicePersistsAndUpdatesObservers() throws {
        let suite = "LanguageSettingsTests." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let language = AppLanguage(defaults: defaults, available: AppLanguage.tags, preferred: ["nl", "pt-PT"])
        XCTAssertEqual(language.available.count, 11)
        XCTAssertEqual(Set(language.available.map(AppLanguage.name)).count, 11)
        XCTAssertEqual(language.system, "pt-BR")
        XCTAssertTrue(language.selectionName.contains("Português (Brasil)"))
        XCTAssertTrue(SettingsPage.pages(for: language).contains(.language))
        let change = expectation(description: "Open screen observed a change")
        withObservationTracking {
            XCTAssertEqual(language.tag, "pt-BR")
        } onChange: {
            change.fulfill()
        }
        language.select("ja")
        wait(for: [change], timeout: 1)
        XCTAssertEqual(language.selectionName, "日本語")
        let extensionReader = AppLanguage(defaults: defaults, available: AppLanguage.tags, preferred: ["de-CH"])
        XCTAssertEqual(extensionReader.tag, "ja")
        language.select(nil)
        XCTAssertEqual(extensionReader.tag, "de")
        XCTAssertEqual(language.tag, "pt-BR")
    }

    @MainActor func testEnglishOnlyBuildHidesLanguageAndIgnoresUnsupportedPreference() throws {
        let suite = "LanguageSettingsTests." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set("ja", forKey: "AppLanguage")
        let language = AppLanguage(defaults: defaults, available: ["Base", "en"], preferred: ["ja"])
        language.select("ru")
        XCTAssertFalse(SettingsPage.pages(for: language).contains(.language))
        XCTAssertNil(language.choice)
        XCTAssertEqual(language.tag, "en")
    }

    @MainActor func testMenuAndPushReadCurrentLanguage() throws {
        let menu = MainMenu(desk: Desk(app: AppModel()))
        let translations = ["Screen.labelFile": "[File]", "Screen.labelNewSession": "[New session]"]
        try AppLanguage.$override.withValue(("de", translations)) {
            let bar = menu.buildMenu().bar
            let file = try XCTUnwrap(bar.item(withTitle: "[File]")?.submenu)
            XCTAssertEqual(file.items.first?.title, "[New session]")
            let encoded = try JSONEncoder().encode(PushRegistrationRequest(level: .needsYou))
            let fields = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
            XCTAssertEqual(fields["locale"] as? String, "de")
        }
        XCTAssertNotNil(menu.buildMenu().bar.item(withTitle: "File"))
    }
}
