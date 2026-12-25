import XCTest

/// The lists, words and choices of the Mac app, without any window.
@MainActor
final class ModelTests: XCTestCase {
    private func session(
        _ id: String, updated: String = "2026-01-02T10:00:00Z", active: Bool = false,
        state: AgentState = .idle, approval: Bool = false, question: Bool = false, title: String? = nil
    ) -> SessionSummary {
        let json: [String: Any] = [
            "id": id, "title": title ?? id, "workspace_path": "/Users/someone/work/field-notes",
            "model_id": "coder-30b", "reasoning_effort": "medium", "agent_mode": "agent",
            "sandbox_policy": "workspace", "context_length": 32768, "auto_approve": false,
            "plan_steps": [], "created_at": updated, "updated_at": updated, "message_count": 1,
            "has_pending_approval": approval, "has_pending_question": question,
            "is_active": active, "active_state": state.rawValue,
        ]
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(SessionSummary.self, from: data)
    }

    private func approval(_ id: String, session: String, command: String? = nil, sandboxed: Bool? = true) -> ApprovalRequest {
        var json: [String: Any] = [
            "id": id, "session_id": session, "tool_call_id": "call", "summary": "", "created_at": "",
            "tool_name": command == nil ? "edit_file" : "run_command",
            "arguments_json": command == nil ? #"{"path": "notes/reader.py"}"# : "{}",
            "diff_preview": command == nil ? "@@ -1 +1 @@\n-a\n+b\n" : "",
        ]
        if let command { json["command"] = command }
        if let sandboxed { json["sandboxed"] = sandboxed }
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(ApprovalRequest.self, from: data)
    }

    // MARK: - Lists

    func testSessionsAreGroupedByWhatTheyNeed() {
        let groups = SessionGroups([
            session("old", updated: "2026-01-01T10:00:00Z"),
            session("new", updated: "2026-01-02T10:00:00Z"),
            session("busy", active: true, state: .thinking),
            session("waits", active: true, state: .waitingApproval, approval: true),
        ])
        XCTAssertEqual(groups.waiting.map(\.id), ["waits"])
        XCTAssertEqual(groups[.working].map(\.id), ["busy"])
        XCTAssertEqual(groups[.done].map(\.id), ["new", "old"])
        XCTAssertEqual(groups.all.map(\.id), ["waits", "busy", "new", "old"])
    }

    func testTheNextWaitingSessionGoesRound() {
        let groups = SessionGroups([
            session("a", updated: "2026-01-03T10:00:00Z", approval: true),
            session("b", updated: "2026-01-02T10:00:00Z", question: true),
            session("c"),
        ])
        XCTAssertEqual(groups.nextWaiting(after: nil)?.id, "a")
        XCTAssertEqual(groups.nextWaiting(after: "a")?.id, "b")
        XCTAssertEqual(groups.nextWaiting(after: "b")?.id, "a")
        XCTAssertEqual(groups.nextWaiting(after: "c")?.id, "a")
        XCTAssertNil(SessionGroups([session("c")]).nextWaiting(after: "c"))
    }

    func testSearchLooksInTitleAndFolder() {
        let one = session("1", title: "Café menu importer")
        XCTAssertTrue(SessionWords.matches(one, "cafe import"))
        XCTAssertTrue(SessionWords.matches(one, "field"))
        XCTAssertTrue(SessionWords.matches(one, " "))
        XCTAssertFalse(SessionWords.matches(one, "cafe harbor"))
    }

    func testTheListSaysWhenWorkStoppedBeforeItWasOver() {
        var stopped = session("s")
        stopped.lastRun = LastRun(outcome: .stopped)
        XCTAssertEqual(stopped.mark, .unfinished)
        XCTAssertEqual(SessionLine(stopped).plain, "field-notes, stopped by you")
        var done = session("d")
        done.lastRun = LastRun(outcome: .completed)
        XCTAssertEqual(done.mark, .done)
        XCTAssertEqual(SessionLine(done).plain, "field-notes, done")
        XCTAssertEqual(session("w", active: true, state: .streaming).mark, .working)
        XCTAssertEqual(session("a", approval: true).mark, .waiting)
    }

