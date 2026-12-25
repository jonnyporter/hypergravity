import CryptoKit
import Darwin
import Foundation
import DeckelCore
import Testing

/// One row of the checkpoint and restore matrix.
///
/// `setup` builds the repository state to protect, `mutate` is what an agent does afterwards.
/// A full restore must bring back exactly the state after `setup`, and undoing that restore must
/// bring back exactly the state after `mutate`.
struct MatrixCase: Sendable, CustomTestStringConvertible {
    let name: String
    let setup: String
    let mutate: String
    /// Folder (relative to the fixture root) that holds the worktree under test.
    var worktree = "demo-repo"
    /// False when Git state outside the files moved, so the staged area cannot be put back safely.
    var expectsIndex = true
    /// Folder that belongs to another repository or worktree. A restore must not touch it at all.
    var foreignFolder: String?
    var testDescription: String { name }
}

/// Exact picture of a worktree: every file on disk (ignored ones included) and every index entry.
struct WorktreeState: Equatable {
    var files: [String: String] = [:]
    var index: [String] = []

    static func capture(_ root: URL) throws -> WorktreeState {
        var state = WorktreeState()
        try state.walk(root, prefix: "")
        state.index = try ShellFixture.run("git ls-files -s -z", in: root)
            .split(separator: "\0").map(String.init).sorted()
        return state
    }

    private mutating func walk(_ dir: URL, prefix: String) throws {
        for name in try FileManager.default.contentsOfDirectory(atPath: dir.path) where name != ".git" {
            let url = dir.appendingPathComponent(name)
            let rel = prefix + name
            var info = stat()
            guard lstat(url.path, &info) == 0 else { continue }
            let mode = String(info.st_mode & 0o7777, radix: 8)
            switch info.st_mode & S_IFMT {
            case S_IFLNK:
                files[rel] = "link \(try FileManager.default.destinationOfSymbolicLink(atPath: url.path))"
            case S_IFDIR:
                let before = files.count
                try walk(url, prefix: rel + "/")
                if files.count == before { files[rel + "/"] = "empty directory" }
            default:
                let digest = SHA256.hash(data: try Data(contentsOf: url)).prefix(6)
                files[rel] = "file \(mode) \(info.st_size) \(digest.map { String(format: "%02x", $0) }.joined())"
            }
        }
    }

    func differences(from expected: WorktreeState, includeIndex: Bool) -> [String] {
        var result: [String] = []
        for key in Set(files.keys).union(expected.files.keys).sorted() where files[key] != expected.files[key] {
            result.append("\(key): expected \(expected.files[key] ?? "nothing"), found \(files[key] ?? "nothing")")
        }
        if includeIndex && index != expected.index {
            result.append("index: expected \(expected.index), found \(index)")
        }
        return result
    }
}

/// A throwaway repository driven by shell scripts, isolated from the user's Git configuration.
final class ShellFixture: Sendable {
    let base: URL
    let store: URL

    init(_ name: String) throws {
        let slug = name.map { $0.isLetter || $0.isNumber ? $0 : "-" }.prefix(24)
        base = FileManager.default.temporaryDirectory
            .resolvingSymlinksInPath()
            .appendingPathComponent("deckel-matrix-\(String(slug))-\(UUID().uuidString.prefix(8))", isDirectory: true)
        store = base.appendingPathComponent("store", isDirectory: true)
        try FileManager.default.createDirectory(at: base.appendingPathComponent("demo-repo"), withIntermediateDirectories: true)
    }

    func cleanup() {
        _ = try? Self.run("chmod -R u+w . 2>/dev/null; true", in: base)
        try? FileManager.default.removeItem(at: base)
    }

    @discardableResult
    static func run(_ script: String, in dir: URL) throws -> String {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/zsh")
        process.arguments = ["-f", "-e", "-c", script]
        process.currentDirectoryURL = dir
        var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("GIT_") }
        env["GIT_CONFIG_GLOBAL"] = "/dev/null"
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["LC_ALL"] = "en_US.UTF-8"
        for role in ["AUTHOR", "COMMITTER"] {
            env["GIT_\(role)_NAME"] = "Test"
            env["GIT_\(role)_EMAIL"] = "test@oovra.local"
        }
        process.environment = env
        let out = Pipe()
        process.standardOutput = out
        process.standardError = FileHandle.nullDevice
        try process.run()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            throw DeckelError.commandFailed(executable: script, exitCode: process.terminationStatus, stderr: "fixture script failed")
        }
        return String(decoding: data, as: UTF8.self)
    }

    static let prelude = """
    git init -q -b main .
    print -r -- 'a v1' > a.txt; print -r -- 'b v1' > b.txt; mkdir -p src; print -r -- 'code v1' > src/code.swift
    """
    static let committed = prelude + "\ngit add -A; git commit -q -m initial\n"
}

