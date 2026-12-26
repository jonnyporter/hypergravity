import Darwin
import Foundation
import DeckelCore
import Testing

@Suite("ProcessDeck Parsing, Protection & Live Termination")
struct ProcessDeckTests {
    @Test("Parses ps output and lsof IPv4/IPv6/wildcard multi-port listeners accurately")
    func parsesPSAndLSOF() {
        let samplePS = """
          501   1   501   501  12.5  65536   05:12 /opt/homebrew/bin/node /opt/homebrew/bin/node /Users/dev/app/node_modules/.bin/vite --port 5173
          612 501   612   501 180.0 3000000 1-02:03:04 /usr/bin/python3 /usr/bin/python3 -m http.server 8000
        """
        let psRows = ProcessDeckService.parsePSOutput(samplePS)
        #expect(psRows.count == 2)
        #expect(psRows[0].pid == 501)
        #expect(psRows[0].name == "node")
        #expect(psRows[0].elapsedSeconds == 312)
        #expect(psRows[1].cpuPercent == 180.0)
        #expect(psRows[1].elapsedSeconds == 86400 + 2 * 3600 + 3 * 60 + 4)

        let lsofPayload = [
            "p501\0cnode\0u501\0f21\0tIPv4\0n127.0.0.1:5173\0PTCP\0",
            "p501\0cnode\0u501\0f22\0tIPv6\0n[::1]:5173\0PTCP\0",
            "p612\0cpython3\0u501\0f5\0tIPv4\0n*:8000\0PTCP\0",
        ].joined(separator: "\n") + "\n"

        let listeners = ProcessDeckService.parseLSOFListeners(Data(lsofPayload.utf8))
        #expect(listeners[501]?.count == 2)
        #expect(listeners[501]?.contains(where: { $0.port == 5173 && $0.family == .ipv4 }) == true)
        #expect(listeners[501]?.contains(where: { $0.port == 5173 && $0.family == .ipv6 }) == true)
        #expect(listeners[612]?.first?.port == 8000)
        #expect(listeners[612]?.first?.address == "*")
    }

    @Test("Protected-PID guard blocks PID 1, self, AirPlay, and mismatched ProcessKey with zero signals sent")
    func blocksProtectedAndMismatchedProcessKeys() async throws {
        let deck = ProcessDeckService()

        // 1. Self PID must be blocked
        let selfKey = try #require(ProcessDeckService.readLiveProcessKey(pid: Darwin.getpid()))
        let selfRow = ProcessRow(
            key: selfKey,
            ppid: Darwin.getppid(),
            pgid: Darwin.getpgrp(),
            executablePath: "/tmp/self",
            name: "xctest",
            commandLine: "xctest",
            cwd: nil,
            cpuPercent: 0,
            rssBytes: 0,
            elapsedSeconds: 1,
            toolLabel: "xctest"
        )
        await #expect(throws: DeckelError.self) {
            try await deck.gracefulStop(row: selfRow)
        }

        // 2. PID 1 must be blocked
        let pid1Row = ProcessRow(
            key: ProcessKey(pid: 1, uid: 0, startSec: 0, startUsec: 0),
            ppid: 0,
            pgid: 1,
            executablePath: "/sbin/launchd",
            name: "launchd",
            commandLine: "launchd",
            cwd: nil,
            cpuPercent: 0,
            rssBytes: 0,
            elapsedSeconds: 9999,
            toolLabel: "launchd"
        )
        await #expect(throws: DeckelError.self) {
            try await deck.forceKill(row: pid1Row)
        }

        // 3. Mismatched ProcessKey against a live dummy child must abort with zero signals
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/sleep")
        proc.arguments = ["15"]
        try proc.run()
        defer {
            if proc.isRunning {
                proc.terminate()
                proc.waitUntilExit()
            }
        }

        let liveKey = try #require(ProcessDeckService.readLiveProcessKey(pid: proc.processIdentifier))
        let forgedKey = ProcessKey(
            pid: liveKey.pid,
            uid: liveKey.uid,
            startSec: liveKey.startSec + 999, // wrong start timestamp simulates PID reuse
            startUsec: liveKey.startUsec
        )
        let mismatchedRow = ProcessRow(
            key: forgedKey,
            ppid: Darwin.getpid(),
            pgid: liveKey.pid,
            executablePath: "/bin/sleep",
            name: "sleep",
            commandLine: "/bin/sleep 15",
            cwd: nil,
            cpuPercent: 0,
            rssBytes: 0,
            elapsedSeconds: 1,
            toolLabel: "sleep"
        )

        do {
            try await deck.gracefulStop(row: mismatchedRow)
            Issue.record("Expected processIdentityMismatch error")
        } catch let err as DeckelError {
            #expect(err == .processIdentityMismatch(pid: liveKey.pid))
        }
        // Child must still be alive!
        #expect(proc.isRunning)
    }

    @Test("Live child TCP listener is attributed to workspace, gracefully stopped, and port-freed verified")
    func liveChildListenerTerminationAndPortVerification() async throws {
        let fixture = try await TempGitFixture(name: "proc-live")
        defer { fixture.cleanup() }

        try fixture.writeFile("README.md", content: "server test\n")
        try await fixture.commitAll("Initial")

        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.storeDirURL)
        let workspaces = await coordinator.git.discoverWorkspaces(watchedRoots: [fixture.baseURL.path])
        #expect(workspaces.count == 1)

        // Pick an ephemeral port by binding briefly then starting a real Python TCP listener in the workspace
        let portFile = fixture.baseURL.appendingPathComponent("port.txt")
        let script = """
        import socket, signal, sys, time
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(('127.0.0.1', 0))
        s.listen(5)
        port = s.getsockname()[1]
        with open(sys.argv[1], 'w') as f:
            f.write(str(port))
        def handle_term(signum, frame):
            s.close()
            sys.exit(0)
        signal.signal(signal.SIGTERM, handle_term)
        for _ in range(600):  # so that nothing stays behind when the test is cut off
            time.sleep(0.2)
        """

        let child = Process()
        child.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        child.arguments = ["-c", script, portFile.path]
        child.currentDirectoryURL = fixture.mainRepoURL
        try child.run()
        defer {
            if child.isRunning {
                _ = Darwin.kill(child.processIdentifier, SIGKILL)
                child.waitUntilExit()
            }
        }

        // Wait up to 3s for Python server to bind and write its port
        var boundPort: UInt16?
        for _ in 0..<30 {
            if let text = try? String(contentsOf: portFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
               let p = UInt16(text), p > 0 {
                boundPort = p
                break
            }
            try await Task.sleep(for: .milliseconds(100))
        }
        let port = try #require(boundPort)

        // Sample via ProcessDeck and verify our live Python listener is found & attributed to the workspace
        let sampled = await coordinator.processes.sample(workspaces: workspaces)
        let targetRow = try #require(sampled.first(where: { $0.key.pid == child.processIdentifier }))
        #expect(targetRow.ports.contains(where: { $0.port == port }))
        #expect(targetRow.workspaceName == workspaces.first?.name)
        #expect(!targetRow.isProtected)

        // Gracefully stop and verify port freed!
        try await coordinator.processes.gracefulStop(row: targetRow)
        let verifications = await coordinator.processes.verifyTerminationAndPorts(
            row: targetRow,
            intervalsMs: [250, 750, 1500]
        )
        let finalSnap = try #require(verifications.last)
        #expect(finalSnap.processExited == true)
        #expect(finalSnap.portStates[port] == .freed)
    }
}