    // MARK: - Opening with the Mac

    /// Stands in for macOS, which must not be touched by a test.
    private final class PretendMac {
        var state = LoginItem.State.off
        var answer = LoginItem.State.on
        var refuses = false
        var openedSettings = 0

        struct Refused: Error {}

        var keeper: LoginItem.Keeper {
            LoginItem.Keeper(
                read: { self.state },
                add: {
                    if self.refuses { throw Refused() }
                    self.state = self.answer
                },
                remove: { self.state = .off },
                openSettings: { self.openedSettings += 1 }
            )
        }
    }

    func testOpeningWithTheMacGoesOnAndOff() {
        let mac = PretendMac()
        let login = LoginItem(keeper: mac.keeper)
        XCTAssertFalse(login.isOn)
        login.set(true)
        XCTAssertTrue(login.isOn)
        XCTAssertNil(login.problem)
        login.set(false)
        XCTAssertEqual(login.state, .off)
    }

    func testMacOSMayWantAYesFirst() {
        let mac = PretendMac()
        mac.answer = .needsApproval
        let login = LoginItem(keeper: mac.keeper)
        login.set(true)
        // Not on yet, and it does not claim to be.
        XCTAssertFalse(login.isOn)
        XCTAssertEqual(login.state, .needsApproval)
        login.openSettings()
        XCTAssertEqual(mac.openedSettings, 1)
        mac.state = .on
        login.look()
        XCTAssertTrue(login.isOn)
    }

    func testARefusalIsSaidAndGoneOnceItWorks() {
        let mac = PretendMac()
        mac.refuses = true
        let login = LoginItem(keeper: mac.keeper)
        login.set(true)
        XCTAssertFalse(login.isOn)
        XCTAssertNotNil(login.problem)
        mac.refuses = false
        login.set(true)
        XCTAssertTrue(login.isOn)
        XCTAssertNil(login.problem)
    }

    func testTheWelcomeAndTheHintsAreShownOnce() throws {
        let name = "hypergravity.tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        let first = Preferences(defaults: defaults)
        XCTAssertFalse(first.isWelcomed || first.knowsMenuBar || first.hidesReachHint)
        first.isWelcomed = true
        first.knowsMenuBar = true
        first.hidesReachHint = true
        let second = Preferences(defaults: defaults)
        XCTAssertTrue(second.isWelcomed && second.knowsMenuBar && second.hidesReachHint)
    }

    // MARK: - News

    func testNewsAreGivenOnceAndNotForWhatWasThere() {
        let before = session("s", active: true, state: .thinking)
        let waiting = session("s", active: true, state: .waitingApproval, approval: true)
        let ask = approval("p", session: "s", command: "make test")

        XCTAssertEqual(
            SessionNews.between(old: [before], new: [waiting], known: [], approvals: [ask], questions: []),
            [.approval(waiting, ask)]
        )
        XCTAssertEqual(
            SessionNews.between(old: [waiting], new: [waiting], known: ["p"], approvals: [ask], questions: []), []
        )
        let done = session("s")
        XCTAssertEqual(SessionNews.between(old: [before], new: [done], known: [], approvals: [], questions: []), [.done(done)])
        XCTAssertEqual(SessionNews.between(old: [done], new: [done], known: [], approvals: [], questions: []), [])
        XCTAssertEqual(
            SessionNews.between(old: [before], new: [done], known: [], approvals: [], questions: [], isAfterLoss: true), [.cutOff(done)]
        )
        XCTAssertEqual(SessionNews.between(old: [], new: [done], known: [], approvals: [], questions: []), [])
    }

