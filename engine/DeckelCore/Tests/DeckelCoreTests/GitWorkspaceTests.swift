import Foundation
import DeckelCore
import Testing

@Suite("GitWorkspace & Conflict Radar")
struct GitWorkspaceTests {
    @Test("The quick count of projects says the same as the real look, worktrees and deep folders included")
    func countsProjects() async throws {
        let fixture = try await TempGitFixture(name: "count")
        defer { fixture.cleanup() }
        try fixture.writeFile("a.txt", content: "a")
        try await fixture.commitAll("Initial commit")
        _ = try await fixture.addLinkedWorktree(folderName: "demo-agent-b", branchName: "agent-b")
        for path in ["clients/north/site", "node_modules/package"] {
            let folder = fixture.baseURL.appendingPathComponent(path)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try await fixture.runGit(["init", "-q"], in: folder)
        }
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        #expect(await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path]).count == 2)
        #expect(GitWorkspaceService.countProjects(under: fixture.baseURL.path) == 2)
        #expect(GitWorkspaceService.countProjects(under: fixture.mainRepoURL.path) == 1)
        #expect(GitWorkspaceService.countProjects(under: fixture.storeDirURL.path) == 0)
        #expect(GitWorkspaceService.countProjects(under: fixture.baseURL.path + "/not-there") == 0)
    }

    @Test("Discovers linked worktrees and detects Amber file overlap vs Red real merge conflict")
    func discoversWorktreesAndDetectsOverlapAndMergeConflict() async throws {
        let fixture = try await TempGitFixture(name: "radar")
        defer { fixture.cleanup() }

        // Build a 30-line base file so top/bottom edits merge cleanly (Amber), then same-line edits conflict (Red)
        let baseLines = (1...30).map { "line \($0): original content" }.joined(separator: "\n") + "\n"
        try fixture.writeFile("shared.txt", content: baseLines)
        try fixture.writeFile("readme.md", content: "# Demo\n")
        try await fixture.commitAll("Initial commit")

        let wtB = try await fixture.addLinkedWorktree(folderName: "demo-agent-b", branchName: "agent-b")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)

        // 1. Discovery check
        let discovered = await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path])
        #expect(discovered.count == 1)
        let workspace = try #require(discovered.first)
        #expect(workspace.worktrees.count == 2)
        let branches = Set(workspace.worktrees.map(\.displayBranch))
        #expect(branches == Set(["main", "agent-b"]))

        // 2. Amber overlap: edit line 1 in main and line 30 in agent-b (disjoint regions, clean 3-way merge)
        var linesA = (1...30).map { "line \($0): original content" }
        linesA[0] = "line 1: edited by agent A"
        try fixture.writeFile("shared.txt", content: linesA.joined(separator: "\n") + "\n", in: fixture.mainRepoURL)

        var linesB = (1...30).map { "line \($0): original content" }
        linesB[29] = "line 30: edited by agent B"
        try fixture.writeFile("shared.txt", content: linesB.joined(separator: "\n") + "\n", in: wtB)

        let amberWorkspaces = await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path])
        let amberConflicts = await coordinator.git.computeConflictRadar(workspaces: amberWorkspaces)
        #expect(amberConflicts.count == 1)
        let amber = try #require(amberConflicts.first)
        #expect(amber.severity == .overlap)
        #expect(amber.paths == ["shared.txt"])

        // 3. Red true merge conflict: edit line 15 differently in both uncommitted worktrees
        linesA[14] = "line 15: agent A conflicting rewrite"
        try fixture.writeFile("shared.txt", content: linesA.joined(separator: "\n") + "\n", in: fixture.mainRepoURL)

        linesB[14] = "line 15: agent B conflicting rewrite"
        try fixture.writeFile("shared.txt", content: linesB.joined(separator: "\n") + "\n", in: wtB)

        // Snapshot main's live .git/index before conflict radar to ensure radar leaves live index untouched
        let liveIndexURL = fixture.mainRepoURL.appendingPathComponent(".git/index")
        let indexBefore = try Data(contentsOf: liveIndexURL)

        let redWorkspaces = await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path])
        let redConflicts = await coordinator.git.computeConflictRadar(workspaces: redWorkspaces)
        #expect(redConflicts.count == 1)
        let red = try #require(redConflicts.first)
        #expect(red.severity == .mergeConflict)
        #expect(red.paths.contains("shared.txt"))

        let indexAfter = try Data(contentsOf: liveIndexURL)
        #expect(indexBefore == indexAfter)
    }
}
