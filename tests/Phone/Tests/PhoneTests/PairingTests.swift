import XCTest
@testable import Phone

/// What a person does with the iPhone app, and what the Mac and the phone keep of it. The state is the one
/// of the app, the Mac is the real helper.
@MainActor
final class PairingTests: XCTestCase {
    private var mac: RealHelper!
    private let defaults = UserDefaults(suiteName: "hg-phone-tests")!

    override func setUp() async throws {
        SurePrompt.presenter = confirmForTest
        forgetEverything()
        mac = try await RealHelper()
    }

    override func tearDown() async throws {
        SurePrompt.presenter = nil
        mac?.end()
        forgetEverything()
    }

    private func forgetEverything() {
        ConnectionConfigStore.clear()
        defaults.removePersistentDomain(forName: "hg-phone-tests")
    }

    /// The app as it starts, with what it has kept.
    private func open() -> AppState { AppState(defaults: defaults) }

    private func use(_ pairing: PairingModel, _ start: (PairingModel) -> Void) async throws -> String? {
        start(pairing)
        while pairing.isLooking { try await Task.sleep(for: .milliseconds(10)) }
        return pairing.problem
    }

    private func scan(_ link: String, with app: AppState) async throws {
        let problem = try await use(PairingModel()) { $0.use(link: link, appState: app) }
        XCTAssertNil(problem)
        XCTAssertTrue(app.isPaired)
    }

    private func wait(for what: String, _ check: () async throws -> Bool) async throws {
        for _ in 0..<200 {
            if try await check() { return }
            try await Task.sleep(for: .milliseconds(25))
        }
        XCTFail("Never happened: \(what)")
    }

    /// The one before may still be on its way out.
    private func assertItStays(_ app: AppState, as phones: [String]) async throws {
        try await Task.sleep(for: .milliseconds(500))
        await app.refreshAll()
        XCTAssertNil(app.connectionIssue)
        XCTAssertTrue(app.isConnected)
        let known = try await mac.phones
        XCTAssertEqual(known, phones)
    }

    func testProjectIconsAcrossThePairedConnection() async throws {
        _ = try await mac.newSession("Orbit")
        let app = open()
        try await scan(try await mac.code(), with: app)
        let phone = try XCTUnwrap(app.apiClient)
        let desktop = mac.client
        let path = mac.project.path
        let file = mac.project.appendingPathComponent("logo.png")
        let blue = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPgUMoGAADLAJbUldPAAAAAAElFTkSuQmCC"
        let orange = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4n8YAAAPNAWbDbP9aAAAAAElFTkSuQmCC"
        try XCTUnwrap(Data(base64Encoded: blue)).write(to: file)
        let original = try await ProjectArtwork().updated(path: path, client: phone)
        XCTAssertNotNil(original.image)
        XCTAssertEqual(original.source, "automatic")
        let same = try await original.updated(path: path, client: phone)
        XCTAssertTrue(same.image === original.image)
        try XCTUnwrap(Data(base64Encoded: orange)).write(to: file)
        let changed = try await same.updated(path: path, client: phone)
        XCTAssertNotEqual(changed.revision, original.revision)

        func choose(_ body: [String: String]) async throws {
            let _: [String: String] = try await phone.send(method: "POST", path: "/api/project/icon",
                queryItems: [URLQueryItem(name: "path", value: path)], body: body)
        }
        try await choose(["image": blue])
        let picked = try await changed.updated(path: path, client: desktop)
        XCTAssertEqual(picked.source, "custom")
        XCTAssertEqual(picked.revision, original.revision)
        try await choose(["image": ""])
        let hidden = try await picked.updated(path: path, client: desktop)
        XCTAssertNil(hidden.image)
        XCTAssertEqual(hidden.source, "hidden")
        try await choose(["source": "automatic"])
        let reset = try await hidden.updated(path: path, client: desktop)
        XCTAssertEqual(reset.source, "automatic")
        XCTAssertEqual(reset.revision, changed.revision)
    }

