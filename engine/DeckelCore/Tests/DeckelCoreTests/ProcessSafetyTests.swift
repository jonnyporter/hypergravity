import Darwin
import Foundation
import DeckelCore
import Testing

/// Signals are only ever sent to processes these tests start themselves.
@Suite("Process safety")
struct ProcessSafetyTests {
    private func start(_ executable: String, _ arguments: [String], input: Pipe? = nil) throws -> Process {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        if let input { process.standardInput = input }
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        return process
    }

    private func row(for process: Process, executablePath: String, name: String = "sleep") throws -> ProcessRow {
        let key = try #require(ProcessDeckService.readLiveProcessKey(pid: process.processIdentifier))
        return ProcessRow(
            key: key, ppid: getpid(), pgid: key.pid, executablePath: executablePath, name: name, commandLine: name,
            cwd: nil, cpuPercent: 0, rssBytes: 0, elapsedSeconds: 0, toolLabel: name
        )
    }

    @Test("Reads process tables written with a decimal comma")
    func decimalComma() {
        let rows = ProcessDeckService.parsePSOutput("  812     1   812   501   3,5  20480    01:05 /usr/local/bin/node server.js\n")
        #expect(rows.first?.cpuPercent == 3.5)
    }

    @Test("A process that became another program since it was listed is not signaled")
    func changedExecutableIsRefused() async throws {
        let child = try start("/bin/sleep", ["30"])
        defer { child.terminate(); child.waitUntilExit() }
        let stale = try row(for: child, executablePath: "/usr/local/bin/node", name: "node")
        await #expect(throws: DeckelError.processIdentityMismatch(pid: child.processIdentifier)) {
            try await ProcessDeckService().gracefulStop(row: stale)
        }
        #expect(child.isRunning)
        try await ProcessDeckService().gracefulStop(row: row(for: child, executablePath: "/bin/sleep"))
        child.waitUntilExit()
        #expect(child.terminationReason == .uncaughtSignal)
    }

    @Test("A path that merely contains an agent or tool name is not labelled as one")
    func classificationUsesProgramNames() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("claude-notes-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent("raider-invite.txt")
        try Data("x".utf8).write(to: file)
        // Waits for its input, so it is gone as well when the test is cut off.
        let input = Pipe(), child = try start("/bin/cat", [file.path, "-"], input: input)
        defer { child.terminate(); child.waitUntilExit(); try? FileManager.default.removeItem(at: folder); withExtendedLifetime(input) {} }
        try await Task.sleep(for: .milliseconds(300))
        let rows = await ProcessDeckService().sample(workspaces: [])
        #expect(child.isRunning && rows.first { $0.key.pid == child.processIdentifier } == nil)
    }

    @Test("Agents and dev servers started through an interpreter are recognised")
    func classifiesInterpreterScripts() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("deckel-classify-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder.appendingPathComponent("node_modules/.bin"), withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        for (name, label, isAgent) in [("node_modules/.bin/vite", "vite", false), ("aider", "aider", true), ("claude", "claude", true), ("agy", "agy", true)] {
            let script = folder.appendingPathComponent(name)
            try Data("import time\ntime.sleep(30)\n".utf8).write(to: script)
            let child = try start("/usr/bin/python3", [script.path])
            defer { child.terminate(); child.waitUntilExit() }
            try await Task.sleep(for: .milliseconds(400))
            let row = await ProcessDeckService().sample(workspaces: []).first { $0.key.pid == child.processIdentifier }
            #expect(row?.toolLabel == label)
            #expect(row?.flags.contains(.agent) == isAgent)
        }
    }

    @Test("Installed apps are protected, developer tools inside them are not", arguments: [
        ("/Applications/Spotify.app/Contents/MacOS/Spotify", true),
        ("/Applications/Cursor.app/Contents/Frameworks/Cursor Helper (Renderer).app/Contents/MacOS/Cursor Helper (Renderer)", true),
        ("/Applications/OrbStack.app/Contents/Frameworks/OrbStack Helper.app/Contents/MacOS/OrbStack Helper", true),
        ("/Library/PrivilegedHelperTools/com.example.helper", true),
        ("/Library/Application Support/Adobe/ADS/Adobe Desktop Service.app/Contents/MacOS/Adobe Desktop Service", true),
        (NSHomeDirectory() + "/Library/Application Support/discord/Discord.app/Contents/MacOS/Discord", true),
        (NSHomeDirectory() + "/Library/Application Support/Claude/claude-code/2.1/claude.app/Contents/MacOS/claude", false),
        ("/sbin/launchd", true),
        ("/usr/sbin/cupsd", true),
        ("/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/swift-frontend", false),
        ("/Applications/Xcode.app/Contents/Developer/Library/Frameworks/Python3.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python", false),
        ("/opt/homebrew/Cellar/node/24.0.0/bin/node", false),
        ("/Users/me/app/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron", false),
        ("/bin/sleep", false),
    ])
    func installedAppsAreProtected(_ path: String, _ isProtected: Bool) {
        let reason = ProcessDeckService.evaluateProtection(
            pid: 99999, uid: 501, myUID: 501, ancestors: [], executablePath: path, name: (path as NSString).lastPathComponent, ports: []
        )
        #expect((reason != nil) == isProtected, "\(reason ?? "not protected")")
    }

    @Test("A finished process whose parent has not collected it yet counts as exited")
    func zombieCountsAsExited() async throws {
        var pid: pid_t = 0
        var arguments: [UnsafeMutablePointer<CChar>?] = [strdup("/bin/sleep"), strdup("30"), nil]
        defer { arguments.forEach { free($0) } }
        var attributes: posix_spawnattr_t?
        posix_spawnattr_init(&attributes)
        defer { posix_spawnattr_destroy(&attributes) }
        // Threads of the test runner block signals, and a child would inherit that.
        var none = sigset_t()
        sigemptyset(&none)
        posix_spawnattr_setsigmask(&attributes, &none)
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETSIGMASK))
        try #require(posix_spawn(&pid, "/bin/sleep", nil, &attributes, &arguments, nil) == 0)
        defer { var status: Int32 = 0; kill(pid, SIGKILL); waitpid(pid, &status, 0) }
        let key = try #require(ProcessDeckService.readLiveProcessKey(pid: pid))
        let row = ProcessRow(key: key, ppid: getpid(), pgid: getpgrp(), executablePath: "/bin/sleep", name: "sleep", commandLine: "sleep", cwd: nil, cpuPercent: 0, rssBytes: 0, elapsedSeconds: 0, toolLabel: "sleep")
        let service = ProcessDeckService()
        try await service.gracefulStop(row: row)
        let snapshots = await service.verifyTerminationAndPorts(row: row, intervalsMs: [200, 400])
        #expect(snapshots.last?.processExited == true)
    }
}