    func testOnlyAShortSafeCommandIsOfferedInANotification() {
        XCTAssertTrue(approval("1", session: "s", command: "make test").fitsInNotification)
        XCTAssertFalse(approval("2", session: "s", command: "make test", sandboxed: false).fitsInNotification)
        XCTAssertFalse(approval("3", session: "s", command: "make test", sandboxed: nil).fitsInNotification)
        XCTAssertFalse(approval("4", session: "s", command: "make\nrm -r build").fitsInNotification)
        XCTAssertFalse(approval("5", session: "s", command: String(repeating: "x", count: 81)).fitsInNotification)
        XCTAssertFalse(approval("6", session: "s").fitsInNotification)
    }

    // MARK: - Pairing

    func testTheLinkCanBeReadByThePhone() throws {
        let addresses = PairingAddresses(
            lanURL: "http://192.168.1.24:8765", tailscaleURL: nil, relayURL: "https://relay.example", hostname: "Work & Play"
        )
        let key = Data(repeating: 7, count: 32).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
        let settings = SavedSettings(
            port: 8765, token: "a+b/c=d", serverID: "mac-1", relayURL: nil, relayRoom: "room-0123456789abcdef", relayKey: key
        )
        let link = PairingLink.make(addresses, settings)
        let config = try XCTUnwrap(ConnectionConfig.parsePairingURI(link))
        XCTAssertEqual(config.token, "a+b/c=d")
        XCTAssertEqual(config.macName, "Work & Play")
        XCTAssertEqual(config.lanURL, "http://192.168.1.24:8765")
        XCTAssertEqual(config.serverID, "mac-1")
        XCTAssertEqual(config.wormholeURL, "https://relay.example")
        XCTAssertEqual(config.wormholeKey, key)
    }

    func testWithoutTheRelayTheLinkHoldsNoKey() {
        let settings = SavedSettings(port: 1, token: "t", serverID: "s", relayURL: nil, relayRoom: "room", relayKey: "secret")
        let addresses = PairingAddresses(lanURL: "http://10.0.0.2:1", tailscaleURL: nil, relayURL: nil, hostname: "Mac")
        XCTAssertFalse(PairingLink.make(addresses, settings).contains("secret"))
    }

    func testTheCodeIsSquareAndHasItsThreeCorners() throws {
        let code = try XCTUnwrap(QRCode(String(repeating: "hypergravity://pair?", count: 12)))
        let side = code.modules.count
        XCTAssertTrue(code.modules.allSatisfy { $0.count == side })
        XCTAssertEqual((side - 17) % 4, 0)
        // Each corner mark starts with seven dark modules; the last corner has none.
        XCTAssertTrue(code.modules[0][0..<7].allSatisfy { $0 })
        XCTAssertTrue(code.modules[0][(side - 7)...].allSatisfy { $0 })
        XCTAssertTrue(code.modules[side - 1][0..<7].allSatisfy { $0 })
        XCTAssertFalse(code.modules[0][7])
    }

    // MARK: - LM Studio

    func testWhatIsMissingIsNamed() throws {
        func status(online: Bool, loaded: [String] = []) throws -> ServerStatus {
            let json: [String: Any] = ["hostname": "Mac", "lm_studio_online": online, "loaded_models": loaded]
            return try JSONDecoder().decode(ServerStatus.self, from: JSONSerialization.data(withJSONObject: json))
        }
        let model = ModelInfo(id: "coder-30b", displayName: "Coder 30B")
        XCTAssertEqual(ModelServer.read(status: nil, models: [], address: nil, isInstalled: true), .unknown)
        XCTAssertEqual(ModelServer.read(status: try status(online: false), models: [], address: nil, isInstalled: false), .notInstalled)
        XCTAssertEqual(ModelServer.read(status: try status(online: false), models: [], address: "http://127.0.0.1:1234", isInstalled: true), .closed)
        XCTAssertEqual(ModelServer.read(status: try status(online: false), models: [], address: "http://10.0.0.9:1234", isInstalled: false), .farAway("10.0.0.9"))
        XCTAssertEqual(ModelServer.read(status: try status(online: true), models: [], address: nil, isInstalled: true), .noModels)
        XCTAssertEqual(ModelServer.read(status: try status(online: true), models: [model], address: nil, isInstalled: true), .noneLoaded)
        XCTAssertEqual(ModelServer.read(status: try status(online: true, loaded: ["coder-30b"]), models: [model], address: nil, isInstalled: true), .ready)
    }

