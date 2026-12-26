@testable import CheckpointKit
import Foundation
import DeckelCore
import Testing

/// Situations where a restore could lose work. Every script runs in a throwaway repository.
@Suite("Checkpoint safety")
struct CheckpointSafetyTests {
    private struct Setup {
        let fixture: ShellFixture
        let repo: URL
        let coordinator: DeckelCoordinator
        let worktree: Worktree

        init(_ name: String, _ script: String) async throws {
            fixture = try ShellFixture(name)
            repo = fixture.base.appendingPathComponent("demo-repo")
            try ShellFixture.run(ShellFixture.committed + script, in: repo)
            coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
            worktree = try await coordinator.git.resolveWorktree(at: repo.path).worktree
        }

        func capture(patterns: [String] = [".env", ".env.local"]) async throws -> Checkpoint {
            try await coordinator.checkpoints.capture(worktree: worktree, label: "safety", ignoredPatterns: patterns)
        }

        func text(_ path: String) -> String? {
            try? String(contentsOf: repo.appendingPathComponent(path), encoding: .utf8)
        }
    }

    @Test("Staged content survives git gc and comes back")
    func stagedContentSurvivesGarbageCollection() async throws {
        let setup = try await Setup("gc", "print -r -- 'only staged' > a.txt; git add a.txt; print -r -- 'later edit' > a.txt")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        try ShellFixture.run("git reset -q --hard; git reflog expire --expire=now --all; git gc -q --prune=now", in: setup.repo)
        let result = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint)
        #expect(result.verified)
        #expect(try ShellFixture.run("git show :a.txt", in: setup.repo) == "only staged\n")
        #expect(setup.text("a.txt") == "later edit\n")
    }

    @Test("Looking at changes adds nothing to the repository")
    func inspectionLeavesNoObjects() async throws {
        let setup = try await Setup("inspect", "")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        let service = await setup.coordinator.checkpoints
        func objects() throws -> String { try ShellFixture.run("find .git/objects -type f | sort", in: setup.repo) }
        let before = try objects()
        let run = GateRun(
            gateID: UUID(), gateName: "g", worktreeID: setup.worktree.id, checkpointID: checkpoint.id, pinnedTreeOID: checkpoint.treeOID,
            status: .passed, startedAt: Date(), logPath: "", logExcerpt: "", commandSummary: ""
        )
        for version in 1...3 {
            try ShellFixture.run("print -r -- 'unsaved \(version)' > a.txt; print -r -- 'new \(version)' > new.txt", in: setup.repo)
            #expect(try await service.previewRestore(worktree: setup.worktree, target: checkpoint).changes.map(\.path) == ["a.txt", "new.txt"])
            #expect(try await service.diffAgainstLive(worktree: setup.worktree, checkpoint: checkpoint).contains("+unsaved \(version)"))
            #expect(await setup.coordinator.gates.evaluateStaleness(runs: [run], worktree: setup.worktree).first?.status == .stale)
            #expect(try await setup.coordinator.git.loadDiffFiles(for: setup.worktree).count == 2)
        }
        #expect(try objects() == before)
    }

    @Test("Ignored files outside the default patterns are backed up before being overwritten")
    func customIgnoredFileIsBackedUp() async throws {
        let setup = try await Setup("ignored", "mkdir config; print -r -- 'config/keys.json' > .gitignore; print -r -- old > config/keys.json")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture(patterns: ["config/keys.json"])
        #expect(checkpoint.ignoredClones.map(\.relativePath) == ["config/keys.json"])
        try ShellFixture.run("print -r -- 'new keys, only copy' > config/keys.json", in: setup.repo)
        let result = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint, restoreIgnoredClones: true)
        #expect(setup.text("config/keys.json") == "old\n")
        _ = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: result.safetyCheckpoint, restoreIgnoredClones: true)
        #expect(setup.text("config/keys.json") == "new keys, only copy\n")
    }

    @Test("A checkpoint of one worktree is refused in another")
    func refusesOtherWorktree() async throws {
        let setup = try await Setup("other", "git worktree add -q -b side ../side; print -r -- 'side work' > ../side/a.txt")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        let sidePath = setup.fixture.base.appendingPathComponent("side")
        let side = try await setup.coordinator.git.resolveWorktree(at: sidePath.path).worktree
        await #expect(throws: DeckelError.self) {
            _ = try await setup.coordinator.checkpoints.restore(worktree: side, target: checkpoint)
        }
        #expect(try String(contentsOf: sidePath.appendingPathComponent("a.txt"), encoding: .utf8) == "side work\n")
    }

    @Test("A failure halfway puts every file back")
    func failureRollsBack() async throws {
        let setup = try await Setup("rollback", "mkdir locked; print -r -- l1 > locked/l.txt; print -r -- z1 > z.txt")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        try ShellFixture.run("print -r -- 'a agent' > a.txt; print -r -- l2 > locked/l.txt; print -r -- z2 > z.txt; rm b.txt; print -r -- n > new.txt; chmod 555 locked", in: setup.repo)
        let before = try WorktreeState.capture(setup.repo)
        await #expect(throws: DeckelError.self) {
            _ = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint)
        }
        #expect(try WorktreeState.capture(setup.repo).differences(from: before, includeIndex: true) == [])
    }

    @Test("Waits for a running Git command instead of changing files under it")
    func respectsIndexLock() async throws {
        let setup = try await Setup("lock", "")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        try ShellFixture.run("print -r -- agent > a.txt; : > .git/index.lock", in: setup.repo)
        await #expect(throws: DeckelError.gitLockPresent(setup.repo.appendingPathComponent(".git/index.lock").path)) {
            _ = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint)
        }
        #expect(setup.text("a.txt") == "agent\n")
        #expect(FileManager.default.fileExists(atPath: setup.repo.appendingPathComponent(".git/index.lock").path))
    }

    @Test("Every version an agent writes during a restore ends up in the worktree or a backup")
    func concurrentWriterLosesNothing() async throws {
        let setup = try await Setup("race", "for i in {1..150}; do print -r -- $i > f$i.txt; done")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        try ShellFixture.run("for i in {1..150}; do print -r -- \"agent $i\" > f$i.txt; done", in: setup.repo)
        let file = setup.repo.appendingPathComponent("f150.txt")
        let writer = Task.detached {
            var last = ""
            for round in 0..<40 {
                last = "live edit \(round)\n"
                try Data(last.utf8).write(to: file)
                try await Task.sleep(for: .milliseconds(15))
            }
            return last
        }
        _ = try? await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint)
        let last = try await writer.value
        // The writer finished after the restore, so its final version has to be what is on disk.
        #expect(setup.text("f150.txt") == last || setup.text("f150.txt") == "150\n")
        if setup.text("f150.txt") == "150\n" {
            let safety = try await setup.coordinator.checkpoints.listCheckpoints(for: setup.worktree.id).first { $0.isSafetyBackup }
            #expect(try ShellFixture.run("git show \(try #require(safety).commitOID):f150.txt", in: setup.repo) == last)
        }
    }

    @Test("A folder can be restored on its own, and a mistyped path is refused")
    func partialRestoreOfFolder() async throws {
        let setup = try await Setup("partial", "mkdir -p src/deep; print -r -- d1 > src/deep/d.txt")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        try ShellFixture.run("print -r -- agent > src/deep/d.txt; print -r -- agent > src/code.swift; print -r -- x > src/extra.txt; print -r -- agent > a.txt", in: setup.repo)
        let result = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint, paths: ["./src/"])
        #expect(result.verified)
        #expect(setup.text("src/deep/d.txt") == "d1\n")
        #expect(setup.text("src/code.swift") == "code v1\n")
        #expect(setup.text("src/extra.txt") == nil)
        #expect(setup.text("a.txt") == "agent\n")
        for bad in ["src/cod.swift", "", "../outside", "."] {
            await #expect(throws: DeckelError.self) {
                _ = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint, paths: [bad])
            }
        }
        #expect(setup.text("a.txt") == "agent\n")
    }

    @Test("Restoring one file does not unpack the whole repository")
    func partialRestoreTouchesOnlyWhatChanged() async throws {
        let setup = try await Setup("many", "mkdir many; for i in {1..3000}; do print -r -- $i > many/file-with-a-rather-long-name-$i.txt; done")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture()
        try ShellFixture.run("for i in {1..3000}; do print -r -- x > many/file-with-a-rather-long-name-$i.txt; done", in: setup.repo)
        let paths = (1...3000).map { "many/file-with-a-rather-long-name-\($0).txt" }
        let result = try await setup.coordinator.checkpoints.restore(worktree: setup.worktree, target: checkpoint, paths: paths)
        #expect(result.verified)
        #expect(result.restoredPaths.count == 3000)
        #expect(setup.text(paths[2999]) == "3000\n")
    }
}

