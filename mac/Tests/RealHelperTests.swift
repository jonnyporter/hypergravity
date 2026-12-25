import XCTest

/// The supervisor with the real helper from server/, on a port, settings and database of its
/// own. Needs server/.venv, which `uv sync` makes.
@MainActor
final class RealHelperTests: XCTestCase {
    private var folder: URL!
    private var files: HelperFiles!
    private var port = 0
    private var supervisors: [HelperSupervisor] = []

    private nonisolated static let server = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appending(path: "server")

    override func setUp() async throws {
        let python = Self.server.appending(path: ".venv/bin/python")
        try XCTSkipUnless(FileManager.default.isExecutableFile(atPath: python.path), "server/.venv is missing")
        folder = FileManager.default.temporaryDirectory.appending(path: "hg-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        files = HelperFiles(
            settings: folder.appending(path: "config.json"),
            database: folder.appending(path: "helper.db"),
            log: folder.appending(path: "helper.log")
        )
        let start = Int.random(in: 20000...50000)
        let free = await HelperProbe().freePort(after: start)
        port = try XCTUnwrap(free)
    }

    override func tearDown() async throws {
        for supervisor in supervisors { await supervisor.stop() }
        supervisors = []
        if let folder { try? FileManager.default.removeItem(at: folder) }
    }

    private func launcher() -> BundledHelper {
        let folder = folder!
        let files = files!
        return BundledHelper(
            executable: Self.server.appending(path: ".venv/bin/python"),
            arguments: ["-B", "-m", "hypergravity_server.cli"],
            files: files,
            environment: {
                [
                    "HOME": folder.path,
                    "PATH": "/usr/bin:/bin",
                    "PYTHONPATH": Self.server.path,
                    "HYPERGRAVITY_CONFIG": files.settings.path,
                    "HYPERGRAVITY_DB": files.database.path,
                    "HYPERGRAVITY_HOST": "127.0.0.1",
                    "HYPERGRAVITY_LMS_BIN": "none",
                    "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9",
                    "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
                    "HYPERGRAVITY_DISABLE_MDNS": "1",
                ]
            }
        )
    }

    private func make() -> HelperSupervisor {
        var timing = HelperSupervisor.Timing()
        timing.pauses = [0.2]
        timing.watch = 0.3
        let supervisor = HelperSupervisor(files: files, launcher: launcher(), timing: timing)
        supervisors.append(supervisor)
        return supervisor
    }

    private func wait(for what: String, _ check: @escaping @MainActor () -> Bool) async throws {
        for _ in 0..<600 {
            if check() { return }
            try await Task.sleep(for: .milliseconds(50))
        }
        let log = (try? String(contentsOf: files.log, encoding: .utf8)) ?? ""
        XCTFail("Did not happen: \(what)\n\(log)")
    }

    func testStartCrashRestartAttachAndStop() async throws {
        let first = make()
        first.start(newPort: port)
        try await wait(for: "running") { first.running != nil }
        XCTAssertEqual(first.running?.owner, .app)

        // The app talks to it with what the settings file says.
        let settings = try XCTUnwrap(first.readSettings())
        XCTAssertEqual(settings.port, port)
        let client = APIClient(config: settings.connection(port: port))
        let status = try await client.fetchStatus()
        XCTAssertFalse(status.lmStudioOnline)

        // A second copy of the app uses the same helper and leaves it running.
        let second = make()
        second.start()
        try await wait(for: "attached") { second.running != nil }
        XCTAssertEqual(second.running?.owner, .other)
        await second.stop()
        XCTAssertTrue(HelperProbe.isListening(port))

        // Crash: it comes back on the same port, with the same settings.
        let pid = try XCTUnwrap(HelperLock.read(from: files.lock)).pid
        kill(pid, SIGKILL)
        try await wait(for: "another process") {
            guard let lock = HelperLock.read(from: self.files.lock) else { return false }
            return lock.pid != pid && first.running != nil
        }
        XCTAssertEqual(first.running?.port, port)
        XCTAssertEqual(first.readSettings(), settings)

        let last = try XCTUnwrap(HelperLock.read(from: files.lock)).pid
        await first.stop()
        XCTAssertNotEqual(kill(last, 0), 0)
        XCTAssertFalse(HelperProbe.isListening(port))
        let log = try String(contentsOf: files.log, encoding: .utf8)
        XCTAssertFalse(log.contains(settings.token))
    }
}
