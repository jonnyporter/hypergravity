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

    private final class Seen: @unchecked Sendable {
        private let lock = NSLock()
        private var all: Set<String> = []
        var ids: Set<String> { lock.withLock { all } }
        func add(_ new: Set<String>) { lock.withLock { all.formUnion(new) } }
        func reset() { lock.withLock { all = [] } }
        /// A busy system tells late.
        func waits(for id: String, seconds: Double = 150) async throws {
            let end = Date().addingTimeInterval(seconds)
            while !ids.contains(id), Date() < end { try await Task.sleep(for: .milliseconds(50)) }
        }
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
        try ShellFixture.run("mkdir ../mark{0..4}", in: repo)
        var marks = (0...4).map { number in
            let path = fixture.base.appendingPathComponent("mark\(number)").path
            return Worktree(id: path, repoID: path, name: path, rootPath: path, gitDir: path + "/.git", commonDir: path + "/.git", isMain: true)
        }
        let seen = Seen()
        let watcher = WorktreeWatcher(worktrees: [main, nested] + marks, latency: 0.1) { seen.add($0) }
        defer { withExtendedLifetime(watcher) {} }

        func changed(by script: String) async throws -> Set<String> {
            seen.reset()
            try ShellFixture.run(script, in: repo)
            // Once the last write is told, everything before it is told as well.
            let mark = marks.removeFirst()
            try ShellFixture.run("print x > '\(mark.rootPath)/x.txt'", in: repo)
            try await seen.waits(for: mark.id)
            return seen.ids.filter { !$0.contains("/mark") }
        }
        // What was written before may still be on its way.
        _ = try await changed(by: ":")
        #expect(try await changed(by: "print b > a.txt") == [main.id])
        #expect(try await changed(by: "print b > nested/a.txt") == [nested.id])
        #expect(try await changed(by: "print b > node_modules/x/y.js; print b | git hash-object -w --stdin >/dev/null") == [])
        #expect(try await changed(by: "git -C nested add a.txt") == [nested.id])
    }

    @Test("What one watcher was not told yet, the one after it is told")
    func handingOver() async throws {
        let fixture = try ShellFixture("handover")
        defer { fixture.cleanup() }
        let repo = try makeRepository(fixture, "print a > a.txt; git add .; git commit -qm base")
        let git = await (try DeckelCoordinator(baseDirectoryURL: fixture.store)).git
        let main = try await git.resolveWorktree(at: repo.path).worktree
        let early = Seen(), late = Seen()
        // This one waits ten minutes with everything it is told, like a system that is far behind.
        var watcher = WorktreeWatcher(worktrees: [main], latency: 600) { early.add($0) }
        try await Task.sleep(for: .seconds(1))
        try ShellFixture.run("print b > a.txt", in: repo)
        try await Task.sleep(for: .seconds(1))
        watcher = WorktreeWatcher(worktrees: [main], latency: 0.1, after: watcher) { late.add($0) }
        try await late.waits(for: main.id)
        #expect(late.ids == [main.id])
        #expect(early.ids.isEmpty)
        withExtendedLifetime(watcher) {}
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