    func testTheSameCodeTwice() async throws {
        let app = open(), link = try await mac.code()
        try await scan(link, with: app)
        let phones = try await mac.phones
        XCTAssertEqual(phones.count, 1)
        try await scan(link, with: app)
        try await assertItStays(app, as: phones)
    }

    func testAnotherAddressOfTheSameMac() async throws {
        let app = open()
        try await scan(try await mac.code(), with: app)
        let phones = try await mac.phones
        let problem = try await use(PairingModel()) {
            $0.fill(from: app.connectionConfig)
            $0.address = "[0:0:0:0:0:0:0:1]:\(mac.port)"
            $0.connect(appState: app)
        }
        XCTAssertNil(problem)
        XCTAssertEqual(app.connectionConfig?.lanURL, "http://[0:0:0:0:0:0:0:1]:\(mac.port)")
        try await assertItStays(app, as: phones)
    }

    func testANewCodeTakesThePlaceOfTheOneBefore() async throws {
        let app = open()
        try await scan(try await mac.code(), with: app)
        let first = try await mac.phones
        try await scan(try await mac.code(), with: app)
        try await wait(for: "one phone") { try await mac.phones.count == 1 }
        let second = try await mac.phones
        XCTAssertNotEqual(first, second)
        try await assertItStays(app, as: second)
    }

    func testCancellingUnpairKeepsBothEnds() async throws {
        let app = open()
        try await scan(try await mac.code(), with: app)
        let before = try await mac.phones
        let asked = expectation(description: "Shows the question")
        SurePrompt.presenter = { prompt in
            XCTAssertFalse(prompt.ready)
            await prompt.load()
            XCTAssertTrue(prompt.facts.destructive)
            XCTAssertNotNil(prompt.facts.code)
            asked.fulfill()
            throw CancellationError()
        }
        await app.requestUnpair()
        await fulfillment(of: [asked], timeout: 2)
        XCTAssertTrue(open().isPaired)
        try await assertItStays(app, as: before)
    }

    func testIncomingLinkWaitsForConsentEvenForTheSameCode() async throws {
        let app = open(), link = try await mac.code()
        try await scan(link, with: app)
        let before = try await mac.phones
        let generation = app.pairingGeneration
        let asked = expectation(description: "Reviews a pairing link")
        SurePrompt.presenter = { _ in
            asked.fulfill()
            throw CancellationError()
        }
        app.handleIncomingURL(try XCTUnwrap(URL(string: link)))
        await fulfillment(of: [asked], timeout: 2)
        try await assertItStays(app, as: before)
        XCTAssertEqual(app.pairingGeneration, generation)
    }

    func testUnpairing() async throws {
        let app = open()
        try await scan(try await mac.code(), with: app)
        await app.requestUnpair()
        try await wait(for: "no phone") { try await mac.phones.isEmpty }
        XCTAssertFalse(app.isPaired)
        XCTAssertFalse(open().isPaired)
    }

    func testTakenBackOnTheMac() async throws {
        let app = open()
        try await scan(try await mac.code(), with: app)
        let phone = try await mac.phones[0]
        try await mac.ask("DELETE", "/api/devices/\(phone)")
        await app.refreshAll()
        guard case .unauthorized = app.connectionIssue else { return XCTFail("\(String(describing: app.connectionIssue))") }
        try await scan(try await mac.code(), with: app)
        try await assertItStays(app, as: try await mac.phones)
    }