@Suite("Checkpoint and restore matrix")
struct CheckpointMatrixTests {
    static let agentEdits = """
    print -r -- 'agent rewrote a' > a.txt; rm -f b.txt; print -r -- 'agent file' > new.txt
    mkdir -p agent/deep; print -r -- x > agent/deep/x.txt
    """

    static let cases: [MatrixCase] = [
        MatrixCase(name: "dirty tree", setup: ShellFixture.committed + "print -r -- 'a dirty' > a.txt; print -r -- notes > notes.txt", mutate: agentEdits),
        MatrixCase(name: "staged plus unstaged edits to one file",
                   setup: ShellFixture.committed + "print -r -- 'a staged' > a.txt; git add a.txt; print -r -- 'a unstaged' >> a.txt",
                   mutate: "git add -A; print -r -- 'agent' > a.txt; git add a.txt"),
        MatrixCase(name: "untracked and ignored files",
                   setup: ShellFixture.committed + "print -r -- '*.log' > .gitignore; print -r -- keep > run.log; print -r -- draft > draft.md",
                   mutate: "rm draft.md; print -r -- agent > other.md"),
        MatrixCase(name: "staged and unstaged deletions",
                   setup: ShellFixture.committed + "git rm -q a.txt; rm b.txt",
                   mutate: "print -r -- back > a.txt; print -r -- back > b.txt; git add -A"),
        MatrixCase(name: "staged rename",
                   setup: ShellFixture.committed + "git mv a.txt renamed.txt",
                   mutate: "git mv renamed.txt again.txt; print -r -- more >> again.txt"),
        MatrixCase(name: "exec bit",
                   setup: ShellFixture.committed + "print -r -- '#!/bin/sh' > run.sh; chmod 755 run.sh; chmod 755 a.txt; git add run.sh",
                   mutate: "chmod 644 run.sh a.txt; print -r -- '# edited' >> run.sh; chmod 755 b.txt"),
        MatrixCase(name: "symlinks",
                   setup: ShellFixture.committed + "ln -s a.txt link; ln -s src dirlink; ln -s missing dangling; ln -s b.txt swap",
                   mutate: "rm link dirlink dangling swap; print -r -- plain > link; mkdir dirlink; print -r -- f > dirlink/f; ln -s a.txt swap; ln -s nowhere fresh; rm b.txt; ln -s a.txt b.txt"),
        MatrixCase(name: "submodule with its own edits",
                   setup: "mkdir ../lib; (cd ../lib; git init -q -b main .; print -r -- lib > lib.txt; git add -A; git commit -q -m lib; print -r -- lib2 > lib.txt; git commit -qam lib2)\n"
                       + ShellFixture.prelude + "\ngit -c protocol.file.allow=always submodule add -q ../lib vendor/lib; git add -A; git commit -q -m initial; print -r -- 'my submodule work' > vendor/lib/work.txt",
                   mutate: "print -r -- agent > a.txt; (cd vendor/lib; git add -A; git commit -q -m 'agent commit in submodule')"),
        MatrixCase(name: "nested repository",
                   setup: ShellFixture.committed + "mkdir tool; (cd tool; git init -q .; print -r -- t > t.txt; git add -A; git commit -q -m t; print -r -- wip > wip.txt)",
                   mutate: "print -r -- agent > a.txt; (cd tool; git add -A; git commit -q -m more)"),
        MatrixCase(name: "nested repository without commits",
                   setup: ShellFixture.committed + "mkdir scratch; (cd scratch; git init -q .; print -r -- s > s.txt); print -r -- 'a dirty' > a.txt",
                   mutate: "print -r -- agent > a.txt"),
        MatrixCase(name: "linked worktree inside the repository created later",
                   setup: ShellFixture.committed + "print -r -- 'a dirty' > a.txt",
                   mutate: "git worktree add -q -b side .claude/worktrees/side; print -r -- 'side work' > .claude/worktrees/side/side.txt; print -r -- agent > a.txt",
                   foreignFolder: ".claude/"),
        MatrixCase(name: "linked worktree",
                   setup: "cd ../demo-repo\n" + ShellFixture.committed + "git worktree add -q -b feature ../feature; cd ../feature; print -r -- 'a staged' > a.txt; git add a.txt; print -r -- wip > wip.txt",
                   mutate: "cd ../feature; \(agentEdits)", worktree: "feature"),
        MatrixCase(name: "unborn branch",
                   setup: ShellFixture.prelude + "\ngit add a.txt; print -r -- 'a more' >> a.txt",
                   mutate: "git add -A; \(agentEdits)"),
        MatrixCase(name: "detached HEAD",
                   setup: ShellFixture.committed + "git checkout -q --detach; print -r -- 'a staged' > a.txt; git add a.txt",
                   mutate: agentEdits),
        MatrixCase(name: "CRLF with autocrlf",
                   setup: "git init -q -b main .; git config core.autocrlf input; printf 'one\\r\\ntwo\\r\\n' > win.txt; printf 'one\\ntwo\\r\\nthree\\n' > mixed.txt; print -r -- a > a.txt; git add -A; git commit -q -m i; printf 'three\\r\\n' >> win.txt",
                   mutate: "print -r -- agent > win.txt; rm mixed.txt"),
        MatrixCase(name: "CRLF with gitattributes",
                   setup: "git init -q -b main .; print -r -- '* text=auto' > .gitattributes; printf 'one\\r\\ntwo\\r\\n' > win.txt; print -r -- a > a.txt; git add -A; git commit -q -m i",
                   mutate: "print -r -- agent > win.txt; print -r -- agent > a.txt"),
        MatrixCase(name: "CRLF without conversion",
                   setup: "git init -q -b main .; printf 'one\\r\\ntwo\\r\\n' > win.txt; git add -A; git commit -q -m i; printf 'three\\r\\n' >> win.txt",
                   mutate: "printf 'one\\ntwo\\n' > win.txt"),
        MatrixCase(name: "lossy clean filter",
                   setup: "git init -q -b main .; git config filter.up.clean 'tr a-z A-Z'; git config filter.up.smudge cat; print -r -- '*.up filter=up' > .gitattributes; print -r -- 'lower case' > f.up; git add -A; git commit -q -m i",
                   mutate: "print -r -- agent > f.up"),
        MatrixCase(name: "unusual filenames",
                   setup: ShellFixture.committed + "for n in 'café.txt' $'cafe\\u0301-nfd.txt' '日本語.md' '🚀 launch.txt' 'with space.txt' '-dash.txt' 'quote\"d.txt' $'tab\\tname.txt' $'new\\nline.txt' 'back\\slash.txt' '*glob?.txt' ':(top)magic.txt'; do print -r -- \"$n\" > \"./$n\"; done",
                   mutate: "rm -f ./*.txt ./*.md; print -r -- agent > '新しい.txt'"),
        MatrixCase(name: "large binary",
                   setup: ShellFixture.committed + "head -c 30000000 /dev/urandom > big.bin; head -c 3000000 /dev/urandom > ok.bin; git add ok.bin",
                   mutate: "head -c 1000 /dev/urandom > big.bin; rm ok.bin"),
        MatrixCase(name: "merge in progress",
                   setup: ShellFixture.committed + "git checkout -q -b other; print -r -- theirs > a.txt; print -r -- clean > merged.txt; git add -A; git commit -q -m theirs; git checkout -q main; print -r -- ours > a.txt; git commit -qam ours; git merge other >/dev/null 2>&1 || true; print -r -- 'half resolved' >> a.txt",
                   mutate: "print -r -- 'agent resolved' > a.txt; git add -A"),
        MatrixCase(name: "merge aborted after the checkpoint",
                   setup: ShellFixture.committed + "git checkout -q -b other; print -r -- theirs > a.txt; git commit -qam theirs; git checkout -q main; print -r -- ours > a.txt; git commit -qam ours; git merge other >/dev/null 2>&1 || true; print -r -- 'half resolved' >> a.txt",
                   mutate: "git merge --abort", expectsIndex: false),
        MatrixCase(name: "merge started after the checkpoint",
                   setup: ShellFixture.committed + "git checkout -q -b other; print -r -- theirs > a.txt; git commit -qam theirs; git checkout -q main; print -r -- ours > a.txt; git commit -qam ours; print -r -- wip > wip.txt",
                   mutate: "git merge other >/dev/null 2>&1 || true", expectsIndex: false),
        MatrixCase(name: "rebase in progress",
                   setup: ShellFixture.committed + "git checkout -q -b topic; print -r -- topic > a.txt; git commit -qam topic; git checkout -q main; print -r -- base > a.txt; git commit -qam base; git checkout -q topic; git rebase main >/dev/null 2>&1 || true; print -r -- 'half resolved' >> a.txt",
                   mutate: "print -r -- 'agent resolved' > a.txt; git add -A"),
        MatrixCase(name: "file replaced by a folder",
                   setup: ShellFixture.committed + "print -r -- 'a dirty' > a.txt",
                   mutate: "rm a.txt; mkdir a.txt; print -r -- inner > a.txt/inner.txt; print -r -- agent > b.txt"),
        MatrixCase(name: "folder replaced by a file",
                   setup: ShellFixture.committed + "print -r -- more > src/more.swift",
                   mutate: "rm -r src; print -r -- flat > src"),
        MatrixCase(name: "case-only rename",
                   setup: ShellFixture.committed + "print -r -- readme > Readme.md; git add Readme.md; git commit -q -m readme",
                   mutate: "git mv Readme.md README.md; print -r -- agent >> README.md"),
        MatrixCase(name: "intent to add",
                   setup: ShellFixture.committed + "print -r -- planned > planned.txt; git add -N planned.txt",
                   mutate: "git add -A; print -r -- agent > planned.txt"),
        MatrixCase(name: "split index",
                   setup: ShellFixture.committed + "git update-index --split-index; print -r -- 'a staged' > a.txt; git add a.txt; print -r -- more >> a.txt",
                   mutate: "git add -A; git update-index --no-split-index; rm -f .git/sharedindex.*; print -r -- agent > a.txt"),
        MatrixCase(name: "index format version 4",
                   setup: ShellFixture.committed + "git update-index --index-version 4; print -r -- 'a staged' > a.txt; git add a.txt; print -r -- more >> a.txt",
                   mutate: "git add -A; print -r -- agent > a.txt"),
        MatrixCase(name: "skip-worktree file with local edits",
                   setup: ShellFixture.committed + "git update-index --skip-worktree a.txt; print -r -- 'local tweak' > a.txt",
                   mutate: "print -r -- agent > a.txt"),
        MatrixCase(name: "ignored files inside a folder replaced by a file",
                   setup: ShellFixture.committed + "print -r -- '*.log' > .gitignore; git add -A; git commit -q -m ignore; print -r -- plain > data",
                   mutate: "rm data; mkdir data; print -r -- tracked > data/t.txt; print -r -- 'only copy' > data/run.log"),
        MatrixCase(name: "assume-unchanged file",
                   setup: ShellFixture.committed + "git update-index --assume-unchanged a.txt; print -r -- 'local tweak' > a.txt",
                   mutate: "print -r -- agent > a.txt"),
        MatrixCase(name: "agent committed after the checkpoint",
                   setup: ShellFixture.committed + "print -r -- 'a staged' > a.txt; git add a.txt; print -r -- wip > wip.txt",
                   mutate: "\(agentEdits); git add -A; git commit -q -m 'agent commit'", expectsIndex: false),
        MatrixCase(name: "private and read-only files",
                   setup: ShellFixture.committed + "print -r -- key > id_key; chmod 600 id_key; print -r -- fixed > fixed.txt; chmod 444 fixed.txt",
                   mutate: "rm -f id_key fixed.txt"),
        MatrixCase(name: "sparse checkout",
                   setup: ShellFixture.prelude + "\nmkdir docs; print -r -- d > docs/d.md; git add -A; git commit -q -m i; git sparse-checkout set src 2>/dev/null; print -r -- 'code dirty' > src/code.swift",
                   mutate: "print -r -- agent > src/code.swift; print -r -- n > src/new.swift"),
        MatrixCase(name: "ignored file where a tracked one was",
                   setup: ShellFixture.committed + "print -r -- 'config v1' > local.cfg",
                   mutate: "print -r -- 'local.cfg' > .gitignore; print -r -- 'secret written while ignored' > local.cfg"),
    ]

