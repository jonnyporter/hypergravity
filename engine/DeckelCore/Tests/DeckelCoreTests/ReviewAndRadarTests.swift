import Foundation
import DeckelCore
import Testing

@Suite("Diff review and conflict radar on real-world repositories")
struct ReviewAndRadarTests {
    private struct Setup {
        let fixture: ShellFixture
        let repo: URL
        let coordinator: DeckelCoordinator
        let worktree: Worktree

        init(_ name: String, _ script: String) async throws {
            fixture = try ShellFixture(name)
            repo = fixture.base.appendingPathComponent("demo-repo")
            try ShellFixture.run(script, in: repo)
            coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
            worktree = try await coordinator.git.resolveWorktree(at: repo.path).worktree
        }

        func diffs(_ layer: DiffLayer) async throws -> [DiffFile] {
            try await coordinator.git.loadDiffFiles(for: worktree).filter { $0.layer == layer }
        }
    }

    /// Twenty numbered lines with edits to the first and last, which gives two separate hunks.
    private static let twoHunks = """
    git init -q -b main .
    for i in {1..20}; do printf "line $i\\r\\n"; done > win.txt; print -r -- z > z.txt; git add -A; git commit -q -m i
    sed -i '' -e 's/^line 1\\r/FIRST\\r/' -e 's/^line 20\\r/LAST\\r/' win.txt; print -r -- zz > z.txt
    """

    @Test("Windows line endings: every file and hunk is shown, and one hunk can be staged and reverted")
    func windowsLineEndings() async throws {
        let setup = try await Setup("crlf", Self.twoHunks.replacingOccurrences(of: "\\\\", with: "\\"))
        defer { setup.fixture.cleanup() }
        let files = try await setup.diffs(.working)
        #expect(files.map(\.path).sorted() == ["win.txt", "z.txt"])
        let file = try #require(files.first { $0.path == "win.txt" })
        try #require(file.hunks.count == 2)
        #expect(file.hunks[0].additions == 1 && file.hunks[0].deletions == 1)

        try await setup.coordinator.git.stageHunk(worktree: setup.worktree, file: file, hunk: file.hunks[0])
        let staged = try ShellFixture.run("git show :win.txt", in: setup.repo)
        #expect(staged.hasPrefix("FIRST\r\nline 2\r\n") && staged.hasSuffix("line 20\r\n"))

        let remaining = try #require(try await setup.diffs(.working).first { $0.path == "win.txt" })
        try #require(remaining.hunks.count == 1)
        _ = try await setup.coordinator.git.revertHunk(worktree: setup.worktree, file: remaining, hunk: remaining.hunks[0])
        let text = try ShellFixture.run("cat win.txt", in: setup.repo)
        #expect(text.hasPrefix("FIRST\r\n") && text.hasSuffix("line 20\r\n"))
    }

    static let names = ["café.txt", "日本語.md", "with space.txt", "quote\"d.txt", "tab\tname.txt", "back\\slash.txt", "back\\tslash.txt", "a b/c d.txt"]

