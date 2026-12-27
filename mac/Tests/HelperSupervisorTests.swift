import XCTest

/// The supervisor against made-up helpers and ports, so that waiting takes no time.
@MainActor
final class HelperSupervisorTests: XCTestCase {
    private var folder: URL!
    private var files: HelperFiles!
    private let ports = FakePorts()
    private let launcher = FakeLauncher()

    private let quick = HelperSupervisor.Timing(
        pauses: [0.01, 0.02, 0.03], goodRun: 60, startLimit: 0.4, poll: 0.005, watch: 0.01
    )

    override func setUp() async throws {
        folder = FileManager.default.temporaryDirectory.appending(path: "hg-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        files = HelperFiles(
            settings: folder.appending(path: "config.json"),
            database: folder.appending(path: "helper.db"),
            log: folder.appending(path: "helper.log")
        )
        launcher.ports = ports
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: folder)
    }

    private func save(port: Int = 9100, serverID: String = "this-mac", _ more: [String: Any] = [:]) throws {
        let values = ["token": "a-token", "port": port, "server_id": serverID].merging(more) { $1 }
        try JSONSerialization.data(withJSONObject: values).write(to: files.settings)
    }

    func testOpeningLineTracksTheHelperAndTheFirstList() {
        let supervisor = make()
        let app = AppModel(supervisor: supervisor)
        for (step, expected) in [(HelperSupervisor.Step.settings, OpeningStep.settings),
                                 (.checking, .checking), (.launching, .launching), (.waiting, .waiting)] {
            supervisor.showForTesting(.starting, step: step)
            XCTAssertEqual(OpeningStep.current(app), expected)
        }
        supervisor.showForTesting(.running(.init(port: 9100, serverID: "mine", version: "1", owner: .app)), step: .waiting)
        XCTAssertEqual(OpeningStep.current(app), .work)
        app.take([], PendingWork())
        XCTAssertEqual(OpeningStep.current(app), .models)
        for step in OpeningStep.allCases where step != .retrying {
            XCTAssertNotEqual(step.text(slow: false), step.text(slow: true))
        }
        supervisor.showForTesting(.failed("missing"), step: .launching)
        XCTAssertNotNil(HelperNotice(supervisor.state))
    }

    private func make() -> HelperSupervisor {
        HelperSupervisor(files: files, launcher: launcher, probe: ports, timing: quick)
    }

    private func wait(for what: String, _ check: @escaping @MainActor () -> Bool) async throws {
        for _ in 0..<600 {
            if check() { return }
            try await Task.sleep(for: .milliseconds(5))
        }
        XCTFail("Did not happen: \(what)")
    }

    func testCommitFollowsTheSecretOnTheSamePipe() async throws {
        let child = Process()
        child.executableURL = URL(filePath: "/bin/dd")
        child.arguments = ["bs=1", "count=46"]
        let result = Pipe()
        child.standardOutput = result
        child.standardError = FileHandle.nullDevice
        let secret = Data(repeating: 7, count: 32).base64EncodedString()
        let helper = try HelperProcess(child, appSecret: secret)
        try helper.commitUpdate()
        let status = await helper.waitForExit()
        XCTAssertEqual(status, 0)
        XCTAssertEqual(try result.fileHandleForReading.readToEnd(), Data((secret + "\n").utf8) + Data([1]))
    }

    func testOnlyTheTrialHelperWaitsForCommit() async throws {
        try save(port: 9105)
        let supervisor = make()
        supervisor.start(trial: true)
        try await wait(for: "trial") { supervisor.running != nil }
        let first = try XCTUnwrap(launcher.last)
        XCTAssertEqual(first.commits, 0)
        first.end(1)
        try await wait(for: "replacement") { self.launcher.launches.count == 2 && supervisor.running != nil }
        let second = try XCTUnwrap(launcher.last)
        await supervisor.commitUpdate()
        await supervisor.commitUpdate()
        XCTAssertEqual(first.commits, 0)
        XCTAssertEqual(second.commits, 1)
        second.end(1)
        try await wait(for: "after commit") { self.launcher.launches.count == 3 && supervisor.running != nil }
        XCTAssertEqual(launcher.trials, [true, true, false])
        await supervisor.stop()
    }

    func testStartsItsOwnHelperOnTheSavedPort() async throws {
        try save(port: 9105)
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running != nil }
        XCTAssertEqual(supervisor.running?.port, 9105)
        XCTAssertEqual(supervisor.running?.owner, .app)
        XCTAssertEqual(launcher.launches, [.init(port: 9105, savePort: false)])
        await supervisor.stop()
        XCTAssertEqual(supervisor.state, .stopped)
        XCTAssertEqual(launcher.stopped, 1)
    }

    func testStartsOnAMacThatNeverRanIt() async throws {
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running != nil }
        XCTAssertEqual(launcher.launches.first?.port, SavedSettings.defaultPort)
        await supervisor.stop()
    }

    func testUsesAHelperThatIsAlreadyThereAndNeverStopsIt() async throws {
        try save(port: 9100)
        ports.set(9100, .helper(serverID: "this-mac", version: "2.0.0"))
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running != nil }
        XCTAssertEqual(supervisor.running?.owner, .other)
        await supervisor.stop()
        XCTAssertTrue(launcher.launches.isEmpty)
        XCTAssertEqual(launcher.stopped, 0)
    }

    func testFindsAHelperOnAnotherPortThroughItsLock() async throws {
        try save(port: 9100)
        ports.set(9222, .helper(serverID: "this-mac", version: "2.0.0"))
        let lock: [String: Any] = ["pid": getpid(), "port": 9222, "server_id": "this-mac", "started_by": "terminal"]
        try JSONSerialization.data(withJSONObject: lock).write(to: files.lock)
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running != nil }
        XCTAssertEqual(supervisor.running?.port, 9222)
        XCTAssertTrue(launcher.launches.isEmpty)
        await supervisor.stop()
    }

    func testStartsItsOwnWhenTheOtherOneIsGone() async throws {
        try save()
        ports.set(9100, .helper(serverID: "this-mac", version: "2.0.0"))
        let supervisor = make()
        supervisor.start()
        try await wait(for: "attached") { supervisor.running?.owner == .other }
        ports.set(9100, .nobody)
        try await wait(for: "own helper") { supervisor.running?.owner == .app }
        XCTAssertEqual(launcher.launches.count, 1)
        await supervisor.stop()
    }

    func testStartsAgainAfterACrash() async throws {
        try save()
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running != nil }
        launcher.last?.end(9)
        try await wait(for: "second start") { self.launcher.launches.count == 2 && supervisor.running != nil }
        XCTAssertEqual(supervisor.losses, 1)
        await supervisor.stop()
        XCTAssertEqual(supervisor.losses, 1)
    }

    func testCountsCrashesThatFollowEachOther() async throws {
        try save()
        launcher.endsAtOnce = 1
        let supervisor = make()
        supervisor.start()
        try await wait(for: "several tries") {
            if case let .restarting(count) = supervisor.state { return count >= 4 }
            return false
        }
        launcher.endsAtOnce = nil
        try await wait(for: "running in the end") { supervisor.running != nil }
        await supervisor.stop()
    }

    func testStopsAHelperThatNeverAnswers() async throws {
        try save()
        launcher.answers = false
        let supervisor = make()
        supervisor.start()
        try await wait(for: "given up") { self.launcher.stopped >= 1 }
        await supervisor.stop()
    }

    func testNobodyIsAskedWhileNothingIsPaired() async throws {
        try save(port: 9100, ["devices": [String: Any]()])
        ports.set(9100, .somethingElse)
        ports.set(9101, .helper(serverID: "somebody-else-on-this-mac", version: "2.0.0"))
        let supervisor = make()
        var asked = false
        supervisor.onChange = { if case .portTaken = supervisor.state { asked = true } }
        supervisor.start()
        try await wait(for: "running") { supervisor.running?.port == 9102 }
        XCTAssertEqual(launcher.launches, [.init(port: 9102, savePort: true)])
        XCTAssertFalse(asked)
        await supervisor.stop()
    }

    func testAMacThatNeverRanItMakesWayToo() async throws {
        ports.set(SavedSettings.defaultPort, .somethingElse)
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running?.port == SavedSettings.defaultPort + 1 }
        await supervisor.stop()
    }

    /// Something that refuses every port is not another program in the way.
    func testItDoesNotTryForEver() async throws {
        try save(port: 9100)
        launcher.endsAtOnce = HelperExit.portInUse
        let supervisor = make()
        supervisor.start()
        try await wait(for: "asked in the end") { supervisor.state == .portTaken(port: 9105, free: 9106) }
        XCTAssertEqual(launcher.launches.map(\.port), [9100, 9101, 9102, 9103, 9104, 9105])
        await supervisor.stop()
    }

    func testWhatHappensToAPairedPhoneIsSaid() async throws {
        for follows in [true, false] {
            // Without the relay the phone only knows the old port.
            let relay: [String: Any] = follows ? [:] : ["wormhole_url": NSNull()]
            try save(port: 9100, relay.merging(["devices": ["phone": ["name": "iPhone"]]]) { $1 })
            ports.set(9100, .somethingElse)
            let supervisor = make()
            supervisor.start()
            try await wait(for: "asked") { supervisor.state == .portTaken(port: 9100, free: 9101, devicesFollow: follows) }
            let notice = try XCTUnwrap(HelperNotice(supervisor.state))
            XCTAssertEqual(notice.text, Copy.StartPage.anotherConnection(devicesFollow: follows))
            // The number is for whoever wants to know, not for everybody.
            XCTAssertFalse((notice.title + notice.text + notice.actions.map(\.title).joined()).contains { $0.isNumber })
            XCTAssertEqual(notice.small?.contains("9100"), true)
            await supervisor.stop()
        }
    }

    func testSaysWhenThePortIsTakenAndTakesAnother() async throws {
        try save(port: 9100, ["devices": ["phone": ["name": "iPhone"]]])
        ports.set(9100, .somethingElse)
        ports.set(9101, .somethingElse)
        let supervisor = make()
        supervisor.start()
        try await wait(for: "port taken") { supervisor.state == .portTaken(port: 9100, free: 9102) }
        XCTAssertTrue(launcher.launches.isEmpty)
        supervisor.start(newPort: 9102)
        try await wait(for: "running") { supervisor.running?.port == 9102 }
        XCTAssertEqual(launcher.launches, [.init(port: 9102, savePort: true)])
        await supervisor.stop()
    }

    func testAnotherMacsHelperIsSomethingElse() async throws {
        try save(port: 9100, serverID: "this-mac", ["devices": ["phone": ["name": "iPhone"]]])
        ports.set(9100, .helper(serverID: "another-mac", version: "2.0.0"))
        let supervisor = make()
        supervisor.start()
        try await wait(for: "port taken") { supervisor.state == .portTaken(port: 9100, free: 9101) }
        await supervisor.stop()
    }

    func testDamagedSettingsAreLeftAlone() async throws {
        try Data("{ broken".utf8).write(to: files.settings)
        let supervisor = make()
        supervisor.start()
        try await wait(for: "damaged") { supervisor.state == .damagedSettings }
        XCTAssertTrue(launcher.launches.isEmpty)
        XCTAssertEqual(try String(contentsOf: files.settings, encoding: .utf8), "{ broken")
        await supervisor.stop()
    }

    func testRefusalsFromTheHelperItself() async throws {
        try save(["devices": ["phone": ["name": "iPhone"]]])
        launcher.endsAtOnce = HelperExit.portInUse
        let supervisor = make()
        supervisor.start()
        try await wait(for: "port taken") { supervisor.state == .portTaken(port: 9100, free: 9101) }
        launcher.endsAtOnce = HelperExit.damagedSettings
        supervisor.start()
        try await wait(for: "damaged") { supervisor.state == .damagedSettings }
        await supervisor.stop()
    }

    func testSettingsForTheConnection() throws {
        try save(port: 9100)
        let saved = try XCTUnwrap(SavedSettings.read(from: files.settings, environment: [:]))
        XCTAssertEqual(saved.connection(port: 9100).normalizedLANURL, "http://127.0.0.1:9100")
        XCTAssertEqual(saved.connection(port: 9100).serverID, "this-mac")
        XCTAssertTrue(saved.connection(port: 9100).isConfigured)
        XCTAssertEqual(try SavedSettings.read(from: files.settings, environment: ["HYPERGRAVITY_PORT": "9300"])?.port, 9300)
        XCTAssertNil(try SavedSettings.read(from: folder.appending(path: "none.json"), environment: [:]))
    }

    func testTheLockOfADeadProcessCountsForNothing() throws {
        let ended = Process()
        ended.executableURL = URL(fileURLWithPath: "/usr/bin/true")
        try ended.run()
        ended.waitUntilExit()
        let lock: [String: Any] = ["pid": ended.processIdentifier, "port": 9222]
        try JSONSerialization.data(withJSONObject: lock).write(to: files.lock)
        XCTAssertNil(HelperLock.read(from: files.lock))
    }

    func testEnvironmentLeavesOutWhatWouldMisleadPython() async throws {
        let clean = HelperEnvironment.clean([
            "PATH": "/usr/bin", "HOME": "/there", "PYTHONPATH": "/x", "PYTHONHOME": "/y",
            "DYLD_INSERT_LIBRARIES": "/z", "VIRTUAL_ENV": "/v", "HYPERGRAVITY_DB": "/db",
        ])
        XCTAssertEqual(clean, ["PATH": "/usr/bin", "HOME": "/there", "HYPERGRAVITY_DB": "/db"])
    }

    func testPathComesFromTheLoginShell() async throws {
        let base = ["HOME": folder.path, "SHELL": "/bin/zsh", "PATH": "/usr/bin:/bin"]
        try Data("export PATH=\"$HOME/my tools:$PATH\"\necho hello\n".utf8).write(to: folder.appending(path: ".zshrc"))
        let path = await HelperEnvironment.loginPath(base)
        XCTAssertTrue(path?.hasPrefix("\(folder.path)/my tools:") == true, path ?? "none")
    }

    func testAShellThatHangsIsNotWaitedFor() async throws {
        try Data("sleep 30\n".utf8).write(to: folder.appending(path: ".zshrc"))
        let start = ContinuousClock.now
        let path = await HelperEnvironment.loginPath(
            ["HOME": folder.path, "SHELL": "/bin/zsh", "PATH": "/usr/bin:/bin"], timeout: .milliseconds(400)
        )
        XCTAssertNil(path)
        XCTAssertLessThan(ContinuousClock.now - start, .seconds(5))
    }
}

