import Foundation
import XCTest
@testable import Shared

final class LocalizationTests: XCTestCase {
    func testBothTablesChangeWithoutCachingEnglish() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../../shared/Resources").standardizedFileURL
        var strings: [String: String] = [:]
        for table in ["Localizable", "NotificationStrings"] {
            let data = try Data(contentsOf: root.appendingPathComponent(table + ".xcstrings"))
            let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
            for (key, value) in try XCTUnwrap(json["strings"] as? [String: [String: Any]]) {
                let locales = try XCTUnwrap(value["localizations"] as? [String: [String: [String: String]]])
                let en = try XCTUnwrap(locales["en"]?["stringUnit"]?["value"])
                strings[key] = "[" + en + String(repeating: "~", count: (en.count + 2) / 3) + "]"
            }
        }
        XCTAssertEqual(Copy.Row.allow, "Allow")
        AppLanguage.$override.withValue(("xx", strings)) {
            XCTAssertEqual(Copy.Row.allow, "[Allow~~]")
            XCTAssertEqual(NotificationCopy.allow, "[Allow~~]")
            XCTAssertTrue(GlanceCopy.needsYou(2).hasPrefix("[2 need you"))
            XCTAssertTrue(CountWords.files(2).hasPrefix("[2 files"))
        }
        XCTAssertEqual(Copy.Row.allow, "Allow")
    }

    func testMissingOrDamagedTranslationAndLiteralArguments() {
        for invalid in ["", " ", "Row.ended", "{1}", "{2}{2}", "{1} {2} {3}", "{1}{x}"] {
            AppLanguage.$override.withValue(("de", ["Row.ended": invalid])) {
                XCTAssertEqual(Copy.Row.ended("then", after: "1 s"), "then, took 1 s")
                XCTAssertEqual(Copy.Row.allow, "Allow")
            }
        }
        AppLanguage.$override.withValue(("de", ["Row.ended": "{2} / {1}"])) {
            XCTAssertEqual(Copy.Row.ended("{2}", after: "%@"), "%@ / {2}")
            XCTAssertEqual(MemoryWords.number(1.5), "1,5")
        }
    }

    func testSentencesAndModelPrompts() {
        XCTAssertEqual(Copy.Space.clearAsk("4 GB", 1), "Clear 4 GB from 1 copy?")
        XCTAssertEqual(Copy.Docs.archiveItems(shown: 1, total: 2), "1 of 2 items")
        let prompt = Copy.FirstStart.starterUncommittedPrompt(1234)
        let translations = [
            "Space.clearAsk.few": "{2} copies, {1}?",
            "CountWords.uncommitted_change.many": "test {1}",
            "Main.openNote.both": "{3}: {2}, {1}",
            "CountWords.file.few": "{1} files",
            "CountWords.commit.one": "{1} commit",
        ]
        AppLanguage.$override.withValue(("pl", translations)) {
            XCTAssertEqual(Copy.Space.clearAsk("4 GB", 2), "2 copies, 4 GB?")
            XCTAssertEqual(Copy.Main.openNote(commits: 1, files: 2, "main"), "main: 2 files, 1 commit")
            XCTAssertEqual(Copy.FirstStart.starterUncommittedPrompt(1234), prompt)
        }
    }

    func testSpokenTextAndFailuresFollowTheCurrentReader() {
        let translations = [
            "ReadAloud.oneFileChanged": "[One file]",
            "Bridge.invalidRequest": "[Invalid]",
            "GlanceCopy.invalidResponse": "[Reply]",
            "ReadAloud.minutes.few": "[{1} minutes]",
        ]
        AppLanguage.$override.withValue(("pl", translations)) {
            XCTAssertEqual(SpeechScript.changes([.init(path: "", added: 0, removed: 0)]), "[One file].")
            XCTAssertEqual(SandboxRejection.invalidPayload.message, "[Invalid]")
            XCTAssertEqual(GlanceCopy.invalidResponse, "[Reply]")
            XCTAssertEqual(Copy.ReadAloud.minutes(2), "[2 minutes]")
        }
        XCTAssertEqual(SandboxRejection.invalidPayload.message, "Invalid request.")
        XCTAssertEqual(Copy.DecisionError.questionAnswersMustGoToApi, "Question answers must go to /api/questions/{id}.")
    }

    func testIntegerPlurals() {
        for (tag, forms) in [
            ("pl", ["many", "one", "few", "many", "many", "few"]),
            ("ru", ["many", "one", "few", "many", "one", "few"]),
            ("ja", Array(repeating: "other", count: 6))
        ] {
            XCTAssertEqual([0, 1, 2, 12, 21, 22].map { AppLanguage.form($0, in: tag) }, forms)
        }
    }

    func testOldHelperOnlySeesPingEvenAfterChangingLanguageOrReconnecting() throws {
        var handshake = SessionSocket.LanguageHandshake()
        func oldHelper(_ frame: Data) throws -> ServerEvent {
            let request = try JSONDecoder().decode([String: String].self, from: frame)
            XCTAssertEqual(request["type"], "ping")
            XCTAssertEqual(request["locale"], AppLanguage.current)
            return try JSONDecoder().decode(ServerEvent.self, from: Data(#"{"type":"pong"}"#.utf8))
        }
        let ping = try handshake.openingPing()
        XCTAssertNil(try handshake.update())
        let reply = try oldHelper(ping)
        XCTAssertFalse(handshake.acceptPong(reply))
        try AppLanguage.$override.withValue(("ja", [:])) {
            XCTAssertNil(try handshake.update())
        }
        let capable = try JSONDecoder().decode(ServerEvent.self, from: Data(#"{"type":"pong","supports_set_locale":true}"#.utf8))
        XCTAssertTrue(handshake.acceptPong(capable))
        XCTAssertFalse(handshake.acceptPong(capable))
        try AppLanguage.$override.withValue(("pl", [:])) {
            let data = try XCTUnwrap(handshake.update())
            let update = try JSONDecoder().decode([String: String].self, from: data)
            XCTAssertEqual(update, ["type": "set_locale", "locale": "pl"])
        }
        let next = try oldHelper(handshake.openingPing())
        XCTAssertFalse(handshake.acceptPong(next))
        XCTAssertNil(try handshake.update())
    }

    @MainActor func testLocaleFrame() throws {
        let frame = try AppLanguage.$override.withValue(("pt-BR", [:])) { try SessionSocket.localeFrame() }
        XCTAssertEqual(try JSONDecoder().decode([String: String].self, from: frame),
                       ["type": "set_locale", "locale": "pt-BR"])
    }
}
