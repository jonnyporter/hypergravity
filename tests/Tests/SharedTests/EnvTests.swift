#if os(macOS)
import AppKit
#endif
import Foundation
import Testing
@testable import Shared

@MainActor @Suite struct EnvTests {
    private let place = FilePlace.session("s1")

    private func open(_ helper: MadeUpEnv) async -> EnvWork {
        let env = EnvWork(place, helper)
        env.load()
        await env.settled()
        return env
    }

    private func row(_ env: EnvWork, _ name: String) throws -> EnvFile.Row {
        try #require(env.env?.files.flatMap(\.rows).first { $0.name.name == name })
    }

    @Test func onlyWhatIsHarmlessIsThere() async throws {
        let helper = MadeUpEnv([".env": "KEY=made-up\nPORT=3000\nDEBUG=true\nEMPTY=\n"])
        let env = await open(helper)
        #expect(try env.visible(row(env, "KEY")) == nil)
        #expect(try env.visible(row(env, "PORT")) == "3000")
        #expect(try env.visible(row(env, "EMPTY")) == "")
        #expect(await helper.asked.isEmpty)
        try env.look(row(env, "KEY"))
        await env.settled()
        #expect(try env.visible(row(env, "KEY")) == "made-up")
        #expect(await helper.asked == ["KEY"])
        env.hide()
        #expect(try env.visible(row(env, "KEY")) == nil)
        // Without a face there is no value, and no word about it.
        env.mayShow = { false }
        try env.look(row(env, "KEY"))
        await env.settled()
        #expect(try env.visible(row(env, "KEY")) == nil)
        #expect(env.note == nil)
    }