    /// Paired before version 3: it says why it needs the code, the Mac hears it, and everything else stays.
    func testAPhoneFromBefore() async throws {
        mac.end()
        let key = String(repeating: "k", count: 43)
        mac = try await RealHelper(settings: ["token": key, "server_id": "mac-1"])
        let id = try await mac.newSession("From before")
        let file = FileKey(place: .session(id), path: "notes.txt")
        let folder = mac.folder.appendingPathComponent("Drafts")
        let drafts = FileDrafts(folder: folder)
        drafts.keep(.init(key: file, text: "unfinished", base: "", version: "first"))
        XCTAssertEqual(drafts.all(), [file])
        ColorStore(defaults: defaults).settings.accent = .teal
        try ConnectionConfigStore.save(ConnectionConfig(
            macName: "Studio", lanURL: mac.address, tailscaleURL: nil, token: key, activeRoute: .lan, serverID: "mac-1"
        ))
        let app = open()
        XCTAssertFalse(app.isPaired)
        XCTAssertEqual(app.macBefore?.name, "Studio")
        let calling = Task { await app.callMacBefore() }
        try await wait(for: "the Mac hears it") { try await mac.ask("GET", "/api/devices")["old_phone_here"] as? Bool == true }
        XCTAssertFalse(app.isMacBeforeOld)

        try await scan(try await mac.code(), with: app)
        XCTAssertNil(app.macBefore)
        await calling.value
        XCTAssertEqual(app.sessions.map(\.title), ["From before"])
        XCTAssertEqual(app.connectionConfig?.serverID, "mac-1")
        let told = try await mac.ask("GET", "/api/devices")
        XCTAssertEqual(told["paired_before"] as? Bool, false)

        // The app is closed and opened again.
        let again = open()
        XCTAssertTrue(again.isPaired)
        XCTAssertNil(again.macBefore)
        try await assertItStays(again, as: try await mac.phones)
        let session = try XCTUnwrap(again.sessions.first)
        XCTAssertEqual(session.id, id)
        let workspace = URL(fileURLWithPath: session.workspacePath)
        XCTAssertEqual(workspace.resolvingSymlinksInPath().path, mac.project.resolvingSymlinksInPath().path)
        XCTAssertEqual(FileDrafts(folder: folder).draft(for: file)?.text, "unfinished")
        XCTAssertEqual(ColorStore(defaults: defaults).settings.accent, .teal)

        let socket = SessionSocket(sessionID: id, apiClient: try XCTUnwrap(again.apiClient))
        socket.start()
        defer { socket.disconnect() }
        try await wait(for: "session connected") { socket.connectionState.isConnected }
        let sent = await socket.sendMessage(content: "After the scan", images: [])
        XCTAssertTrue(sent)
        try await wait(for: "the first message on the Mac") {
            let saved = try await mac.ask("GET", "/api/sessions/\(id)")
            return (saved["messages"] as? [[String: Any]])?.contains {
                $0["role"] as? String == "user" && $0["content"] as? String == "After the scan"
            } == true
        }
    }

    func testAnOpenFileOnThePhone() async throws {
        let id = try await mac.newSession("Files")
        let key = FileKey(place: .session(id), path: "notes.txt")
        try "on disk".write(to: mac.project.appendingPathComponent(key.path), atomically: true, encoding: .utf8)
        let app = open()
        try await scan(try await mac.code(), with: app)
        let socket = FilesSocket(try XCTUnwrap(app.apiClient))
        let news = await socket.news()
        var changed = false
        let reading = Task {
            for await event in news {
                if case .about(key, .changed) = event { changed = true }
            }
        }
        defer { reading.cancel() }
        await socket.watch([key: "older"])
        try await wait(for: "the version on the Mac") { changed }
        await socket.watch([:])
    }

    func testTheCodeOfAMacFromBefore() async throws {
        let old = "hypergravity://pair?lan=http%3A%2F%2F192.168.1.24%3A8765&token=\(String(repeating: "k", count: 43))&server_id=mac-1"
        let app = open()
        let problem = try await use(PairingModel()) { $0.use(link: old, appState: app) }
        XCTAssertEqual(problem, "Update Hypergravity on your computer, then scan the new QR code.")
        XCTAssertFalse(app.isPaired)
    }

