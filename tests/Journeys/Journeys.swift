import XCTest

// No StoreKit account in these tests.
final class TipJarManager {
    func recordCompletedUsageTurn() {}
}

// ChatModel holds a UIKit background task during document upload. These Mac
// tests keep running in the foreground and do not link the iPhone push delegate.
@MainActor
final class BackgroundAssertion {
    private var active = true

    init(name: String) { XCTAssertFalse(name.isEmpty) }
    func end() { active = false }
    deinit {
        if active { XCTFail("The upload left a background task open") }
    }
}

@MainActor
final class Journeys: XCTestCase {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
    let folder = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TMPDIR"] ?? NSTemporaryDirectory()).appending(path: "walk-\(UUID())")
    var project: URL { folder.appending(path: "project") }
    var programs: URL { folder.appending(path: "programs") }
    var environment = [String: String]()
    var python: URL!
    var mac: AppModel!
    var phone: AppState!
    var port = 0
    let tips = TipJarManager()
    var chats = [ChatModel]()
    var confirmations = 0
    var previous: SurePrompt.Present?

    override func setUp() async throws {
        let env = ProcessInfo.processInfo.environment
        python = URL(fileURLWithPath: env["HYPERGRAVITY_PYTHON"] ?? root.path + "/server/.venv/bin/python")
        let engine = env["HYPERGRAVITY_ENGINE"] ?? root.path + "/engine/.build/debug/hypergravity-engine"
        for program in [python.path, engine] {
            guard FileManager.default.isExecutableFile(atPath: program) else {
                throw Failure("Missing \(program)")
            }
        }
        for path in [project, programs, folder.appending(path: "Trash")] {
            try FileManager.default.createDirectory(at: path, withIntermediateDirectories: true)
        }
        let free = await HelperProbe().freePort(after: Int.random(in: 20000...50000))
        port = try XCTUnwrap(free)
        let files = HelperFiles(settings: folder.appending(path: "config.json"),
                                database: folder.appending(path: "helper.db"), log: folder.appending(path: "helper.log"))
        let tools = env["DEVELOPER_DIR"].map { "\($0)/usr/bin:" } ?? ""
        let isolated = [
            "HOME": folder.path, "TMPDIR": folder.path, "PATH": tools + "/usr/bin:/bin", "SHELL": "/bin/false",
            "PYTHONPATH": root.appending(path: "server").path, "HYPERGRAVITY_CONFIG": files.settings.path,
            "HYPERGRAVITY_PORT": "\(port)", "HYPERGRAVITY_HOST": "0:0:0:0:0:0:0:1",
            "HYPERGRAVITY_DB": files.database.path, "HYPERGRAVITY_ENGINE": engine,
            "HYPERGRAVITY_TRASH": folder.appending(path: "Trash").path, "HYPERGRAVITY_KEYCHAIN": "memory",
            "HYPERGRAVITY_AGENTS_IN": programs.path, "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1", "HYPERGRAVITY_LMS_BIN": "none",
            "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9", "HYPERGRAVITY_OPEN": "/usr/bin/false",
            "HYPERGRAVITY_LANG": "en", "LANG": "en_US.UTF-8"
        ]
        environment = isolated
        var helper = isolated
        if name.contains("test23") {
            helper["PYTHONPATH"] = try XCTUnwrap(env["HG_OLD_SERVER"])
        }
        if name.contains("test21") { helper["SHELL"] = "/bin/sh" }
        let startup = helper
        var launch = ["-m", "hypergravity_server.cli"]
        let cases = ["test17": "model", "test19": "host", "test24": "disk", "test25": "many"]
        if let entry = cases.first(where: { name.contains($0.key) }) {
            launch = [root.appending(path: "tests/Journeys/fixture.py").path, entry.value]
        }
        if name.contains("test15"), env["HG_SAMPLE_PREVIEW"] == "1" {
            launch = [root.appending(path: "tests/Journeys/web.py").path]
        }
        if name.contains("test04"), env["HG_SAMPLE_CHECK"] == "1" {
            launch = [root.appending(path: "tests/Journeys/check.py").path]
        }
        let launcher = BundledHelper(executable: python, arguments: ["-B"] + launch +
            ["--no-lms-autostart"], files: files, environment: { startup })
        let supervisor = HelperSupervisor(files: files, launcher: launcher)
        previous = SurePrompt.presenter
        SurePrompt.presenter = { [weak self] prompt in
            await prompt.load()
            if prompt.finished { return nil }
            guard prompt.ready else { throw Failure(prompt.error ?? "No confirmation preview") }
            self?.confirmations += 1
            return prompt.facts
        }
        ConnectionConfigStore.clear()
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        mac = AppModel(supervisor: supervisor, preferences: Preferences(defaults: try TestDefaults.make(in: self)),
                       login: LoginItem(keeper: keeper))
        supervisor.start(newPort: port)
        try await until("helper running on the test port") { supervisor.running?.port == port }
        mac.visibleWindows = 1
        mac.start()
        try await until("Mac connects") { mac.isConnected }
        phone = AppState(defaults: try TestDefaults.make(in: self))
        let code = try await mac.client!.makePairingCode()
        var config = try XCTUnwrap(ConnectionConfig.parsePairingURI(code.link))
        config.lanURL = "http://[::1]:\(port)"
        config.tailscaleURL = ""
        try await phone.pair(with: config)
        try await until("phone pairs") { phone.isPaired }
    }

