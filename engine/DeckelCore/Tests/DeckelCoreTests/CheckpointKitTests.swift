import Foundation
import DeckelCore
import Testing

@Suite("CheckpointKit Safe Capture & Restore")
struct CheckpointKitTests {
    @Test("Private-index capture leaves live index and git status byte-for-byte identical, clones .env")
    func privateIndexCaptureAndAPFSClone() async throws {
        let fixture = try await TempGitFixture(name: "cp-capture")
        defer { fixture.cleanup() }

        try fixture.writeFile(".gitignore", content: ".env\n")
        try fixture.writeFile("tracked.txt", content: "v1\n")
        try await fixture.commitAll("Initial")

        // Create mixed state: staged file, unstaged edit, untracked file, ignored .env
        try fixture.writeFile("staged.txt", content: "staged content\n")
        try await fixture.runGit(["add", "staged.txt"])
        try fixture.writeFile("tracked.txt", content: "v2 dirty\n")
        try fixture.writeFile("untracked.txt", content: "new agent draft\n")
        try fixture.writeFile(".env", content: "SECRET_TOKEN=alpha\n")

        let indexURL = fixture.mainRepoURL.appendingPathComponent(".git/index")
        let indexBefore = try Data(contentsOf: indexURL)
        let statusBefore = try await fixture.runGit(["status", "--porcelain=v2"]).stdoutString
        let headBefore = try await fixture.runGit(["rev-parse", "HEAD"]).stdoutString

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let workspaces = await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path])
        let wt = try #require(workspaces.first?.worktrees.first)

        let checkpoint = try await coordinator.checkpoints.capture(
            worktree: wt,
            trigger: .manual,
            label: "Baseline before refactor",
            ignoredPatterns: [".env"]
        )

        let indexAfter = try Data(contentsOf: indexURL)
        let statusAfter = try await fixture.runGit(["status", "--porcelain=v2"]).stdoutString
        let headAfter = try await fixture.runGit(["rev-parse", "HEAD"]).stdoutString

        #expect(indexBefore == indexAfter)
        #expect(statusBefore == statusAfter)
        #expect(headBefore == headAfter)
        #expect(checkpoint.refName.hasPrefix("refs/oovra/cp/"))
        #expect(checkpoint.ignoredClones.count == 1)
        #expect(checkpoint.ignoredClones.first?.relativePath == ".env")
        #expect(checkpoint.ignoredClones.first?.usedAPFSClone == true)

        // Mutate .env and verify checkpoint vault still holds original bytes (CoW isolation)
        try fixture.writeFile(".env", content: "SECRET_TOKEN=mutated\n")
        let vaultPath = try #require(checkpoint.ignoredClones.first?.vaultPath)
        let vaultEnv = try String(contentsOfFile: vaultPath, encoding: .utf8)
        #expect(vaultEnv == "SECRET_TOKEN=alpha\n")
    }

    @Test("Mandatory pre-restore safety failure aborts untouched; surgical restore, quarantine, and Undo Restore work")
    func safeRestoreQuarantineAndUndo() async throws {
        let fixture = try await TempGitFixture(name: "cp-restore")
        defer { fixture.cleanup() }

        try fixture.writeFile("a.txt", content: "a-v1\n")
        try fixture.writeFile("b.txt", content: "b-v1\n")
        try await fixture.commitAll("Initial")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let wt = try #require(await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path]).first?.worktrees.first)

        // Capture Checkpoint C1
        let cp1 = try await coordinator.checkpoints.capture(worktree: wt, trigger: .manual, label: "C1 clean")

        // Agent mutates a.txt, b.txt and creates a brand new file extra.txt
        try fixture.writeFile("a.txt", content: "a-v2-agent\n")
        try fixture.writeFile("b.txt", content: "b-v2-agent\n")
        try fixture.writeFile("extra.txt", content: "agent created file\n")

        // 1. If mandatory pre-restore safety checkpoint fails, abort with ZERO files modified
        await #expect(throws: DeckelError.self) {
            _ = try await coordinator.checkpoints.restore(
                worktree: wt,
                target: cp1,
                simulateSafetyFailure: true
            )
        }
        #expect(try fixture.readFile("a.txt") == "a-v2-agent\n")
        #expect(try fixture.readFile("extra.txt") == "agent created file\n")

        // 2. Preview shows exact changes (modify a.txt, modify b.txt, quarantine extra.txt)
        let preview = try await coordinator.checkpoints.previewRestore(worktree: wt, target: cp1)
        #expect(preview.changes.count == 3)
        #expect(preview.changes.contains(RestoreFileChange(path: "a.txt", kind: .modify)))
        #expect(preview.changes.contains(RestoreFileChange(path: "b.txt", kind: .modify)))
        #expect(preview.changes.contains(RestoreFileChange(path: "extra.txt", kind: .quarantine)))

        // 3. Surgical single-file restore of a.txt only
        let partial = try await coordinator.checkpoints.restore(worktree: wt, target: cp1, paths: ["a.txt"])
        #expect(partial.verified)
        #expect(try fixture.readFile("a.txt") == "a-v1\n")
        #expect(try fixture.readFile("b.txt") == "b-v2-agent\n")
        #expect(try fixture.readFile("extra.txt") == "agent created file\n")

        // 4. Full restore to C1: b.txt reverts, extra.txt is quarantined safely (not rm -rf'd)
        let fullResult = try await coordinator.checkpoints.restore(worktree: wt, target: cp1, useTrashForRemovals: false)
        #expect(fullResult.verified)
        #expect(fullResult.safetyCheckpoint.trigger == .preRestore)
        #expect(try fixture.readFile("b.txt") == "b-v1\n")
        #expect(!FileManager.default.fileExists(atPath: fixture.mainRepoURL.appendingPathComponent("extra.txt").path))
        #expect(fullResult.quarantinedPaths == ["extra.txt"])
        let qDir = try #require(fullResult.quarantineDirectory)
        let quarantinedCopy = URL(fileURLWithPath: qDir).appendingPathComponent("extra.txt")
        #expect(try String(contentsOf: quarantinedCopy, encoding: .utf8) == "agent created file\n")

        // 5. 1-click Undo Restore using the safety checkpoint restores b.txt and extra.txt!
        let undoResult = try await coordinator.checkpoints.restore(worktree: wt, target: fullResult.safetyCheckpoint)
        #expect(undoResult.verified)
        #expect(try fixture.readFile("b.txt") == "b-v2-agent\n")
        #expect(try fixture.readFile("extra.txt") == "agent created file\n")
    }
}
