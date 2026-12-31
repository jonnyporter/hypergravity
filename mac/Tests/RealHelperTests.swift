import SwiftUI
import CryptoKit
import XCTest

/// The supervisor with the real helper from server/, on a port, settings and database of its
/// own. Uses HYPERGRAVITY_PYTHON or server/.venv.
@MainActor
final class RealHelperTests: XCTestCase {
    private var folder: URL!
    private var files: HelperFiles!
    private var port = 0
    private var host = "127.0.0.1"
    private var supervisors: [HelperSupervisor] = []

    private nonisolated static let server = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appending(path: "server")

    private nonisolated static let python = ProcessInfo.processInfo.environment["HYPERGRAVITY_PYTHON"]
        .map { URL(fileURLWithPath: $0) } ?? server.appending(path: ".venv/bin/python")

    private var asked: SurePrompt.Present?

    override func setUp() async throws {
        try XCTSkipUnless(FileManager.default.isExecutableFile(atPath: Self.python.path), "server/.venv is missing")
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
        // Where the app asks a person first, these tests look at the facts and say yes.
        asked = SurePrompt.presenter
        SurePrompt.presenter = { prompt in
            await prompt.load()
            if prompt.finished { return nil }
            guard prompt.ready else { throw CancellationError() }
            return prompt.facts
        }
    }

    override func tearDown() async throws {
        SurePrompt.presenter = asked
        for supervisor in supervisors { await supervisor.stop() }
        supervisors = []
        if let folder { try? FileManager.default.removeItem(at: folder) }
    }