// MARK: - Stand-ins

private final class FakePorts: PortAsking, @unchecked Sendable {
    private let lock = NSLock()
    private var answers: [Int: PortAnswer] = [:]

    func set(_ port: Int, _ answer: PortAnswer) { lock.withLock { answers[port] = answer } }
    private func answer(_ port: Int) -> PortAnswer { lock.withLock { answers[port] ?? .nobody } }

    func ask(port: Int) async -> PortAnswer { answer(port) }
    func freePort(after port: Int) async -> Int? { ((port + 1)...(port + 50)).first { answer($0) == .nobody } }
}

private final class FakeLauncher: HelperLaunching, @unchecked Sendable {
    struct Launch: Equatable { let port: Int; let savePort: Bool }

    var ports: FakePorts!
    var launches: [Launch] = []
    var trials = [Bool]()
    var last: FakeHelper?
    var stopped = 0
    var answers = true
    var endsAtOnce: Int32?

    @MainActor
    func launch(port: Int, savePort: Bool, trial: Bool) async throws -> any RunningHelper {
        trials.append(trial)
        launches.append(Launch(port: port, savePort: savePort))
        let helper = FakeHelper()
        helper.onEnd = { [ports] in ports?.set(port, .nobody) }
        helper.onStop = { [weak self] in self?.stopped += 1 }
        last = helper
        if let endsAtOnce {
            helper.end(endsAtOnce)
        } else if answers {
            ports.set(port, .helper(serverID: "this-mac", version: "2.0.0"))
        }
        return helper
    }
}

private final class FakeHelper: RunningHelper, @unchecked Sendable {
    let pid: pid_t = 0
    var commits = 0
    func commitUpdate() { commits += 1 }
    var onEnd: () -> Void = {}
    var onStop: () -> Void = {}
    private let exit = ExitCode()

    func end(_ code: Int32) {
        onEnd()
        exit.set(code)
    }

    func waitForExit() async -> Int32 { await exit.value() }

    func stop() async {
        onStop()
        end(0)
    }
}
