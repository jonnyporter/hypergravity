@testable import CommandRunner
import Foundation
import DeckelCore
import os
import Testing

@Suite("Command runner and gates")
struct RunnerAndGateTests {
    private func setup(_ name: String, _ script: String) async throws -> (ShellFixture, URL, DeckelCoordinator, Worktree) {
        let fixture = try ShellFixture(name)
        let repo = fixture.base.appendingPathComponent("demo-repo")
        try ShellFixture.run(ShellFixture.committed + script, in: repo)
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        return (fixture, repo, coordinator, try await coordinator.git.resolveWorktree(at: repo.path).worktree)
    }

    private func shell(_ worktree: Worktree, _ command: String, timeout: Int = 30) -> GateSpec {
        GateSpec(workspacePath: worktree.commonDir, name: "Check", executable: "/bin/sh", arguments: ["-c", command], timeoutSeconds: timeout)
    }

    @Test("A command that leaves a background process behind still finishes", .timeLimit(.minutes(1)))
    func backgroundChildDoesNotHang() async throws {
        let started = Date()
        let result = try await CommandRunner.shared.run(executable: "/bin/sh", arguments: ["-c", "sleep 20 & echo done"], timeoutSeconds: 30)
        #expect(result.stdoutString == "done\n")
        #expect(result.succeeded)
        #expect(Date().timeIntervalSince(started) < 8)
    }

    @Test("Hundreds of commands at once do not block each other", .timeLimit(.minutes(1)))
    func manyCommandsAtOnce() async throws {
        let total = try await withThrowingTaskGroup(of: Int.self) { group in
            for _ in 0..<300 {
                group.addTask {
                    try await CommandRunner.shared.run(executable: "/bin/cat", arguments: [], stdinData: Data(count: 100_000)).stdout.count
                }
            }
            return try await group.reduce(0, +)
        }
        #expect(total == 30_000_000)
    }

    @Test("Signals work normally inside a command, as in a terminal")
    func signalsAreNotBlocked() async throws {
        let result = try await CommandRunner.shared.run(executable: "/bin/sh", arguments: ["-c", "sleep 5 & kill -TERM $!; wait $!; echo $?"])
        #expect(result.stdoutString == "143\n")
        #expect(result.durationSeconds < 3)
    }

    @Test("A command that ignores its input does not end the app")
    func unreadInputIsHarmless() async throws {
        let result = try await CommandRunner.shared.run(executable: "/usr/bin/true", arguments: [], stdinData: Data(count: 4_000_000))
        #expect(result.succeeded)
    }

    @Test("The end of a very long log is kept")
    func longLogKeepsItsEnd() async throws {
        let (fixture, _, coordinator, worktree) = try await setup("long-log", "")
        defer { fixture.cleanup() }
        let run = try await coordinator.gates.runGate(spec: shell(worktree, "head -c 9000000 /dev/zero | tr '\\0' x; echo; echo 'error: the reason'; exit 1", timeout: 300), worktree: worktree)
        #expect(run.status == .failed)
        #expect(run.logExcerpt.hasSuffix("error: the reason\n"))
    }

    @Test("Git started from a hook is not redirected to the hook's repository")
    func hookEnvironmentIsDropped() {
        let env = CommandRunner.shared.safeGitEnvironment(
            base: ["GIT_DIR": "/elsewhere/.git", "GIT_INDEX_FILE": "/elsewhere/index", "GIT_WORK_TREE": "/elsewhere", "GIT_PREFIX": "x/", "HOME": "/h"],
            extra: ["GIT_INDEX_FILE": "/private/index"]
        )
        #expect(env["GIT_DIR"] == nil && env["GIT_WORK_TREE"] == nil && env["GIT_PREFIX"] == nil)
        #expect(env["GIT_INDEX_FILE"] == "/private/index")
        #expect(env["HOME"] == "/h")
    }

    @Test("A gate that was found in the project runs")
    func foundGateRuns() async throws {
        let (fixture, _, coordinator, worktree) = try await setup("found", "print -l 'test:' '\\techo fine' > Makefile")
        defer { fixture.cleanup() }
        let spec = try #require(await coordinator.gates.suggestedGates(for: worktree).first)
        let run = try await coordinator.gates.runGate(spec: spec, worktree: worktree)
        #expect(run.status == .passed, "\(run.logExcerpt)")
    }

    @Test("Installed npm packages are available to a gate and stay untouched")
    func dependenciesAreAvailable() async throws {
        let (fixture, repo, coordinator, worktree) = try await setup("npm", """
        print -r -- node_modules > .gitignore
        for dir in . packages/web; do
          mkdir -p $dir/node_modules/tool; print -r -- '{}' > $dir/package.json; print -r -- installed > $dir/node_modules/tool/index.js
        done
        ln -s ../packages/web node_modules/web
        """)
        defer { fixture.cleanup() }
        let spec = shell(worktree, "cat node_modules/tool/index.js packages/web/node_modules/tool/index.js node_modules/web/package.json && echo hacked > node_modules/tool/index.js")
        let run = try await coordinator.gates.runGate(spec: spec, worktree: worktree)
        #expect(run.status == .passed, "\(run.logExcerpt)")
        #expect(try ShellFixture.run("cat node_modules/tool/index.js", in: repo) == "installed\n")
    }

