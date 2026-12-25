import DeckelCore
import Foundation
import Testing

@Suite("Following changes, automatic checkpoints and gate setup")
struct WatcherAndSuggestionTests {
    private func makeRepository(_ fixture: ShellFixture, _ script: String) throws -> URL {
        let repo = fixture.base.appendingPathComponent("repo")
        try FileManager.default.createDirectory(at: repo, withIntermediateDirectories: true)
        try ShellFixture.run("git init -q -b main; git config user.name T; git config user.email t@example.invalid; \(script)", in: repo)
        return repo
    }

    private actor Seen {
        private(set) var ids: Set<String> = []
        func add(_ new: Set<String>) { ids.formUnion(new) }
        func reset() { ids = [] }
    }

    @Test("Changes are attributed to the right worktree, and noise is ignored")
    func watcher() async throws {
        let fixture = try ShellFixture("watcher")
        defer { fixture.cleanup() }
        let repo = try makeRepository(fixture, """
        print -r -- 'node_modules' > .gitignore; mkdir -p node_modules/x; print a > a.txt; git add .; git commit -qm base
        git worktree add -q nested -b other
        """)
        let git = await (try DeckelCoordinator(baseDirectoryURL: fixture.store)).git
        let main = try await git.resolveWorktree(at: repo.path).worktree
        let nested = try await git.resolveWorktree(at: repo.appendingPathComponent("nested").path).worktree
        let seen = Seen()
        // The fixture's own writes may still be on their way.
        try await Task.sleep(for: .seconds(2))
        let watcher = WorktreeWatcher(worktrees: [main, nested], latency: 0.1) { ids in Task { await seen.add(ids) } }
        defer { withExtendedLifetime(watcher) {} }

        func changed(by script: String) async throws -> Set<String> {
            await seen.reset()
            try ShellFixture.run(script, in: repo)
            try await Task.sleep(for: .seconds(1.5))
            return await seen.ids
        }
        #expect(try await changed(by: "print b > a.txt") == [main.id])
        #expect(try await changed(by: "print b > nested/a.txt") == [nested.id])
        #expect(try await changed(by: "print b > node_modules/x/y.js; print b | git hash-object -w --stdin >/dev/null") == [])
        #expect(try await changed(by: "git -C nested add a.txt") == [nested.id])
    }

    @Test("Automatic checkpoints skip unchanged files and only the newest are kept")
    func quietCheckpoints() async throws {
        let fixture = try ShellFixture("quiet")
        defer { fixture.cleanup() }
        let repo = try makeRepository(fixture, "print a > a.txt; git add .; git commit -qm base")
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        let worktree = try await coordinator.git.resolveWorktree(at: repo.path).worktree
        let mine = try await coordinator.checkpoints.capture(worktree: worktree, label: "mine")
        #expect(try await coordinator.checkpointWhenQuiet(worktree: worktree, keep: 2) == nil)
        for number in 1...4 {
            try Data("\(number)".utf8).write(to: repo.appendingPathComponent("a.txt"))
            #expect(try await coordinator.checkpointWhenQuiet(worktree: worktree, keep: 2) != nil)
            #expect(try await coordinator.checkpointWhenQuiet(worktree: worktree, keep: 2) == nil)
        }
        let left = try await coordinator.checkpoints.listCheckpoints(for: worktree.id)
        #expect(left.map(\.trigger) == [.quiet, .quiet, .manual])
        #expect(left.last?.id == mine.id)
    }

    @Test("Only scripts that exist are suggested, and own gates do not hide them")
    func suggestions() async throws {
        let fixture = try ShellFixture("suggest")
        defer { fixture.cleanup() }
        let repo = try makeRepository(fixture, #"print -r -- '{"scripts":{"lint":"true"}}' > package.json; git add .; git commit -qm base"#)
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        let worktree = try await coordinator.git.resolveWorktree(at: repo.path).worktree
        #expect(await coordinator.gates.suggestedGates(for: worktree).map(\.name) == ["Git Status Check"])

        try Data(#"{"scripts":{"build":"true"}}"#.utf8).write(to: repo.appendingPathComponent("package.json"))
        #expect(await coordinator.gates.suggestedGates(for: worktree).map(\.name) == ["npm Build"])
        try await coordinator.gates.saveGateSpec(GateSpec(workspacePath: worktree.commonDir, name: "Lint", executable: "npm", arguments: ["run", "lint"]))
        #expect(await coordinator.gates.suggestedGates(for: worktree).map(\.name) == ["Lint", "npm Build"])
    }

    @Test("Typed gate arguments keep quoted text together", arguments: [
        ("-c 'echo ok'", ["-c", "echo ok"]),
        (#"--name "a b" c\ d '' e"#, ["--name", "a b", "c d", "", "e"]),
        (#"-c "say \"hi\" 'x'""#, ["-c", #"say "hi" 'x'"#]),
        ("  ", []),
        ("-c 'open", nil),
    ] as [(String, [String]?)])
    func arguments(text: String, expected: [String]?) {
        #expect(GateSpec.splitArguments(text) == expected)
    }
}