    override func tearDown() async throws {
        for chat in chats { chat.close() }
        phone?.sceneDidEnterBackground()
        await phone?.apiClient?.disconnect()
        await mac?.stop()
        ConnectionConfigStore.clear()
        SurePrompt.presenter = previous
        if FileManager.default.fileExists(atPath: folder.path) {
            try FileManager.default.removeItem(at: folder)
        }
    }

    struct Failure: Error, CustomStringConvertible {
        let description: String
        init(_ description: String) { self.description = description }
    }

    func until(_ condition: String, _ check: () async throws -> Bool) async throws {
        let limit = ContinuousClock.now + .seconds(12)
        while try await !check() {
            if ContinuousClock.now > limit { throw Failure("Waiting for \(condition), agents \(mac.agents.filter { $0.state != .missing }.map { $0.id + $0.state.rawValue }), work \(mac.sessions.prefix(4).map { $0.work?.why })") }
            try await Task.sleep(for: .milliseconds(50))
        }
    }

    func install(_ name: String) throws {
        let source = try String(contentsOf: root.appending(path: "server/tests/support/fake_agents.py"), encoding: .utf8)
        let path = programs.appending(path: name)
        try ("#!\(python.path)\n" + source).write(to: path, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: path.path)
    }

    func hyg(_ arguments: String...) async throws -> Data {
        let process = Process()
        process.currentDirectoryURL = project
        process.executableURL = python
        process.arguments = ["-B", "-m", "hypergravity_server.hyg"] + arguments
        process.environment = environment
        process.standardInput = FileHandle.nullDevice
        let out = Pipe()
        process.standardOutput = out
        try process.run()
        let data = try await Task.detached { try out.fileHandleForReading.readToEnd() ?? Data() }.value
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw Failure("hyg \(arguments[0]) exited \(process.terminationStatus)") }
        return data
    }

    func rows() async throws -> [SessionSummary] {
        try JSONDecoder().decode([SessionSummary].self, from: await hyg("ls", "--json"))
    }

    func agent(_ name: String = "codex") async throws {
        try install(name)
        await mac.lookForAgents()
        await phone.lookForAgents(again: true)
        try await until("\(name) is ready") {
            mac.refresh(all: true)
            return mac.agents.contains { $0.id == name && $0.state == .ready }
        }
    }

    func begin(_ text: String, agent: String = "codex", copy: Bool = false,
               mode: AgentMode = .agent) async throws -> (Conversation, ChatModel) {
        let worker = Worker(agentID: agent, modelID: Worker.anyModel)
        let id = await mac.startSession(NewSession(text: text, folder: project.path, worker: worker,
                                                  ownCopy: copy, mode: mode))
        let session = try XCTUnwrap(id, mac.problem ?? "Could not begin")
        let conversation = try XCTUnwrap(mac.conversation(session))
        mac.hold(conversation)
        await phone.refreshSessions()
        let row = try XCTUnwrap(phone.sessions.first { $0.id == session })
        let chat = try XCTUnwrap(ChatModel(session: row, appState: phone, tipJar: tips))
        chats.append(chat)
        chat.open()
        return (conversation, chat)
    }

    @discardableResult
    func agree(_ id: String, _ state: Work.State, _ why: String, count: Int = 1) async throws -> Work {
        let start = ContinuousClock.now
        var listed: [SessionSummary] = []
        try await until("\(state) \(why) on Mac, phone and hyg") {
            mac.refresh()
            await phone.refreshSessions()
            guard let local = mac.sessions.first(where: { $0.id == id })?.work,
                  let remote = phone.sessions.first(where: { $0.id == id })?.work,
                  local.state == state, local.why == why, remote.state == state, remote.why == why,
                  local.line == remote.line, local.next == remote.next, local.asks == remote.asks else { return false }
            listed = try await rows()
            guard let command = listed.first(where: { $0.id == id })?.work else { return false }
            return command.state == state && command.why == why && command.line == local.line &&
                command.next == local.next && command.asks == local.asks
        }
        let expected = try XCTUnwrap(listed.first { $0.id == id }?.work)
        XCTAssertEqual(expected.state, state)
        XCTAssertEqual(expected.why, why)
        XCTAssertFalse(expected.line.isEmpty)
        XCTAssertEqual(listed.count, count)
        for list in [mac.sessions, phone.sessions] {
            XCTAssertEqual(list.count, count)
            let work = try XCTUnwrap(list.first { $0.id == id }?.work)
            XCTAssertEqual(work.state, expected.state)
            XCTAssertEqual(work.line, expected.line)
            XCTAssertEqual(work.next, expected.next)
            XCTAssertEqual(work.asks, expected.asks)
        }
        if count >= 200 { print("\(id.prefix(6)) \(why) \(start.duration(to: .now))") }
        return expected
    }

    func answer(_ word: String, _ conversation: Conversation, _ chat: ChatModel) async throws {
        try await until("answer to \(word) on both screens") {
            [conversation.socket, chat.socket].allSatisfy { socket in
                socket.messages.contains { $0.content == "Done with \(word)." }
            }
        }
    }

    func test01FirstAnswer() async throws {
        let listed = try await rows()
        await phone.refreshSessions()
        XCTAssertEqual(listed.count, 0)
        XCTAssertEqual(phone.sessions.count, 0)
        XCTAssertEqual(mac.sessions.count, 0)
        let devices = try await mac.client!.fetchPhones()
        XCTAssertEqual(devices.phones.count, 1)
        XCTAssertFalse(mac.agents.contains { $0.state == .ready })
        try await agent()
        try "Four".write(to: programs.appending(path: "says"), atomically: true, encoding: .utf8)
        let (conversation, chat) = try await begin("What is two plus two?", mode: .ask)
        try await until("first question and answer") {
            [conversation.socket, chat.socket].allSatisfy { socket in
                socket.messages.map(\.content) == ["What is two plus two?", "Four"]
            }
        }
        let unread = try await agree(conversation.id, .ready, "answered")
        XCTAssertNil(unread.changes)
        await chat.steps.look(at: chat.work)
        let done = try await agree(conversation.id, .done, "answered")
        XCTAssertNil(done.next)
        XCTAssertNil(done.asks)
    }
}