    @Test("Submodule files are available to a gate")
    func submodulesAreAvailable() async throws {
        let (fixture, _, coordinator, worktree) = try await setup("gate-sub", "mkdir ../lib; (cd ../lib; git init -q -b main .; print -r -- lib > lib.txt; git add -A; git commit -q -m l); git -c protocol.file.allow=always submodule add -q ../lib vendor/lib; git commit -q -m sub")
        defer { fixture.cleanup() }
        let run = try await coordinator.gates.runGate(spec: shell(worktree, "cat vendor/lib/lib.txt"), worktree: worktree)
        #expect(run.status == .passed, "\(run.logExcerpt)")
    }

    @Test("A gate started from a hook cannot reach the live repository through the environment")
    func gateEnvironmentIsIsolated() async throws {
        setenv("GIT_NAMESPACE", "deckel-test-marker", 1)
        defer { unsetenv("GIT_NAMESPACE") }
        let (fixture, _, coordinator, worktree) = try await setup("gate-env", "")
        defer { fixture.cleanup() }
        let run = try await coordinator.gates.runGate(spec: shell(worktree, "test -z \"$GIT_NAMESPACE\""), worktree: worktree)
        #expect(run.status == .passed)
    }

    @Test("A cancelled gate is reported as cancelled, not failed", .timeLimit(.minutes(1)))
    func cancelledGate() async throws {
        let (fixture, _, coordinator, worktree) = try await setup("cancel", "")
        defer { fixture.cleanup() }
        let spec = shell(worktree, "echo started; sleep 30")
        let task = Task { try await coordinator.gates.runGate(spec: spec, worktree: worktree) }
        try await Task.sleep(for: .seconds(2))
        task.cancel()
        let run = try await task.value
        #expect(run.status == .cancelled)
    }

    @Test("Several Deckel processes can write to the store at the same time")
    func storeHandlesConcurrentWriters() async throws {
        let fixture = try ShellFixture("busy")
        defer { fixture.cleanup() }
        let folder = fixture.store
        try await withThrowingTaskGroup(of: Void.self) { group in
            for _ in 0..<12 {
                group.addTask {
                    let store = try LocalStore(baseDirectoryURL: folder)
                    for _ in 0..<10 {
                        try await store.recordRestoreJournal(txnID: UUID(), worktreeID: "w", targetCheckpointID: UUID(), safetyCheckpointID: UUID(), state: "s", detail: "d")
                    }
                }
            }
            try await group.waitForAll()
        }
    }

    @Test("UTF-8 stream decoder preserves multi-byte scalars across arbitrary chunk boundaries")
    func utf8StreamDecoderPreservesMultibyte() {
        let sample = "ASCII café € 日本語 😀🚀 tail"
        let bytes = Array(sample.utf8)
        for chunkSize in 1...5 {
            var decoder = UTF8StreamDecoder()
            var decoded = ""
            var offset = 0
            while offset < bytes.count {
                let end = min(offset + chunkSize, bytes.count)
                decoded += decoder.decode(bytes[offset..<end])
                offset = end
            }
            decoded += decoder.flush()
            #expect(decoded == sample, "Failed with chunkSize \(chunkSize)")
        }
        // Truncated trailing sequence flushes as replacement character at EOF.
        var truncated = UTF8StreamDecoder()
        #expect(truncated.decode(ArraySlice([0x61, 0xF0, 0x9F])) == "a")
        #expect(truncated.flush() == "\u{FFFD}")
    }

    @Test("Streaming command output preserves UTF-8 across the 64 KiB read boundary", .timeLimit(.minutes(1)))
    func streamingOutputPreservesUTF8Across64KiB() async throws {
        let collected = OSAllocatedUnfairLock(initialState: "")
        let script = "import sys; data = (b'a' * 65534) + '😀é中'.encode('utf-8') + (b'b' * 64); sys.stdout.buffer.write(data); sys.stdout.buffer.flush()"
        let result = try await CommandRunner.shared.run(
            executable: "/usr/bin/python3",
            arguments: ["-c", script],
            onOutput: { chunk in
                collected.withLock { $0 += chunk }
            }
        )
        #expect(result.succeeded)
        let streamed = collected.withLock { $0 }
        #expect(!streamed.contains("\u{FFFD}"))
        #expect(streamed == result.stdoutString)
    }

    @Test("DiffParser decodes valid UTF-8 and falls back cleanly for invalid bytes")
    func diffParserTextHandlesUTF8AndLegacyBytes() {
        #expect(DiffParser.text(Array("café 😀".utf8)) == "café 😀")
        let legacy: [UInt8] = [0x63, 0x61, 0x66, 0xE9] // Latin-1 "café"
        #expect(DiffParser.text(legacy) == "caf\u{00E9}")
    }
}
