import Foundation
import Testing
@testable import EngineKit

@Suite("What the engine says about checks", .serialized)
struct CheckQuestionTests {
    private static let project = """
    print -l 'test:' '\\t@cat $$PWD/result.txt; ! grep -q failed result.txt' > Makefile; print '34 passed in 0.12s' > result.txt
    mkdir web; print '{"scripts":{"lint":"x"}}' > web/package.json; commit 'With checks'; copy work
    """

    @Test("Finds one, runs it for exactly these files, and says so in the facts")
    func run() async throws {
        let talk = try Talk(Self.project)
        let path = talk.path("work")
        let found = await talk.ask("checks", ["path": path]).ok.checks.items
        #expect(found.map(\.name.words) == ["make test", "npm run lint (web)"] && found.map(\.command.words) == ["make test", "npm run lint"])
        #expect(found.map(\.folder.words) == ["", "web"] && found.allSatisfy { $0.is_ours.isFalse && $0.last.isNull && $0.is_current.isNull })
        #expect(await talk.ask("checks", ["path": path + "/web"]).ok.checks[0].name.words == "npm run lint (web)")

        let check = try #require(found[0].id.words)
        let answer = await talk.ask("run_check", ["path": path, "check": check])
        let result = answer.ok
        #expect(result.state.words == "passed" && result.check.words == check && result.name.words == "make test" && result.reason.isNull)
        #expect(result.is_counted.isTrue && result.passed.whole == 34 && result.failed.whole == 0 && result.skipped.whole == 0)
        #expect(result.where.words == "copy" && result.first_failure.isNull && result.output.words == "34 passed in 0.12s\n")
        #expect(!result.started_at.isNull && !result.ended_at.isNull && !result.seconds.isNull)
        let said = talk.said(to: answer.id.whole)
        #expect(said.map(\.event.words) == ["started", "output", nil] && said[1].text.words == "34 passed in 0.12s\n")

        let facts = await talk.ask("facts", ["path": path]).ok
        #expect(facts.tree.words == result.tree.words && facts.results.items.map(\.check.words) == [check])
        #expect(facts.results[0].state.words == "passed" && facts.results[0].output.isNull)
        #expect(await talk.ask("checks", ["path": path]).ok.checks[0].is_current.isTrue)

        // After a change nobody knows any more, and back at the old content the old result is true again.
        try talk.run("print '1 failed, 33 passed in 0.12s' > result.txt", in: "work")
        #expect(await talk.ask("facts", ["path": path]).ok.results.items.isEmpty)
        let old = await talk.ask("checks", ["path": path]).ok.checks[0]
        #expect(old.is_current.isFalse && old.last.id.words == result.id.words && old.last.output.words == "34 passed in 0.12s\n")
        let failed = await talk.ask("run_check", ["path": path, "check": check]).ok
        #expect(failed.state.words == "failed" && failed.failed.whole == 1 && failed.first_failure.words?.contains("1 failed, 33 passed") == true)
        try talk.run("git checkout -q result.txt", in: "work")
        #expect(await talk.ask("facts", ["path": path]).ok.results.items.map(\.id.words) == [result.id.words])
        // The main folder has the same content, but nobody ran anything there.
        #expect(await talk.ask("facts", ["path": talk.path()]).ok.results.items.isEmpty)
    }

    @Test("One that a person wrote, and one that is not there any more")
    func own() async throws {
        let talk = try Talk(Self.project)
        let path = talk.path("work")
        let saved = await talk.ask("save_check", ["path": path, "name": "Smoke", "command": " echo $((40 + 2)) | sed 's/^/total /' ", "folder": "web"]).ok
        #expect(saved.name.words == "Smoke" && saved.command.words == "echo $((40 + 2)) | sed 's/^/total /'" && saved.folder.words == "web")
        let id = try #require(saved.id.words)
        #expect(await talk.ask("checks", ["path": talk.path()]).ok.checks.items.map(\.name.words) == ["Smoke", "make test", "npm run lint (web)"])
        #expect(await talk.ask("run_check", ["path": path, "check": id]).ok.output.words == "total 42\n")
        // The same as one that is found is that one, and is not kept twice.
        #expect(await talk.ask("save_check", ["path": path, "command": "make test"]).ok.is_ours.isFalse)
        for folder in ["/etc", "../x"] { #expect(!(await talk.ask("save_check", ["path": path, "command": "ls", "folder": folder]).error.isNull)) }

        #expect(await talk.ask("forget_check", ["path": path, "check": id]).error.isNull)
        #expect(!(await talk.ask("forget_check", ["path": path, "check": id]).error.isNull))
        #expect(!(await talk.ask("run_check", ["path": path, "check": id]).error.isNull))
        let gone = await talk.ask("run_check", ["path": path, "check": id, "name": "Smoke", "command": "echo still; exit 3", "folder": "web"]).ok
        #expect(gone.state.words == "failed" && gone.check.words == id && gone.name.words == "Smoke" && gone.first_failure.words == "still")
        #expect(await talk.ask("run_check", ["path": path, "command": "true", "folder": "nowhere"]).ok.reason.words == "no_folder")
    }

    @Test("Rules decide where it may write")
    func sandbox() async throws {
        let talk = try Talk(Self.project)
        let rules = "(version 1)(allow default)(deny file-write*)(allow file-write* (subpath (param \"FOLDER\")) (subpath (param \"SCRATCH\")) (literal \"/dev/null\"))"
        let command = "echo x > here && echo fine; echo x > \(talk.path("outside"))"
        let result = await talk.ask("run_check", ["path": talk.path("work"), "command": command, "sandbox": rules]).ok
        #expect(result.state.words == "failed" && result.output.words?.hasPrefix("fine\n") == true)
        #expect(!FileManager.default.fileExists(atPath: talk.path("outside")) && !FileManager.default.fileExists(atPath: talk.path("work/here")))
    }

    @Test("Stopped by a question, and by the end of the helper", .timeLimit(.minutes(1)))
    func stopped() async throws {
        let talk = try Talk(Self.project)
        let path = talk.path("work"), mark = talk.path("mark")
        func start() async -> Int {
            let id = talk.newNumber()
            await talk.send(["id": id, "do": "run_check", "path": path, "command": "echo runs; sleep 1; echo x >> \(mark); sleep 60"])
            #expect(await talk.waits(seconds: 30) { talk.said(to: id).contains { $0.event.words == "output" } })
            return id
        }
        let first = await start()
        await talk.send(["id": first, "do": "cancel"])
        await talk.engine.settle()
        #expect(talk.said(to: first).last?.ok.state.words == "stopped")
        #expect(await talk.ask("checks", ["path": path]).error.isNull)
        let second = await start()
        await talk.engine.close()
        #expect(talk.said(to: second).last?.ok.state.words == "stopped")
        try await Task.sleep(for: .seconds(1.5))
        #expect(!FileManager.default.fileExists(atPath: mark))
    }

    @Test("A lot of output comes in few parts, and ends with the end")
    func pace() async throws {
        let talk = try Talk(Self.project)
        let answer = await talk.ask("run_check", ["path": talk.path("work"), "command": "for i in {1..60000}; do echo \"line $i\"; done"])
        let parts = talk.said(to: answer.id.whole).filter { $0.event.words == "output" }.compactMap(\.text.words)
        #expect(parts.count < 40 && parts.allSatisfy { $0.count <= 8000 } && parts.last?.hasSuffix("line 60000\n") == true)
        #expect(answer.ok.output.words?.hasSuffix("line 60000\n") == true)
    }
}