    func testPairUpToThreeComputersSwitchAndUnpairOne() async throws {
        let second = try await RealHelper()
        let third = try await RealHelper()
        let fourth = try await RealHelper()
        defer {
            second.end()
            third.end()
            fourth.end()
        }

        let app = open()
        try await scan(try await mac.code(), with: app)
        XCTAssertEqual(app.pairedComputers.count, 1)
        XCTAssertTrue(app.canPairMoreComputers)

        // Pairing a 2nd computer keeps the 1st paired on its host and adds the 2nd.
        try await scan(try await second.code(), with: app)
        XCTAssertEqual(app.pairedComputers.count, 2)
        XCTAssertTrue(app.canPairMoreComputers)
        let macPhonesAfterSecond = try await mac.phones.count
        let secondPhonesAfterSecond = try await second.phones.count
        XCTAssertEqual(macPhonesAfterSecond, 1)
        XCTAssertEqual(secondPhonesAfterSecond, 1)

        // Pairing a 3rd computer reaches the 3-computer cap while keeping the first two intact.
        try await scan(try await third.code(), with: app)
        XCTAssertEqual(app.pairedComputers.count, 3)
        XCTAssertFalse(app.canPairMoreComputers)
        let macPhonesAfterThird = try await mac.phones.count
        let secondPhonesAfterThird = try await second.phones.count
        let thirdPhonesAfterThird = try await third.phones.count
        XCTAssertEqual(macPhonesAfterThird, 1)
        XCTAssertEqual(secondPhonesAfterThird, 1)
        XCTAssertEqual(thirdPhonesAfterThird, 1)

        // Pairing a 4th distinct computer is rejected cleanly without losing any of the 3.
        let fourthCode = try await fourth.code()
        let fourthProblem = try await use(PairingModel()) { $0.use(link: fourthCode, appState: app) }
        XCTAssertEqual(fourthProblem, Copy.Pairing.computerLimitReached(3))
        XCTAssertEqual(app.pairedComputers.count, 3)

        // Persistence across app restarts preserves all 3 computers and the active selection.
        let reopened = open()
        XCTAssertEqual(reopened.pairedComputers.count, 3)
        XCTAssertEqual(reopened.connectionConfig?.serverID, app.connectionConfig?.serverID)

        // Switching back to the 1st computer works and connects without unpairing the others.
        let firstConfig = try XCTUnwrap(reopened.pairedComputers.first)
        reopened.switchComputer(to: firstConfig)
        try await wait(for: "switched computer connects") { reopened.isConnected }
        XCTAssertEqual(reopened.connectionConfig?.serverID, firstConfig.serverID)
        let thirdPhonesAfterSwitch = try await third.phones.count
        XCTAssertEqual(thirdPhonesAfterSwitch, 1)

        // Unpairing only the active computer switches to a remaining computer instead of logging out.
        await reopened.requestUnpair()
        try await wait(for: "removed first computer") { try await self.mac.phones.isEmpty }
        XCTAssertTrue(reopened.isPaired)
        XCTAssertEqual(reopened.pairedComputers.count, 2)
        XCTAssertTrue(reopened.canPairMoreComputers)
        let secondPhonesAfterUnpair = try await second.phones.count
        let thirdPhonesAfterUnpair = try await third.phones.count
        XCTAssertEqual(secondPhonesAfterUnpair, 1)
        XCTAssertEqual(thirdPhonesAfterUnpair, 1)
    }

    /// Running phone tests on macOS must not write or clear `push_keys` in the login Keychain.
    func testPairingLeavesMacPushKeyStoreUntouched() async throws {
        let before = PushKeyStore.load()
        try ConnectionConfigStore.save(ConnectionConfig(
            macName: "Studio", lanURL: mac.address, tailscaleURL: nil, token: String(repeating: "k", count: 43), activeRoute: .lan, serverID: "mac-1"
        ))
        let legacy = open()
        XCTAssertEqual(PushKeyStore.load(), before)

        try await scan(try await mac.code(), with: legacy)
        XCTAssertEqual(PushKeyStore.load(), before)

        let reopened = open()
        XCTAssertEqual(PushKeyStore.load(), before)
        reopened.sceneDidBecomeActive()
        XCTAssertEqual(PushKeyStore.load(), before)

        await reopened.requestUnpair()
        try await wait(for: "no phone") { try await mac.phones.isEmpty }
        XCTAssertEqual(PushKeyStore.load(), before)
    }
}