    @Test("Unusual names are shown as they are and can be staged, unstaged and reverted", arguments: names)
    func unusualNames(_ name: String) async throws {
        let setup = try await Setup("names", ShellFixture.committed)
        defer { setup.fixture.cleanup() }
        let url = setup.repo.appendingPathComponent(name)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("one\n".utf8).write(to: url)
        try ShellFixture.run("git add -A; git commit -q -m names", in: setup.repo)
        try Data("two\n".utf8).write(to: url)

        let file = try #require(try await setup.diffs(.working).first)
        #expect(file.path == name)
        try await setup.coordinator.git.stageHunk(worktree: setup.worktree, file: file, hunk: try #require(file.hunks.first))
        let staged = try #require(try await setup.diffs(.staged).first)
        #expect(staged.path == name)
        try await setup.coordinator.git.unstageHunk(worktree: setup.worktree, file: staged, hunk: try #require(staged.hunks.first))
        try await setup.coordinator.git.stageFile(worktree: setup.worktree, path: file.path)
        try await setup.coordinator.git.unstageFile(worktree: setup.worktree, path: file.path)
        _ = try await setup.coordinator.git.revertFile(worktree: setup.worktree, file: file)
        #expect(try String(contentsOf: url, encoding: .utf8) == "one\n")
    }

    @Test("Personal Git diff settings do not break the review", arguments: [
        "diff.noprefix true", "diff.mnemonicPrefix true", "color.diff always", "diff.submodule log", "diff.interHunkContext 50",
    ])
    func personalDiffSettings(_ setting: String) async throws {
        let setup = try await Setup("config", ShellFixture.committed + "git config \(setting); print -r -- changed > src/code.swift")
        defer { setup.fixture.cleanup() }
        let file = try #require(try await setup.diffs(.working).first)
        #expect(file.path == "src/code.swift")
        try await setup.coordinator.git.stageHunk(worktree: setup.worktree, file: file, hunk: try #require(file.hunks.first))
        #expect(try ShellFixture.run("git show :src/code.swift", in: setup.repo) == "changed\n")
    }

    @Test("Text that is not UTF-8 can be staged and reverted by hunk without being altered")
    func legacyEncoding() async throws {
        let setup = try await Setup("latin1", "git init -q -b main .; printf 'caf\\351\\nb\\n' > l.txt; git add -A; git commit -q -m i; printf 'caf\\351 au lait\\nb\\n' > l.txt")
        defer { setup.fixture.cleanup() }
        let file = try #require(try await setup.diffs(.working).first)
        try await setup.coordinator.git.stageHunk(worktree: setup.worktree, file: file, hunk: try #require(file.hunks.first))
        #expect(try ShellFixture.run("git show :l.txt | xxd -p", in: setup.repo) == "636166e9206175206c6169740a620a\n")
    }

    @Test("A newly staged file can be reverted, and its content stays in the safety backup")
    func revertNewlyStagedFile() async throws {
        let setup = try await Setup("staged-new", ShellFixture.committed + "print -r -- fresh > fresh.txt; git add fresh.txt")
        defer { setup.fixture.cleanup() }
        let file = try #require(try await setup.diffs(.staged).first)
        let safety = try await setup.coordinator.git.revertFile(worktree: setup.worktree, file: file)
        #expect(try ShellFixture.run("git status --porcelain", in: setup.repo) == "")
        #expect(try ShellFixture.run("git show \(safety.commitOID):fresh.txt", in: setup.repo) == "fresh\n")
    }

    @Test("A staged rename can be unstaged by hunk and reverted")
    func stagedRename() async throws {
        let setup = try await Setup("rename", "git init -q -b main .; for i in {1..30}; do print -r -- \"line $i\"; done > old.txt; git add -A; git commit -q -m i; git mv old.txt new.txt; print -r -- extra >> new.txt; git add -A")
        defer { setup.fixture.cleanup() }
        let file = try #require(try await setup.diffs(.staged).first { $0.status == .renamed })
        try await setup.coordinator.git.unstageHunk(worktree: setup.worktree, file: file, hunk: try #require(file.hunks.first))
        #expect(try !ShellFixture.run("git show :new.txt", in: setup.repo).contains("extra"))
        let again = try #require(try await setup.diffs(.staged).first { $0.status == .renamed })
        _ = try await setup.coordinator.git.revertFile(worktree: setup.worktree, file: again)
        #expect(try ShellFixture.run("git status --porcelain; ls", in: setup.repo) == "old.txt\n")
    }

    @Test("A file edited after staging can be unstaged before the first commit")
    func unstageOnUnbornBranch() async throws {
        let setup = try await Setup("unborn", "git init -q -b main .; print -r -- one > a.txt; git add a.txt; print -r -- two > a.txt")
        defer { setup.fixture.cleanup() }
        try await setup.coordinator.git.unstageFile(worktree: setup.worktree, path: "a.txt")
        #expect(try ShellFixture.run("git ls-files; cat a.txt", in: setup.repo) == "two\n")
    }

    @Test("A submodule resolves to its own folder")
    func submoduleResolves() async throws {
        let setup = try await Setup("sub", "mkdir ../lib; (cd ../lib; git init -q -b main .; print -r -- l > lib.txt; git add -A; git commit -q -m l)\n" + ShellFixture.prelude + "\ngit -c protocol.file.allow=always submodule add -q ../lib vendor/lib; git add -A; git commit -q -m i; print -r -- dirty > vendor/lib/lib.txt")
        defer { setup.fixture.cleanup() }
        let path = setup.repo.appendingPathComponent("vendor/lib").path
        let sub = try await setup.coordinator.git.resolveWorktree(at: path).worktree
        #expect(sub.rootPath == path)
        let checkpoint = try await setup.coordinator.checkpoints.capture(worktree: sub, label: "sub")
        try ShellFixture.run("print -r -- agent > vendor/lib/lib.txt", in: setup.repo)
        _ = try await setup.coordinator.checkpoints.restore(worktree: sub, target: checkpoint)
        #expect(try ShellFixture.run("cat vendor/lib/lib.txt", in: setup.repo) == "dirty\n")
    }

    @Test("A repository whose Git folder is elsewhere resolves to its own folder")
    func separateGitDirectoryResolves() async throws {
        let setup = try await Setup("separate", "git init -q -b main --separate-git-dir ../elsewhere.git .; print -r -- a > a.txt")
        defer { setup.fixture.cleanup() }
        #expect(setup.worktree.rootPath == setup.repo.path)
    }

    static let conflicts: [(String, String, String, ConflictSeverity?)] = [
        ("same line", "print -r -- mine > a.txt", "print -r -- theirs > a.txt", .mergeConflict),
        ("rename against delete", "git mv a.txt moved.txt", "git rm -q a.txt", .mergeConflict),
        ("file against folder", "print -r -- f > thing", "mkdir thing; print -r -- f > thing/f", .mergeConflict),
        ("rename to two names", "git mv a.txt one.txt", "git mv a.txt two.txt", .mergeConflict),
        ("different files", "print -r -- mine > a.txt", "print -r -- theirs > b.txt", nil),
        ("same edit on both sides", "print -r -- same > a.txt", "print -r -- same > a.txt", .overlap),
    ]

    @Test("Radar finds real conflicts between uncommitted work in two worktrees", arguments: conflicts.indices)
    func radar(_ index: Int) async throws {
        let (name, mine, theirs, expected) = Self.conflicts[index]
        let setup = try await Setup("radar", ShellFixture.committed + "git worktree add -q -b side ../side; (cd ../side; \(theirs)); \(mine)")
        defer { setup.fixture.cleanup() }
        let workspaces = await setup.coordinator.git.discoverWorkspaces(watchedRoots: [setup.repo.path])
        let found = await setup.coordinator.git.computeConflictRadar(workspaces: workspaces)
        #expect(found.first?.severity == expected, "\(name)")
    }
}