    @Test("Restore brings back the exact state and undo brings back the exact state before it", arguments: cases)
    func exactRoundTrip(_ item: MatrixCase) async throws {
        let fixture = try ShellFixture(item.name)
        defer { fixture.cleanup() }
        let startDir = fixture.base.appendingPathComponent("demo-repo")
        try ShellFixture.run(item.setup, in: startDir)
        let root = fixture.base.appendingPathComponent(item.worktree)

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        let worktree = try await coordinator.git.resolveWorktree(at: root.path).worktree
        #expect(worktree.rootPath == root.path)

        let protected = try WorktreeState.capture(root)
        let checkpoint = try await coordinator.checkpoints.capture(worktree: worktree, trigger: .manual, label: "matrix")
        #expect(try WorktreeState.capture(root).differences(from: protected, includeIndex: true) == [], "capture changed the worktree")

        try ShellFixture.run(item.mutate, in: startDir)
        let mutated = try WorktreeState.capture(root)

        let result = try await coordinator.checkpoints.restore(worktree: worktree, target: checkpoint)
        #expect(result.verified)
        let restored = try WorktreeState.capture(root)
        var expected = protected
        if let folder = item.foreignFolder {
            expected.files.merge(mutated.files.filter { $0.key.hasPrefix(folder) }) { $1 }
        }
        #expect(restored.differences(from: expected, includeIndex: item.expectsIndex) == [], "restore")

        let undo = try await coordinator.checkpoints.restore(worktree: worktree, target: result.safetyCheckpoint)
        #expect(undo.verified)
        #expect(try WorktreeState.capture(root).differences(from: mutated, includeIndex: true) == [], "undo")
    }
}