    // MARK: - The window

    func testAFileChangeOpensOnceAndACommandDoesNot() {
        let window = WindowModel()
        window.show("s")
        window.waits(approval("run", session: "s", command: "make test"))
        XCTAssertFalse(window.hasSide)

        let change = approval("change", session: "s")
        window.waits(change)
        XCTAssertEqual(window.openApproval, "change")
        window.closeSide()
        window.waits(change)
        XCTAssertNil(window.openApproval)
        window.look(at: change)
        XCTAssertEqual(window.openApproval, "change")
        window.waits(nil)
        XCTAssertFalse(window.hasSide)

        window.waits(approval("other", session: "elsewhere"))
        XCTAssertFalse(window.hasSide)
    }

    func testAKeyAnswersOnlyWhatHasBeenSeen() {
        let window = WindowModel()
        window.show("s")
        let start = ContinuousClock.now
        let change = approval("change", session: "s")
        XCTAssertFalse(window.hasSeen(change, now: start + .seconds(5)))
        window.waits(change)
        XCTAssertFalse(window.hasSeen(change, now: start))
        XCTAssertTrue(window.hasSeen(change, now: start + .seconds(5)))
        // The next one starts anew.
        let next = approval("next", session: "s")
        XCTAssertFalse(window.hasSeen(next, now: start + .seconds(5)))

        // The card shows only the first line of a long command.
        let long = approval("long", session: "s", command: "make\nrm -r build")
        window.waits(long)
        XCTAssertFalse(window.hasSeen(long, now: start + .seconds(5)))
        window.look(at: long)
        XCTAssertTrue(window.hasSeen(long, now: .now + .seconds(5)))
    }

    func testWhatIsInSightCanBeAnswered() {
        let window = WindowModel()
        window.show("s")
        let long = approval("long", session: "s", command: "make\nrm -r build")
        window.waits(long)
        XCTAssertFalse(window.canAnswer(long))
        window.box(of: "long", isInSight: true)
        XCTAssertTrue(window.canAnswer(long))
        XCTAssertTrue(window.hasSeen(long, now: .now + .seconds(5)))
        // Another box that leaves the page has nothing to say about this one.
        window.box(of: "before", isInSight: false)
        XCTAssertTrue(window.canAnswer(long))
        window.box(of: "long", isInSight: false)
        XCTAssertFalse(window.canAnswer(long))
        XCTAssertFalse(window.hasSeen(long, now: .now + .seconds(5)))

        // Characters that do not show are never waved through from the conversation.
        let odd = approval("odd", session: "s", command: "make \u{202E}tset")
        window.waits(odd)
        window.box(of: "odd", isInSight: true)
        XCTAssertFalse(window.canAnswer(odd))
        window.look(at: odd)
        XCTAssertTrue(window.canAnswer(odd))
    }

    func testAPageOpensInPlaceOfAnApprovalWhichThenStaysAway() {
        let window = WindowModel()
        window.show("s")
        let change = approval("change", session: "s")
        window.waits(change)
        window.open(.checks)
        XCTAssertNil(window.openApproval)
        XCTAssertEqual(window.side, .checks)
        window.waits(change)
        XCTAssertNil(window.openApproval)
        window.toggle(.checks)
        XCTAssertNil(window.side)
    }

    func testPagesAboutTheWorkDoNotFollowIntoAnotherSession() {
        let window = WindowModel()
        window.show("a")
        window.open(.main)
        window.gitForm = .pullRequest
        window.show("a")
        XCTAssertEqual(window.side, .main)
        window.show("b")
        XCTAssertNil(window.side)
        XCTAssertEqual(window.gitForm, .commit)
        window.open(.files)
        window.show("a")
        XCTAssertEqual(window.side, .files)
    }