    @Test func theLastValueTypedIsTheOneInTheFile() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\n"])
        let env = await open(helper)
        await helper.set(delay: .milliseconds(20))
        for value in ["a", "ab", "abc"] { try env.save(row(env, "KEY"), value) }
        #expect(try env.visible(row(env, "KEY")) == "abc")
        #expect(env.saving == .underWay)
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=abc\n")
        #expect(env.saving == .saved)
        #expect(try env.visible(row(env, "KEY")) == nil)
    }

    @Test func whatCouldNotBeSavedStays() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\n"])
        let env = await open(helper)
        env.keepsOld = false
        await helper.set(failures: [.serverError(statusCode: 507, message: "The disk is full.")])
        try env.save(row(env, "KEY"), "new")
        await env.settled()
        guard case .stopped = env.saving else { Issue.record("It says that it is saved."); return }
        #expect(try env.visible(row(env, "KEY")) == "new")
        #expect(await helper.texts[".env"] == "KEY=old\n")
        env.retry()
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=new\n")
        #expect(env.saving == .saved)
    }

    @Test func aValueTypedOverComesBack() async throws {
        let helper = MadeUpEnv([".env": "# mine\nKEY=\"old key\"\nPORT=1\n"])
        let env = await open(helper)
        try env.save(row(env, "KEY"), "x")
        await env.settled()
        #expect(env.before?.name == "KEY")
        env.undo()
        await env.settled()
        #expect(await helper.texts[".env"] == "# mine\nKEY=\"old key\"\nPORT=1\n")
        #expect(env.before == nil)
        try env.remove(row(env, "PORT"))
        await env.settled()
        #expect(await helper.texts[".env"] == "# mine\nKEY=\"old key\"\n")
        env.undo()
        await env.settled()
        #expect(await helper.texts[".env"] == "# mine\nKEY=\"old key\"\nPORT=1\n")
        // Where a face would be needed, nothing is read in secret.
        env.keepsOld = false
        let asked = await helper.asked.count
        try env.save(row(env, "KEY"), "y")
        await env.settled()
        #expect(env.before == nil)
        #expect(await helper.asked.count == asked)
    }

    @Test func pastedLinesNeverChangeAValueUnasked() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\nSAME=1\nEMPTY=\n"])
        let env = await open(helper)
        env.paste("KEY=new\nSAME=1\nEMPTY=filled\nexport MORE='two words'\n", into: ".env")
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=old\nSAME=1\nEMPTY=filled\nMORE=\"two words\"\n")
        #expect(env.replacement?.names == ["KEY"])
        #expect(env.replacement?.risky == [])
        env.replace(false)
        await env.settled()
        #expect(await helper.texts[".env"]?.hasPrefix("KEY=old\n") == true)
        env.paste("KEY=new", into: ".env")
        await env.settled()
        env.replace(true)
        await env.settled()
        #expect(await helper.texts[".env"]?.hasPrefix("KEY=new\n") == true)
        #expect(env.replacement == nil)
        // A name typed by hand that is there already is asked about too.
        env.add("KEY", "typed", to: ".env")
        await env.settled()
        #expect(env.replacement?.names == ["KEY"])
        env.replace(true)
        await env.settled()
        #expect(await helper.texts[".env"]?.hasPrefix("KEY=typed\n") == true)
        env.paste("nothing in here", into: ".env")
        await env.settled()
        #expect(env.note == Copy.Env.nothingToPaste)
    }

    @Test func whatIsMissingGoesWhereItBelongs() async throws {
        let helper = MadeUpEnv([:], example: "KEY=\nPORT=3000\n")
        let env = await open(helper)
        #expect(env.env?.canMake == true)
        #expect(env.env?.missing.isEmpty == true)
        env.make()
        await env.settled()
        #expect(env.env?.canMake == false)
        #expect(env.env?.missing.map(\.name) == ["KEY"])
        env.fill(try #require(env.env?.missing.first), "made-up")
        await env.settled()
        #expect(env.env?.missing.isEmpty == true)
        #expect(await helper.texts[".env"] == "KEY=made-up\nPORT=3000\n")
    }

    @Test func whatAnAgentChangedComesBack() async throws {
        let env = await open(.example)
        #expect(env.kept.map(\.names) == [["PORT", "REDIS_URL"]])
        env.putBack(try #require(env.kept.first))
        await env.settled()
        #expect(try env.visible(row(env, "PORT")) == "8080")
        #expect(env.kept.isEmpty)
    }

    /// Somebody else wrote into the file while a value was in sight.
    @Test func aValueInSightIsTheOneThatIsThereNow() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\nOTHER=x1\n"])
        let env = await open(helper)
        try env.look(row(env, "KEY"))
        await env.settled()
        await helper.write(".env", "FIRST=new line\nKEY=changed\n")
        env.load()
        await env.settled()
        #expect(try env.visible(row(env, "KEY")) == "changed")
        #expect(env.seen.count == 1)
    }

    @Test func readsWhatTheHelperSays() throws {
        let json = """
        {"files": [{"path": ".env", "version": "v1", "is_ignored": true, "is_in_git": false, "can_write": false, "problem": "No.", "odd_lines": [7], "names": [
          {"name": "KEY", "value": null, "is_empty": false, "line": 1, "note": "Payments", "is_risky": false, "is_public": true, "has_unseen": true, "is_twice": true, "differs_in": ["s2"]},
          {"name": "KEY", "value": "3000", "is_empty": false, "line": 2, "note": null, "is_risky": true, "is_twice": true, "differs_in": []}]}],
         "missing": [{"name": "MAIL", "into": ".env", "why": "code", "path": "a.ts", "line": 4, "note": null, "from": null},
                     {"name": "B", "into": ".env", "why": "copy", "from": "project"}, {"name": "C", "into": ".env", "why": "something new"}],
         "example": null, "can_make": false, "is_searching": true, "is_in_copy": true}
        """
        let place = try JSONDecoder().decode(EnvPlace.self, from: Data(json.utf8))
        let file = place.files[0]
        #expect(file.names[0].value == nil && file.names[0].isTwice && file.names[0].isPublic && file.names[0].hasUnseen && file.names[1].isRisky)
        #expect(file.oddLines == [7] && !file.canWrite && file.problem == "No.")
        #expect(Set(file.rows.map(\.id)).count == 2)
        #expect(place.missing.map(\.why) == [.code, .copy, .code] && place.missing[1].from == "project" && place.isSearching)
        let answer = try JSONDecoder().decode(EnvAnswer.self, from: Data(#"{"saved": ["A"], "would_change": ["B"], "also_in": ["s2"], "env": null}"#.utf8))
        #expect(answer == EnvAnswer(saved: ["A"], wouldChange: ["B"], alsoIn: ["s2"]))
    }

    // MARK: A key in a message

    /// Keys are put together here, so that nobody who looks for keys in this project finds one.
    private nonisolated static let messages: [[String]] = [
        ["use sk_live_#4eC39HqLyjWDarjtT1zdp7dc please", "STRIPE_SECRET_KEY", "use STRIPE_SECRET_KEY please"],
        ["STRIPE_KEY=sk_live_#4eC39HqLyjWDarjtT1zdp7dc\nand run it", "STRIPE_KEY", "STRIPE_KEY\nand run it"],
        ["my token is ghp_#abcdefghijABCDEFGHIJ0123456789abcdef.", "GITHUB_TOKEN", "my token is GITHUB_TOKEN."],
        ["aws: AKIA#IOSFODNN7EXAMPLE", "AWS", "AWS"],
        ["it is AKIA#IOSFODNN7EXAMPLE", "AWS_ACCESS_KEY_ID", "it is AWS_ACCESS_KEY_ID"],
        ["the api key is 8f3kQ92jfLs0Zx7PqMn4vB1t, thanks", "API_KEY", "the api key is API_KEY, thanks"],
        ["connect to postgres://sam:hunter22@db.example.com/orders now", "DATABASE_URL", "connect to DATABASE_URL now"],
        ["mail_token: 'x7Kp09QmZtR4uV8w'", "MAIL_TOKEN", "MAIL_TOKEN"],
        ["a\n-----BEGIN RSA #PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\nb", "PRIVATE_KEY", "a\nPRIVATE_KEY\nb"],
    ]

    @Test(arguments: messages) func findsAKey(_ message: [String]) throws {
        let text = message[0].replacingOccurrences(of: "#", with: ""), keys = KeyFinder.keys(in: text)
        #expect(keys.map(\.name) == [message[1]])
        #expect(KeyFinder.hiding(try #require(keys.first), in: text) == message[2])
    }

    /// What people write every day, and where a warning would only be in the way.
    private nonisolated static let harmless: [String] = [
        "Fix the key handling in src/keyboard/KeyMap.swift and run the tests again",
        "the commit is 2d81563f7a9b0c1d2e3f4a5b6c7d8e9f0a1b2c3d, look at it",
        "key: claude-3-opus-latest", "token = process.env.GITHUB_TOKEN", "API_KEY=your-key-here", "password: ${PASSWORD}",
        "Why is primaryKey: userIdentifierColumn wrong?", "secret: SecretManager.shared.currentValue", "keyboardShortcut(.return, modifiers: .command)",
        "redis://user:pass@localhost:6379 stays", "Use the token budget of 128000 for 2026-12-25", "see https://example.com/docs/keys/2026/12/25/how-to",
        "sk-learn-extension-for-python-3 is slow", "let key = \"settings.window.width.v2\"", "",
    ]

    @Test(arguments: harmless) func leavesOtherTextAlone(_ text: String) { #expect(KeyFinder.keys(in: text).isEmpty) }

    @Test func aLongMessageIsReadAtOnce() {
        let text = String(repeating: "The token count of this line is 42 and its key is short, see src/a/b.swift:12. ", count: 2_000)
        let start = ContinuousClock.now
        #expect(KeyFinder.keys(in: text).isEmpty)
        #expect(ContinuousClock.now - start < .milliseconds(800))
    }

    #if os(macOS)
    /// On a clipboard of its own, never on the one of this Mac.
    @Test func aCopiedKeyIsMarkedAndTakenBack() {
        let board = NSPasteboard(name: .init("hypergravity.tests.\(UUID())"))
        defer { board.releaseGlobally() }
        Clipboard.copySecret("made-up", to: board)
        #expect(board.string(forType: .string) == "made-up")
        #expect(board.types?.contains(.init("org.nspasteboard.ConcealedType")) == true)
        Clipboard.takeBack()
        #expect(board.string(forType: .string) == nil)
        // Something else was copied since: that stays.
        Clipboard.copySecret("made-up", to: board)
        board.clearContents()
        board.setString("mine", forType: .string)
        Clipboard.takeBack()
        #expect(board.string(forType: .string) == "mine")
    }
    #endif
}