extension CheckpointSafetyTests {
    @Test("Secrets created after planning stay in place when a file would replace the directory")
    func lateSecretBlocksDisplacement() async throws {
        let setup = try await Setup("late-secret", "")
        defer { setup.fixture.cleanup() }
        let staged = setup.fixture.base.appendingPathComponent("staged")
        let quarantine = setup.fixture.base.appendingPathComponent("quarantine")
        try FileManager.default.createDirectory(at: staged, withIntermediateDirectories: true)
        try "replacement".write(to: staged.appendingPathComponent("output"), atomically: true, encoding: .utf8)
        var writer = WorktreeWriter(
            worktree: setup.worktree, stagedFiles: staged, quarantineRoot: quarantine,
            useTrashForRemovals: false, knownToBackup: []
        )
        try ShellFixture.run("mkdir output; print -r -- hidden > output/.env", in: setup.repo)
        #expect(throws: DeckelError.self) {
            try writer.install("output", permissions: nil, keepExistingPermissions: false)
        }
        #expect(setup.text("output/.env") == "hidden\n")
        #expect(writer.displaced.isEmpty)
        #expect(!FileManager.default.fileExists(atPath: quarantine.path))
    }
}

extension CheckpointSafetyTests {
    @Test("Checks on a saved version cannot read today's ignored secrets")
    func historicalCopyOmitsSecrets() async throws {
        let setup = try await Setup("past-check", "print -r -- 'private/' >> .gitignore")
        defer { setup.fixture.cleanup() }
        let checkpoint = try await setup.capture(patterns: [])
        try ShellFixture.run("""
            mkdir private
            print -r -- hidden > private/.env
            print -r -- key > private/prod.pem
            print -r -- example > private/.env.example
            """, in: setup.repo)
        let scratch = setup.fixture.base.appendingPathComponent("scratch")
        try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
        let copy = try await setup.coordinator.checkpoints.makeCopy(
            of: setup.worktree, in: scratch, treeOID: checkpoint.treeOID
        )
        func exists(_ name: String) -> Bool {
            FileManager.default.fileExists(atPath: copy.folder.appendingPathComponent(name).path)
        }
        #expect(!exists("private/.env"))
        #expect(!exists("private/prod.pem"))
        #expect(exists("private/.env.example"))
        #expect(setup.text("private/.env") == "hidden\n")
    }
}