    private func launcher() -> BundledHelper {
        let folder = folder!
        let files = files!
        let host = host
        return BundledHelper(
            executable: Self.python,
            arguments: ["-B", "-m", "hypergravity_server.cli"],
            files: files,
            environment: {
                [
                    "HOME": folder.path, "TMPDIR": folder.path, "SHELL": "/bin/false",
                    "HYPERGRAVITY_AGENTS_IN": folder.appending(path: "programs").path,
                    "HYPERGRAVITY_KEYCHAIN": "memory", "HYPERGRAVITY_ENGINE": "none",
                    "PATH": "/usr/bin:/bin",
                    "PYTHONPATH": Self.server.path,
                    "HYPERGRAVITY_CONFIG": files.settings.path,
                    "HYPERGRAVITY_DB": files.database.path,
                    "HYPERGRAVITY_HOST": host,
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
        let secret = try XCTUnwrap(first.previewSecret)
        XCTAssertEqual(Data(base64Encoded: secret)?.count, 32)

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
        XCTAssertNil(second.previewSecret)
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
        XCTAssertTrue(first.previewSecret != nil && first.previewSecret != secret)

        let last = try XCTUnwrap(HelperLock.read(from: files.lock)).pid
        await first.stop()
        XCTAssertNotEqual(kill(last, 0), 0)
        XCTAssertFalse(HelperProbe.isListening(port))
        let log = try String(contentsOf: files.log, encoding: .utf8)
        XCTAssertFalse(log.contains(settings.token))
    }

    /// The whole way with the real parts. The phone had the one key for everything, its Mac was updated,
    /// it reads a code once, and later it is taken back.
    func testAPhoneFromBeforeComesOverAndIsTakenBack() async throws {
        // This Mac itself in other words, so the helper lets phones in and nobody else finds it.
        host = "0:0:0:0:0:0:0:1"
        let here = "http://[::1]:\(port)", key = String(repeating: "k", count: 43)
        try JSONSerialization.data(withJSONObject: ["token": key, "server_id": "mac-1", "port": port]).write(to: files.settings)
        let supervisor = make()
        supervisor.start()
        try await wait(for: "running") { supervisor.running != nil }
        let mac = APIClient(config: try XCTUnwrap(supervisor.readSettings()).connection(port: port))
        var there = try await mac.fetchPhones()
        XCTAssertEqual(there, PairedPhones(phones: [], hadPhonesBefore: true, isOldPhoneHere: false))

        // It calls, so the Mac knows that somebody stands there with it.
        let version = await MacBefore(name: "Mac", address: here, token: key).call()
        XCTAssertEqual(version, .today)
        there = try await mac.fetchPhones()
        XCTAssertTrue(there.isOldPhoneHere)

        let link = try await mac.makePairingCode().link
        var config = try XCTUnwrap(ConnectionConfig.parsePairingURI(link))
        config.lanURL = here
        let phone = APIClient(config: config)
        let (route, health) = try await phone.probeFastestRoute()
        XCTAssertEqual(route, .lan)
        XCTAssertEqual(health.serverID, "mac-1")
        let sessions = try await phone.fetchSessions()
        XCTAssertTrue(sessions.isEmpty)
        there = try await mac.fetchPhones()
        XCTAssertFalse(there.hadPhonesBefore)
        let paired = try XCTUnwrap(there.phones.first)
        XCTAssertTrue(paired.connected)
        XCTAssertFalse(paired.name.isEmpty)

        try await mac.removePhone(id: paired.id)
        do {
            _ = try await phone.fetchSessions()
            XCTFail("It was taken back")
        } catch APIError.unauthorized {}
        there = try await mac.fetchPhones()
        XCTAssertTrue(there.phones.isEmpty)
    }

    /// The window for pairing: a code at once, with no second question on top, and it sees who comes in.
    func testThePairingWindowHasACodeAtOnceAndSeesWhoComesIn() async throws {
        host = "0:0:0:0:0:0:0:1"
        let here = "http://[::1]:\(port)"
        let defaults = try TestDefaults.make(in: self)
        let supervisor = make()
        supervisor.start(newPort: port)
        try await wait(for: "running") { supervisor.running != nil }
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(supervisor: supervisor, preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        app.start()
        try await wait(for: "connected") { app.isConnected }
        let before = SurePrompt.presenter
        var questions = 0
        SurePrompt.presenter = { _ in
            questions += 1
            return nil
        }
        defer { SurePrompt.presenter = before }

        let work = PairingWork()
        XCTAssertEqual(work.rights, .all)
        let first = Task { await work.keepFresh(app) }
        try await wait(for: "a code") { work.link != nil }
        let everything = try XCTUnwrap(work.link)

        // Less is allowed from now on, so the code from before is worth nothing.
        first.cancel()
        work.allow(.look)
        XCTAssertNil(work.link)
        let second = Task { await work.keepFresh(app) }
        try await wait(for: "another code") { work.link != nil }
        let looking = try XCTUnwrap(work.link)
        XCTAssertNotEqual(everything, looking)
        do {
            _ = try await comeIn(everything, at: here)
            XCTFail("The code from before still lets somebody in")
        } catch {}
        await app.lookForPhones()
        work.look(at: app.phones)
        XCTAssertNil(work.arrived)

        try await comeIn(looking, at: here)
        await app.lookForPhones()
        work.look(at: app.phones)
        XCTAssertEqual(work.arrived?.rights, "look")
        XCTAssertNil(work.link)
        second.cancel()

        // The next one: who is here already is no news.
        work.pairAnother()
        let third = Task { await work.keepFresh(app) }
        try await wait(for: "a code for the next one") { work.link != nil }
        work.look(at: app.phones)
        XCTAssertNil(work.arrived)
        let covered = try XCTUnwrap(work.link)
        third.cancel()
        try await comeIn(covered, at: here)
        let resumed = Task { await work.keepFresh(app) }
        defer { resumed.cancel() }
        try await wait(for: "the phone that paired while hidden") { work.arrived != nil }
        XCTAssertEqual(work.arrived?.rights, "look")

        // Another Mac begins with looking and has a link to take along.
        work.pair(.mac)
        XCTAssertEqual(work.rights, .look)
        let fourth = Task { await work.keepFresh(app) }
        try await wait(for: "a link for the Mac") { work.link != nil }
        fourth.cancel()
        XCTAssertEqual(questions, 0)
        await app.stop()
    }

    @discardableResult
    private func comeIn(_ link: String, at address: String) async throws -> APIClient {
        var config = try XCTUnwrap(ConnectionConfig.parsePairingURI(link))
        config.lanURL = address
        config.tailscaleURL = ""
        let device = APIClient(config: config)
        _ = try await device.probeFastestRoute()
        _ = try await device.fetchSessions()
        return device
    }

    func testAChoiceShowsAtOnceIsSavedAndComesBackWhenRefused() async throws {
        let defaults = try TestDefaults.make(in: self)
        let supervisor = make()
        supervisor.start(newPort: port)
        try await wait(for: "running") { supervisor.running != nil }
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(supervisor: supervisor, preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        app.start()
        try await wait(for: "connected") { app.isConnected }
        let client = try XCTUnwrap(app.client)
        let id = try await client.createSession(CreateSessionRequest(
            title: "Notes", workspacePath: folder.path, modelID: "coder", reasoningEffort: .medium, agentMode: .agent,
            sandboxPolicy: .workspace, contextLength: 32768, autoApprove: false
        )).id
        app.refresh()
        try await wait(for: "in the list") { app.session(id) != nil }

        // Three quick ones, as when someone tries what each does. All show before any is saved.
        app.choose(id, SessionChanges(effort: .high))
        app.choose(id, SessionChanges(context: 65536))
        app.choose(id, SessionChanges(effort: .low))
        XCTAssertEqual(app.session(id)?.reasoningEffort, .low)
        XCTAssertEqual(app.session(id)?.contextLength, 65536)
        await app.update(id, SessionChanges(mode: .plan))
        let saved = try await client.fetchSessionDetail(id: id).session
        XCTAssertEqual(saved.reasoningEffort, .low)
        XCTAssertEqual(saved.contextLength, 65536)
        XCTAssertEqual(saved.agentMode, .plan)
        XCTAssertEqual(app.session(id), saved)

        // A folder that is not there is refused: the old one comes back, with the reason.
        app.choose(id, SessionChanges(folder: folder.path + "/nowhere"))
        XCTAssertEqual(app.session(id)?.workspacePath, folder.path + "/nowhere")
        try await wait(for: "the reason") { app.problem != nil }
        XCTAssertEqual(app.session(id)?.workspacePath, saved.workspacePath)

        await app.delete(id)
        XCTAssertNil(app.session(id))
        await app.stop()
    }
}

extension RealHelperTests {
    func testSlingshotSendsOnlySpokenWords() async throws {
        let supervisor = make()
        supervisor.start(newPort: port)
        try await wait(for: "running") { supervisor.running != nil }
        let settings = try XCTUnwrap(supervisor.readSettings())
        let client = APIClient(config: settings.connection(port: port))
        let id = try await client.createSession(CreateSessionRequest(
            title: "Review", workspacePath: folder.path, modelID: "coder", reasoningEffort: .medium,
            agentMode: .ask, sandboxPolicy: .workspace, contextLength: 32768, autoApprove: false
        )).id
        let conversation = Conversation(id: id, client: client, startedAt: nil)
        let words = "Check the mobile layout."
        let draft = "Unsent notes for later."
        conversation.draft = draft
        defer {
            conversation.draft = ""
            conversation.socket.disconnect()
        }
        let offline = await conversation.sendFromSlingshot(words)
        XCTAssertFalse(offline)
        conversation.socket.start()
        try await wait(for: "socket connected") { conversation.socket.connectionState.isConnected }
        let sent = await conversation.sendFromSlingshot(words)
        XCTAssertTrue(sent)
        try await wait(for: "spoken words") { conversation.socket.messages.contains { $0.content == words } }
        let detail = try await client.fetchSessionDetail(id: id)
        XCTAssertEqual(detail.messages.filter { $0.role == .user }.map(\.content), [words])
        XCTAssertEqual(conversation.draft, draft)
    }
}

extension RealHelperTests {
    func testPhoneScreenReview() async throws {
        host = "0:0:0:0:0:0:0:1"
        let supervisor = make()
        supervisor.start(newPort: port)
        try await wait(for: "running") { supervisor.running != nil }
        let settings = try XCTUnwrap(supervisor.readSettings())
        let mac = APIClient(config: settings.connection(port: port))
        let link = try await mac.makePairingCode().link
        let phone = try await comeIn(link, at: "http://[::1]:\(port)")
        let devices = try await mac.fetchPhones()
        let id = try XCTUnwrap(devices.phones.first?.id)
        let registered = try await phone.offerScreenKey(P256.Signing.PrivateKey().publicKey.x963Representation)
        XCTAssertEqual(registered.prepared, true)
        // No global key-window presenter is available during a Touch ID transition.
        let before = SurePrompt.presenter
        SurePrompt.presenter = { _ in XCTFail("Unexpected second review"); throw CancellationError() }
        defer { SurePrompt.presenter = before }
        for mode in ["see", "control"] {
            let review = try await mac.prepareScreenAccess(device: id, mode: mode)
            let prior = try await mac.screenAccess(device: id)
            XCTAssertEqual(prior.mode, mode == "see" ? "off" : "see")
            do {
                _ = try await mac.applyScreenAccess(review, device: id, mode: mode == "see" ? "control" : "see")
                XCTFail("A decision must never change scope")
            } catch is CancellationError {}
            let changed = try await mac.applyScreenAccess(review, device: id, mode: mode)
            XCTAssertEqual(changed.mode, mode)
            let saved = try await mac.screenAccess(device: id)
            XCTAssertEqual(saved.mode, mode)
        }
        let revoked = try await mac.setScreenAccess(device: id, mode: "off")
        XCTAssertEqual(revoked.mode, "off")
    }
}

extension RealHelperTests {
    func testScreenReviewStaysWithItsWindow() async throws {
        host = "0:0:0:0:0:0:0:1"
        let supervisor = make()
        supervisor.start(newPort: port)
        try await wait(for: "running") { supervisor.running != nil }
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let defaults = try TestDefaults.make(in: self)
        let app = AppModel(supervisor: supervisor, preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        app.start()
        try await wait(for: "connected") { app.isConnected }
        let client = try XCTUnwrap(app.client)
        let link = try await client.makePairingCode().link
        let phone = try await comeIn(link, at: "http://[::1]:\(port)")
        _ = try await phone.offerScreenKey(P256.Signing.PrivateKey().publicKey.x963Representation)
        await app.lookForPhones()
        let id = try XCTUnwrap(app.phones.first?.id)
        let window = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 512, height: 170),
                             styleMask: [.titled, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        let hostView = NSHostingView(rootView: ScreenSetting(device: id).environment(app)
            .frame(width: 512, height: 170, alignment: .bottom))
        window.contentView = hostView
        window.alphaValue = 0.01
        window.orderFront(nil)
        defer { window.close() }
        try await Task.sleep(for: .milliseconds(550))
        hostView.layoutSubtreeIfNeeded()
        for kind in [NSEvent.EventType.leftMouseUp, .leftMouseDown] {
            let event = try XCTUnwrap(NSEvent.mouseEvent(with: kind, location: NSPoint(x: 420, y: 19), modifierFlags: [],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, eventNumber: 1, clickCount: 1, pressure: 1))
            NSApp.postEvent(event, atStart: true)
        }
        while let event = NSApp.nextEvent(matching: [.leftMouseDown, .leftMouseUp], until: .distantPast,
                                          inMode: .default, dequeue: true) {
            NSApp.sendEvent(event)
        }
        for _ in 0..<30 where window.attachedSheet == nil {
            try await Task.sleep(for: .milliseconds(50))
        }
        let sheet = try XCTUnwrap(window.attachedSheet)
        XCTAssertGreaterThan(sheet.frame.width, 400)
        window.endSheet(sheet, returnCode: .cancel)
        try await Task.sleep(for: .milliseconds(300))
        let saved = try await client.screenAccess(device: id)
        XCTAssertEqual(saved.mode, "off")
        await app.stop()
    }
}
