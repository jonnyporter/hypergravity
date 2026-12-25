import Foundation
import DeckelCore
import Testing

@Suite("GateRunner Isolated Execution & Staleness")
struct GateRunnerTests {
    @Test("Executes Pass, Fail, Timeout with child cleanup, and marks Passed run Stale when workspace changes")
    func gatePassFailTimeoutAndStale() async throws {
        let fixture = try await TempGitFixture(name: "gates")
        defer { fixture.cleanup() }

        try fixture.writeFile("marker.txt", content: "ok-v1\n")
        try await fixture.commitAll("Initial")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let wt = try #require(await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path]).first?.worktrees.first)

        // 1. Passing gate running inside disposable materialized folder
        let passSpec = GateSpec(
            workspacePath: wt.commonDir,
            name: "Marker Check",
            executable: "/bin/sh",
            arguments: ["-c", "grep -q 'ok-v1' marker.txt && echo GATE_OK"],
            timeoutSeconds: 10
        )
        let passRun = try await coordinator.gates.runGate(spec: passSpec, worktree: wt)
        #expect(passRun.status == .passed)
        #expect(passRun.exitCode == 0)
        #expect(passRun.logExcerpt.contains("GATE_OK"))

        // Verify still fresh before edits
        let freshEval = await coordinator.gates.evaluateStaleness(runs: [passRun], worktree: wt)
        #expect(freshEval.first?.status == .passed)

        // 2. Failing gate
        let failSpec = GateSpec(
            workspacePath: wt.commonDir,
            name: "Failing Gate",
            executable: "/bin/sh",
            arguments: ["-c", "echo FAIL_REASON >&2; exit 2"],
            timeoutSeconds: 10
        )
        let failRun = try await coordinator.gates.runGate(spec: failSpec, worktree: wt)
        #expect(failRun.status == .failed)
        #expect(failRun.exitCode == 2)
        #expect(failRun.logExcerpt.contains("FAIL_REASON"))

        // 3. Timeout gate with child process group cleanup
        let timeoutSpec = GateSpec(
            workspacePath: wt.commonDir,
            name: "Timeout Gate",
            executable: "/bin/sh",
            arguments: ["-c", "sleep 20"],
            timeoutSeconds: 1
        )
        let start = Date()
        let timeoutRun = try await coordinator.gates.runGate(spec: timeoutSpec, worktree: wt)
        let elapsed = Date().timeIntervalSince(start)
        #expect(timeoutRun.status == .timedOut)
        #expect(elapsed < 8.0)

        // 4. Mutate live file -> earlier Passed gate run must become Stale!
        try fixture.writeFile("marker.txt", content: "ok-v2-modified\n")
        let staleEval = await coordinator.gates.evaluateStaleness(runs: [passRun], worktree: wt)
        #expect(staleEval.first?.status == .stale)
    }
}
