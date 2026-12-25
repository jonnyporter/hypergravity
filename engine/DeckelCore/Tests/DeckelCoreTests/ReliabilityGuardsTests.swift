import Foundation
import DeckelCore
import Testing

@Suite("Reliability & Edge-Case Guards")
struct ReliabilityGuardsTests {
    @Test("CommandRunner drains heavy concurrent stdout and stderr without pipe deadlock")
    func concurrentStdoutStderrNoDeadlock() async throws {
        // Emit >256 KB simultaneously to both stdout and stderr (well past the 64 KB macOS pipe buffer)
        let script = """
        import sys
        chunk = "X" * 1024 + "\\n"
        for i in range(300):
            sys.stdout.write(chunk)
            sys.stderr.write(chunk)
        sys.stdout.flush()
        sys.stderr.flush()
        """
        let res = try await CommandRunner.shared.run(
            executable: "/usr/bin/python3",
            arguments: ["-c", script],
            timeoutSeconds: 10
        )
        #expect(res.succeeded)
        #expect(res.stdout.count >= 300 * 1024)
        #expect(res.stderr.count >= 300 * 1024)
    }

    @Test("GitWorkspace respects existing index.lock without clobbering it")
    func respectsExistingIndexLock() async throws {
        let fixture = try await TempGitFixture(name: "lock-guard")
        defer { fixture.cleanup() }

        try fixture.writeFile("hello.txt", content: "v1\n")
        try await fixture.commitAll("Initial")
        try fixture.writeFile("hello.txt", content: "v2\n")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let wt = try #require(await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path]).first?.worktrees.first)
        let diffs = try await coordinator.git.loadDiffFiles(for: wt)
        let file = try #require(diffs.first)
        let hunk = try #require(file.hunks.first)

        // Simulate an active agent holding .git/index.lock
        let lockURL = fixture.mainRepoURL.appendingPathComponent(".git/index.lock")
        try Data("agent-lock".utf8).write(to: lockURL)
        defer { try? FileManager.default.removeItem(at: lockURL) }

        do {
            try await coordinator.git.stageHunk(worktree: wt, file: file, hunk: hunk)
            Issue.record("Expected gitLockPresent error")
        } catch let err as DeckelError {
            if case .gitLockPresent = err {
                // Expected!
            } else {
                Issue.record("Unexpected DeckelError: \(err)")
            }
        }
        // Verify Deckel never deleted the external agent's lock file
        #expect(FileManager.default.fileExists(atPath: lockURL.path))
    }

    @Test("CheckpointKit handles repository with unborn HEAD (zero commits)")
    func checkpointOnUnbornHead() async throws {
        let fixture = try await TempGitFixture(name: "unborn")
        defer { fixture.cleanup() }

        // Do NOT commit anything; leave HEAD unborn
        try fixture.writeFile("draft.swift", content: "let x = 1\n")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let wt = try #require(await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path]).first?.worktrees.first)
        #expect(wt.headOID == nil)

        let cp = try await coordinator.checkpoints.capture(worktree: wt, trigger: .manual, label: "Unborn snapshot")
        #expect(cp.headOID == nil)
        #expect(!cp.treeOID.isEmpty)

        // Modify file then restore cleanly
        try fixture.writeFile("draft.swift", content: "let x = 999\n")
        let res = try await coordinator.checkpoints.restore(worktree: wt, target: cp)
        #expect(res.verified)
        #expect(try fixture.readFile("draft.swift") == "let x = 1\n")
    }
}