    func testTheTabsAreThoseThatHaveSomethingToShow() {
        XCTAssertEqual(WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false), [.changes, .files])
        XCTAssertEqual(WindowModel.Side.tabs(open: .files, hasPlan: true, hasChecks: true), [.changes, .checks, .files, .plan])
        XCTAssertEqual(WindowModel.Side.tabs(open: .clash, hasPlan: false, hasChecks: true), [.changes, .checks, .files, .clash])
        XCTAssertEqual(WindowModel.Side.tabs(open: .plan, hasPlan: false, hasChecks: false), [.changes, .files, .plan])
    }

    func testTheWidthIsShared() {
        let small = WindowSpace(width: 720, showsSidebar: true, hasSide: true, wanted: 420)
        XCTAssertTrue(small.sideCovers)
        XCTAssertEqual(small.side, 460)
        let large = WindowSpace(width: 1400, showsSidebar: true, hasSide: true, wanted: 420)
        XCTAssertFalse(large.sideCovers)
        XCTAssertEqual(large.side, 420)
        XCTAssertEqual(WindowSpace(width: 1400, showsSidebar: true, hasSide: true, wanted: 5000).side, 700)
        XCTAssertEqual(WindowSpace(width: 1400, showsSidebar: true, hasSide: true, wanted: 10).side, 360)
        XCTAssertEqual(WindowSpace(width: 1000, showsSidebar: true, hasSide: false, wanted: 420).side, 0)
    }

    // MARK: - Keys and choices

    func testNoTwoCommandsShareAKey() {
        let keys = AppCommand.allCases.map(\.keys) + (1...9).map { "⌘\($0)" }
        XCTAssertEqual(Set(keys).count, keys.count)
    }

    func testEveryCommandIsOnTheKeyboardPageOnce() {
        let listed = AppCommand.Group.allCases.flatMap(\.commands)
        XCTAssertEqual(listed.count, AppCommand.allCases.count)
        XCTAssertEqual(Set(listed), Set(AppCommand.allCases))
    }

    func testChoicesAreKeptButAutoIsNot() throws {
        // Always the same name: macOS keeps an empty file for each.
        let name = "net.oovra.hypergravity.mac.tests.choices"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defaults.removePersistentDomain(forName: name)
        defer { defaults.removePersistentDomain(forName: name) }

        let first = Preferences(defaults: defaults)
        XCTAssertFalse(first.hasQuickQuestion)
        XCTAssertTrue(first.keepsAwake)
        first.hasQuickQuestion = true
        first.keepsAwake = false
        first.quickQuestionKey = KeyChoice(code: 5, modifiers: NSEvent.ModifierFlags.control.rawValue, character: "g")
        first.lastMode = .auto
        first.used(folder: "/a")
        first.used(folder: "/b")
        first.used(folder: "/a")

        let second = Preferences(defaults: defaults)
        XCTAssertTrue(second.hasQuickQuestion)
        XCTAssertFalse(second.keepsAwake)
        XCTAssertEqual(second.quickQuestionKey.text, "⌃G")
        XCTAssertEqual(second.lastMode, .agent)
        XCTAssertEqual(second.recentFolders, ["/a", "/b"])
    }

    func testTheFirstPortCanBeChosen() {
        XCTAssertEqual(SavedSettings.firstPort([:]), 8765)
        XCTAssertEqual(SavedSettings.firstPort(["HYPERGRAVITY_PORT": "18765"]), 18765)
        XCTAssertEqual(SavedSettings.firstPort(["HYPERGRAVITY_PORT": "none"]), 8765)
    }

    func testKeepingAwakeCanBeTakenBack() {
        let awake = KeepAwake()
        awake.update(true)
        XCTAssertTrue(awake.isHeld)
        awake.update(false)
        XCTAssertFalse(awake.isHeld)
    }
}
