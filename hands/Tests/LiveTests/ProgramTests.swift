import AppKit
import Testing
@testable import HandsKit

/// The real program, over its input and output, as the helper uses it.
@Suite(.onAFreeMac) struct ProgramTests {
    @Test func speaksInLines() async throws {
        try await Trial.run { trial in
            let hands = try Program(Built.hands, ["--with-parent", "--only", Rules.testApp])
            func ask(_ id: Int, _ given: [String: Value]) async throws -> Value? {
                try hands.send(.map(["id": .number(Double(id)), "session": "s", "app": .text(Rules.testApp), "pid": .number(Double(trial.app.pid))].merging(given) { $1 }))
                return await hands.lines.first { $0["id"] == .number(Double(id)) }
            }
            #expect(try await ask(1, ["do": "look"])?["error"]?["why"] == "not_allowed")
            #expect(try await ask(2, ["do": "allow"])?["ok"] != nil)
            let look = try await ask(3, ["do": "look"])
            #expect(look?["ok"]?["title"] == "Expenses")
            // A broken line harms nobody.
            try hands.send(raw: "this is no question\n{\"id\":\n\n")
            #expect(try await ask(4, ["do": "permissions"])?["ok"]?["accessibility"] == 1)
            #expect(await hands.lines.first(within: 1) { $0["error"] == "This line is no question." } != nil)
            await hands.end()
            #expect(!hands.isRunning)
        }
    }

    /// What macOS allows the hands is not for everybody who can start them.
    @Test func worksOnlyForTheHelper() async throws {
        func firstLine(_ path: String, _ arguments: [String]) async throws -> Value? {
            let program = try Program(path, arguments + ["--only", Rules.testApp])
            try? program.send(["id": 1, "do": "permissions"])
            let line = await program.lines.first { _ in true }
            await program.end()
            #expect(!program.isRunning)
            return line
        }
        let refusal: Value = ["error": "Only Hypergravity may start this."]
        // Commands of an agent run in a sandbox.
        #expect(try await firstLine("/usr/bin/sandbox-exec", ["-p", "(version 1)(allow default)", Built.hands]) == refusal)

        // Packed as in the app, with a small program in the place of the app and in the place of the helper, which starts
        // what it is given. A copy of a program of macOS, such as a shell, would be stopped at once.
        let files = FileManager.default, contents = files.temporaryDirectory.appending(path: "\(UUID().uuidString)/Build/Contents")
        defer { try? files.removeItem(at: contents.deletingLastPathComponent().deletingLastPathComponent()) }
        let hands = contents.appending(path: "Helpers/Hands/Contents/MacOS/hypergravity-hands")
        let helper = contents.appending(path: "Resources/helper/bin/hypergravity-helper"), app = contents.appending(path: "MacOS/Hypergravity")
        let starter = contents.deletingLastPathComponent().appending(path: "starter")
        try files.createDirectory(at: contents, withIntermediateDirectories: true)
        try """
        #include <spawn.h>
        #include <sys/wait.h>
        extern char **environ;
        int main(int count, char **given) {
            pid_t child; int end = 0;
            if (count < 2 || posix_spawn(&child, given[1], 0, 0, given + 1, environ)) return 1;
            waitpid(child, &end, 0);
            return WEXITSTATUS(end);
        }
        """.write(to: starter.appendingPathExtension("c"), atomically: true, encoding: .utf8)
        let compiler = try Process.run(URL(filePath: "/usr/bin/cc"), arguments: ["-o", starter.path, starter.path + ".c"])
        compiler.waitUntilExit()
        #expect(compiler.terminationStatus == 0)
        for (from, to) in [(Built.hands, hands.path), (starter.path, helper.path), (starter.path, app.path)] {
            try files.createDirectory(atPath: (to as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
            try files.copyItem(atPath: from, toPath: to)
        }
        #expect(try await firstLine(hands.path, []) == refusal)
        // Anybody can run the helper with something of their own in it.
        #expect(try await firstLine(helper.path, [hands.path]) == refusal)
        #expect(try await firstLine(app.path, [helper.path, hands.path])?["ok"]?["is_own"] == 1)
    }

    /// It answers for itself, so a permission for Hypergravity is none for the hands, and the other way round. It asks
    /// macOS for nothing here.
    @Test func hasAnIdentityOfItsOwn() async throws {
        let hands = try Program(Built.hands, ["--only", Rules.testApp])
        try hands.send(["id": 1, "do": "permissions"])
        let answer = await hands.lines.first { $0["id"] == 1 }
        #expect(answer?["ok"]?["is_own"] == 1)
        await hands.end()
        #expect(!hands.isRunning)
    }
}
