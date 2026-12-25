import Foundation
import DeckelCore
import Testing

@Suite("Diff Hunk Actions & Blob-Bound Approvals")
struct DiffActionsTests {
    @Test("Single-hunk stage & unstage preserve unrelated hunks; revert captures safety backup; approval invalidates on edit")
    func singleHunkStageUnstageRevertAndApprovalInvalidation() async throws {
        let fixture = try await TempGitFixture(name: "diff-hunks")
        defer { fixture.cleanup() }

        let originalLines = (1...45).map { "line \($0): original" }
        try fixture.writeFile("code.swift", content: originalLines.joined(separator: "\n") + "\n")
        try await fixture.commitAll("Base file")

        var editedLines = originalLines
        editedLines[1] = "line 2: FIRST HUNK EDIT"
        editedLines[42] = "line 43: SECOND HUNK EDIT"
        try fixture.writeFile("code.swift", content: editedLines.joined(separator: "\n") + "\n")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let wt = try #require(await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path]).first?.worktrees.first)

        // 1. Load diffs and verify two separate hunks
        let initialDiffs = try await coordinator.git.loadDiffFiles(for: wt)
        let workingFile = try #require(initialDiffs.first(where: { $0.path == "code.swift" && $0.layer == .working }))
        #expect(workingFile.hunks.count == 2)

        // 2. Blob-bound Approve on hunk 0
        let hunk0 = workingFile.hunks[0]
        try await coordinator.git.setHunkApproved(worktree: wt, hunk: hunk0, approved: true)
        let afterApprove = try await coordinator.git.loadDiffFiles(for: wt)
        let approvedFile = try #require(afterApprove.first(where: { $0.path == "code.swift" && $0.layer == .working }))
        #expect(approvedFile.hunks[0].isApproved == true)
        #expect(approvedFile.hunks[1].isApproved == false)

        // 3. Stage ONLY hunk 0 -> staged diff has hunk 0, working diff has ONLY hunk 1
        try await coordinator.git.stageHunk(worktree: wt, file: approvedFile, hunk: approvedFile.hunks[0])
        let afterStage = try await coordinator.git.loadDiffFiles(for: wt)
        let stagedAfter = try #require(afterStage.first(where: { $0.path == "code.swift" && $0.layer == .staged }))
        let workingAfter = try #require(afterStage.first(where: { $0.path == "code.swift" && $0.layer == .working }))
        #expect(stagedAfter.hunks.count == 1)
        #expect(stagedAfter.hunks[0].rawHunkText.contains("FIRST HUNK EDIT"))
        #expect(workingAfter.hunks.count == 1)
        #expect(workingAfter.hunks[0].rawHunkText.contains("SECOND HUNK EDIT"))

        // 4. Unstage hunk 0 -> staged diff disappears, both hunks remain in working tree
        try await coordinator.git.unstageHunk(worktree: wt, file: stagedAfter, hunk: stagedAfter.hunks[0])
        let afterUnstage = try await coordinator.git.loadDiffFiles(for: wt)
        #expect(afterUnstage.first(where: { $0.path == "code.swift" && $0.layer == .staged }) == nil)
        let workingRestored = try #require(afterUnstage.first(where: { $0.path == "code.swift" && $0.layer == .working }))
        #expect(workingRestored.hunks.count == 2)

        // 5. Modify hunk 0 slightly -> prior blob-bound approval must automatically become stale (false)
        editedLines[1] = "line 2: FIRST HUNK EDITED AGAIN"
        try fixture.writeFile("code.swift", content: editedLines.joined(separator: "\n") + "\n")
        let afterMutate = try await coordinator.git.loadDiffFiles(for: wt)
        let mutatedFile = try #require(afterMutate.first(where: { $0.path == "code.swift" && $0.layer == .working }))
        #expect(mutatedFile.hunks[0].isApproved == false)

        // 6. Revert ONLY hunk 0 -> hunk 0 reverts cleanly, hunk 1 survives, safety checkpoint saved
        let safety = try await coordinator.git.revertHunk(worktree: wt, file: mutatedFile, hunk: mutatedFile.hunks[0])
        #expect(safety.trigger == .preRevert)
        let contentAfterRevert = try fixture.readFile("code.swift")
        #expect(contentAfterRevert.contains("line 2: original"))
        #expect(contentAfterRevert.contains("line 43: SECOND HUNK EDIT"))
    }
}
