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
        // Launch and old-phone pairing no longer wait for `isWelcomed`.
        XCTAssertEqual(
            LaunchPolicy.launchAction(isLoginLaunch: false, showsMenuBarItem: true, hasWindows: false),
            .openMain
        )
        XCTAssertTrue(LaunchPolicy.shouldOfferPairingForOldPhone(hasShownNewCode: first.hasShownNewCode))
        first.isWelcomed = true
        first.knowsMenuBar = true
        first.hidesReachHint = true
        let second = Preferences(defaults: defaults)
        XCTAssertTrue(second.isWelcomed && second.knowsMenuBar && second.hidesReachHint)
    }

    func testLaunchPolicyOpensMainAndOffersOldPhoneWithoutWelcome() {
        XCTAssertEqual(
            LaunchPolicy.launchAction(isLoginLaunch: false, showsMenuBarItem: true, hasWindows: false),
            .openMain
        )
        XCTAssertEqual(
            LaunchPolicy.launchAction(isLoginLaunch: false, showsMenuBarItem: false, hasWindows: false),
            .openMain
        )
        XCTAssertEqual(
            LaunchPolicy.launchAction(isLoginLaunch: true, showsMenuBarItem: true, hasWindows: false),
            .stayInMenuBar
        )
        XCTAssertEqual(
            LaunchPolicy.launchAction(isLoginLaunch: true, showsMenuBarItem: false, hasWindows: false),
            .openMain
        )
        XCTAssertEqual(
            LaunchPolicy.launchAction(isLoginLaunch: false, showsMenuBarItem: true, hasWindows: true),
            .none
        )
        XCTAssertTrue(LaunchPolicy.shouldOfferPairingForOldPhone(hasShownNewCode: false))
        XCTAssertFalse(LaunchPolicy.shouldOfferPairingForOldPhone(hasShownNewCode: true))
    }

    // MARK: - First start

    private func makeApp() throws -> (AppModel, UserDefaults, String) {
        let name = "hypergravity.tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        return (app, defaults, name)
    }

    private func localModel(_ id: String, state: ModelState, fits: Bool = true, line: String? = nil) -> ModelInfo {
        ModelInfo(id: id, displayName: id, fitsInMemory: fits, state: state, line: line)
    }

    func testAppModelMergeFoldersAndWorkerEligibility() {
        let sessions = [
            session("old", updated: "2026-01-01T10:00:00Z"),
            session("new", updated: "2026-01-02T10:00:00Z"),
        ]
        let suggested = (0..<210).map { SuggestedFolder(path: "/Users/sam/Developer/proj-\($0)") }
        let merged = AppModel.mergeFolders(
            recent: ["/Users/sam/Developer/recent"],
            sessions: sessions,
            suggested: suggested
        )
        XCTAssertEqual(merged.count, FirstStartState.maxFolders)
        XCTAssertEqual(merged.first, "/Users/sam/Developer/recent")
        XCTAssertEqual(merged[1], "/Users/someone/work/field-notes")
        XCTAssertEqual(Set(merged).count, merged.count)

        let ready = localModel("qwen-ready", state: .ready)
        let loaded = localModel("qwen-loaded", state: .loaded)
        let downloading = localModel("qwen-dl", state: .downloading)
        let incomplete = localModel("qwen-inc", state: .incomplete)
        let driveMissing = localModel("qwen-drive", state: .driveMissing)
        let tooLarge = localModel("qwen-big", state: .ready, fits: false)
        let claudeReady = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let claudeSignedOut = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)

        XCTAssertTrue(AppModel.isWorkerStartable(Worker(agentID: "claude", modelID: Worker.anyModel), models: []))
        XCTAssertTrue(AppModel.isWorkerStartable(claudeReady.worker, models: [], agents: [claudeReady]))
        XCTAssertFalse(AppModel.isWorkerStartable(claudeReady.worker, models: [], agents: [claudeSignedOut]))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(agentID: "codex", modelID: Worker.anyModel), models: [], agents: [claudeReady]))
        XCTAssertTrue(AppModel.isWorkerStartable(Worker(modelID: "qwen-ready"), models: [ready]))
        XCTAssertTrue(AppModel.isWorkerStartable(Worker(modelID: "qwen-loaded"), models: [loaded]))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(modelID: "qwen-gone"), models: [ready], modelsLoaded: true))
        XCTAssertTrue(AppModel.isWorkerStartable(Worker(modelID: "qwen-gone"), models: [ready], modelsLoaded: false))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(modelID: "download:d1"), models: [ready], modelsLoaded: false))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(modelID: "qwen-dl"), models: [downloading]))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(modelID: "qwen-inc"), models: [incomplete]))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(modelID: "qwen-drive"), models: [driveMissing]))
        XCTAssertFalse(AppModel.isWorkerStartable(Worker(modelID: "qwen-big"), models: [tooLarge]))
    }

    func testAppModelChooseSuggestedWorkerFollowsFirstStartPriority() {
        let ready = localModel("qwen-ready", state: .ready)
        let defaultReady = localModel("qwen-default", state: .ready)
        let loaded = localModel("qwen-loaded", state: .loaded)
        let downloading = localModel("qwen-dl", state: .downloading)
        let placeholder = localModel("download:d9", state: .ready)
        let driveMissing = localModel("qwen-drive", state: .driveMissing)
        let ineligible = [downloading, placeholder, driveMissing]

        let claude = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let codex = AgentInfo(id: "codex", name: "Codex", state: .ready)
        let antigravity = AgentInfo(id: "antigravity", name: "Antigravity", state: .ready)
        let signedOutClaude = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)

        var lastDownload = session("s1", updated: "2026-12-25T10:00:00Z")
        lastDownload.worker = Worker(modelID: "qwen-dl")
        XCTAssertEqual(
            AppModel.chooseSuggestedWorker(
                sessions: [lastDownload],
                agents: [antigravity, codex, claude],
                models: ineligible + [loaded, ready]
            ),
            Worker(modelID: "qwen-loaded")
        )
        XCTAssertEqual(
            AppModel.chooseSuggestedWorker(
                sessions: [],
                agents: [antigravity, codex, claude],
                models: ineligible + [ready]
            ),
            claude.worker
        )
        XCTAssertEqual(
            AppModel.chooseSuggestedWorker(
                sessions: [],
                agents: [signedOutClaude],
                models: ineligible + [ready, defaultReady],
                defaultModelID: "qwen-default"
            ),
            Worker(modelID: "qwen-default")
        )
        XCTAssertNil(
            AppModel.chooseSuggestedWorker(
                sessions: [],
                agents: [signedOutClaude],
                models: ineligible
            )
        )
    }

    func testWindowModelStartEligibilityAndQueuedStartLifecycle() throws {
        let (app, defaults, name) = try makeApp()
        defer { defaults.removePersistentDomain(forName: name) }
        let window = WindowModel()

        XCTAssertEqual(app.firstStartLayout, .loading)

        let running = ModelDownload(id: "d1", repo: "org/qwen-9b", variant: "4bit", displayName: "Qwen3.5 9B", state: .running)
        let paused = ModelDownload(id: "d1", repo: "org/qwen-9b", variant: "4bit", displayName: "Qwen3.5 9B", state: .paused)
        let failed = ModelDownload(id: "d1", repo: "org/qwen-9b", variant: "4bit", displayName: "Qwen3.5 9B", state: .failed)
        let donePlaceholder = ModelDownload(
            id: "d1", repo: "org/qwen-9b", variant: "4bit", displayName: "Qwen3.5 9B", state: .done, modelID: "download:d1"
        )
        let doneArrived = ModelDownload(
            id: "d1", repo: "org/qwen-9b", variant: "4bit", displayName: "Qwen3.5 9B", state: .done, modelID: "qwen-9b"
        )
        let helper = ModelDownload(id: "h1", repo: "org/helper", displayName: "Helper", state: .running, helperOf: "m1")
        let claude = Worker(agentID: "claude", modelID: Worker.anyModel)
        let claudeReady = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let claudeSignedOut = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)
        let readyModel = localModel("qwen-9b", state: .ready)

        // Cannot send with an empty draft or no eligible worker or download.
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: nil, selectedDownload: nil, models: [], isConnected: true))
        window.new.text = "Use sk_test_1234567890abcdefghij"
        window.new.folder = "/Users/sam/Developer/harbor-api"
        window.new.worker = Worker(modelID: "download:d1")
        window.new.pictures = ["data:image/jpeg;base64,abc"]
        window.new.ownCopy = true
        window.new.sandbox = .readOnly
        window.new.effort = .high
        window.new.contextLength = 32_768
        window.new.approvesAll = true
        window.new.mode = .auto

        XCTAssertFalse(window.autoConfirmedForStart)
        XCTAssertTrue(window.canSendFromStart(suggestedWorker: nil, selectedDownload: running, models: [], isConnected: true))
        XCTAssertTrue(window.canSendFromStart(suggestedWorker: nil, selectedDownload: paused, models: [], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: nil, selectedDownload: failed, models: [], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: nil, selectedDownload: helper, models: [], isConnected: true))
        XCTAssertTrue(window.canSendFromStart(suggestedWorker: claude, selectedDownload: nil, models: [], agents: [claudeReady], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: claude, selectedDownload: nil, models: [], agents: [claudeSignedOut], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: Worker(modelID: "missing"), selectedDownload: nil, models: [readyModel], isConnected: true))

        // Key check runs before Auto confirmation.
        XCTAssertEqual(window.armQueuedStart(download: running, app: app), .needsKeyReview)
        XCTAssertNil(window.queuedStart)
        XCTAssertNil(window.ask)

        window.keys.leave(window.new.text)
        XCTAssertEqual(window.armQueuedStart(download: running, app: app), .needsAutoConfirmation)
        XCTAssertEqual(window.ask, .auto(nil))
        XCTAssertNil(window.queuedStart)

        // Editing text while Auto sheet is open does not confirm, and Cancel clears the pending ID.
        window.new.text += "!"
        XCTAssertFalse(window.autoConfirmedForStart)
        window.ask = nil
        XCTAssertNil(window.takePendingAutoDownloadID(ifConfirmed: true))
        window.new.text = "Use sk_test_1234567890abcdefghij"
        window.keys.leave(window.new.text)

        // Re-assigning `.auto` while the sheet is open (as AskView does) confirms even without a mode change.
        XCTAssertEqual(window.armQueuedStart(download: running, app: app), .needsAutoConfirmation)
        window.new.mode = .auto
        XCTAssertTrue(window.autoConfirmedForStart)
        XCTAssertEqual(window.takePendingAutoDownloadID(ifConfirmed: true), "d1")
        XCTAssertNil(window.takePendingAutoDownloadID(ifConfirmed: true))
        window.ask = nil

        guard case let .armed(armed) = window.armQueuedStart(download: running, app: app) else {
            XCTFail("Expected QueuedStart to arm after key review and Auto confirmation")
            return
        }
        XCTAssertEqual(armed.downloadID, "d1")
        XCTAssertEqual(armed.draft.pictures, ["data:image/jpeg;base64,abc"])
        XCTAssertTrue(armed.draft.ownCopy)
        XCTAssertEqual(armed.draft.sandbox, .readOnly)
        XCTAssertEqual(armed.draft.effort, .high)
        XCTAssertEqual(armed.draft.contextLength, 32_768)
        XCTAssertTrue(armed.draft.approvesAll)
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: nil, selectedDownload: running, models: [], isConnected: true))

        // Direct Return send while queuedStart is armed does nothing and sets no error.
        window.send(now: false, app)
        XCTAssertNotNil(window.queuedStart)
        XCTAssertNil(app.problem)

        // Pause updates status without clearing the armed start.
        window.advanceQueuedStart(downloads: [paused], models: [], app: app)
        XCTAssertEqual(window.queuedStart?.isPaused, true)

        // Done with synthetic download ID or absent download before first fetch keeps waiting.
        window.advanceQueuedStart(
            downloads: [donePlaceholder],
            models: [localModel("download:d1", state: .ready)],
            app: app
        )
        XCTAssertNotNil(window.queuedStart)
        window.advanceQueuedStart(downloads: [], models: [], hasLoadedDownloads: false, app: app)
        XCTAssertNotNil(window.queuedStart)
        XCTAssertFalse(window.isStarting)

        // Vanished download after downloads loaded cancels, clears placeholder, and keeps full draft.
        window.advanceQueuedStart(downloads: [], models: [], hasLoadedDownloads: true, app: app)
        XCTAssertNil(window.queuedStart)
        XCTAssertNil(window.new.worker)
        XCTAssertEqual(window.new.text, "Use sk_test_1234567890abcdefghij")
        XCTAssertEqual(window.new.pictures, ["data:image/jpeg;base64,abc"])
        XCTAssertEqual(window.new.folder, "/Users/sam/Developer/harbor-api")
        XCTAssertEqual(window.new.mode, .auto)
        XCTAssertTrue(window.new.ownCopy)
        XCTAssertEqual(window.new.sandbox, .readOnly)
        XCTAssertEqual(window.new.effort, .high)
        XCTAssertEqual(window.new.contextLength, 32_768)
        XCTAssertTrue(window.new.approvesAll)
        XCTAssertEqual(app.problem, "Session not started because Qwen3.5 9B didn’t finish downloading.")

        // Failed download also cancels and keeps draft intact.
        window.new.worker = Worker(modelID: "download:d1")
        _ = window.armQueuedStart(download: running, app: app, autoConfirmed: true)
        window.advanceQueuedStart(downloads: [failed], models: [], app: app)
        XCTAssertNil(window.queuedStart)
        XCTAssertNil(window.new.worker)
        XCTAssertEqual(app.problem, "Session not started because Qwen3.5 9B didn’t finish downloading.")

        // Failure while starting preserves edits typed in flight and only replaces the placeholder worker.
        var editedDraft = window.new
        editedDraft.worker = Worker(modelID: "download:d1")
        editedDraft.text = "Edited while starting"
        WindowModel.applyQueuedStartFailure(
            to: &editedDraft,
            placeholderWorker: Worker(modelID: "download:d1"),
            arrivedWorker: Worker(modelID: "qwen-9b")
        )
        XCTAssertEqual(editedDraft.text, "Edited while starting")
        XCTAssertEqual(editedDraft.worker, Worker(modelID: "qwen-9b"))
        editedDraft.worker = claude
        WindowModel.applyQueuedStartFailure(
            to: &editedDraft,
            placeholderWorker: Worker(modelID: "download:d1"),
            arrivedWorker: Worker(modelID: "qwen-9b")
        )
        XCTAssertEqual(editedDraft.worker, claude)

        // Selected download placeholder resolves vanished, cancelled, and arrived states.
        XCTAssertEqual(
            WindowModel.resolveSelectedDownloadWorker(
                worker: Worker(modelID: "download:d1"),
                downloads: [],
                cancelledDownloadIDs: [],
                models: [],
                hasLoadedDownloads: false,
                fallbackName: "Qwen3.5 9B"
            ),
            .keep
        )
        XCTAssertEqual(
            WindowModel.resolveSelectedDownloadWorker(
                worker: Worker(modelID: "download:d1"),
                downloads: [],
                cancelledDownloadIDs: [],
                models: [],
                hasLoadedDownloads: true,
                fallbackName: "Qwen3.5 9B"
            ),
            .clear(reason: "Session not started because Qwen3.5 9B didn’t finish downloading.")
        )
        XCTAssertEqual(
            WindowModel.resolveSelectedDownloadWorker(
                worker: Worker(modelID: "download:d1"),
                downloads: [doneArrived],
                cancelledDownloadIDs: [],
                models: [readyModel],
                hasLoadedDownloads: true,
                fallbackName: "Qwen3.5 9B"
            ),
            .promote(Worker(modelID: "qwen-9b"))
        )
        let linkedReady = ModelInfo(id: "qwen-9b", displayName: "Qwen3.5 9B", state: .ready, downloadID: "d1")
        XCTAssertEqual(
            WindowModel.resolveSelectedDownloadWorker(
                worker: Worker(modelID: "download:d1"),
                downloads: [],
                cancelledDownloadIDs: [],
                models: [linkedReady],
                hasLoadedDownloads: true,
                fallbackName: "Qwen3.5 9B"
            ),
            .promote(Worker(modelID: "qwen-9b"))
        )

        // Editing text, folder, or worker disarms while keeping edits intact.
        window.new.worker = Worker(modelID: "download:d1")
        _ = window.armQueuedStart(download: running, app: app, autoConfirmed: true)
        XCTAssertNotNil(window.queuedStart)
        window.new.text += " now"
        window.disarmQueuedStartIfNeeded(fallbackFolder: nil)
        XCTAssertNil(window.queuedStart)
        XCTAssertTrue(window.new.text.hasSuffix(" now"))

        _ = window.armQueuedStart(download: running, app: app, autoConfirmed: true)
        window.new.worker = claude
        window.disarmQueuedStartIfNeeded(fallbackFolder: nil)
        XCTAssertNil(window.queuedStart)
        XCTAssertEqual(window.new.worker, claude)

        window.new.worker = Worker(modelID: "download:d1")
        _ = window.armQueuedStart(download: running, app: app, autoConfirmed: true)
        window.new.folder = "/Users/sam/Developer/other"
        window.disarmQueuedStartIfNeeded(fallbackFolder: nil)
        XCTAssertNil(window.queuedStart)
        XCTAssertEqual(window.new.folder, "/Users/sam/Developer/other")

        _ = window.armQueuedStart(download: running, app: app, autoConfirmed: true)
        window.cancelQueuedStart()
        XCTAssertNil(window.queuedStart)
        XCTAssertEqual(window.new.folder, "/Users/sam/Developer/other")
    }

    func testQueuedStartReleasesModelsWorkWatchOnCancel() async throws {
        let running = ModelDownload(id: "d1", repo: "org/qwen-9b", displayName: "Qwen3.5 9B", state: .running)
        let helper = FakeModelsHelper(downloads: [running])
        let work = ModelsWork(helper, pollInterval: .milliseconds(20))
        work.take(running)

        let window = WindowModel()
        window.queuedStart = QueuedStart(
            downloadID: "d1",
            repo: "org/qwen-9b",
            modelName: "Qwen3.5 9B",
            draft: QueuedStart.Draft(folder: "/Users/sam/Developer/harbor-api", text: "Fix checks")
        )
        window.syncQueuedStartWatch(with: work)
        for _ in 0..<50 {
            if await helper.downloadPolls >= 2 { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        let pollsWhileWatching = await helper.downloadPolls
        XCTAssertGreaterThanOrEqual(pollsWhileWatching, 2)

        window.cancelQueuedStart()
        try await Task.sleep(for: .milliseconds(50))
        let settled = await helper.downloadPolls
        try await Task.sleep(for: .milliseconds(100))
        let pollsAfterCancel = await helper.downloadPolls
        XCTAssertEqual(pollsAfterCancel, settled)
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

    func testAFileInItsOwnWindowKeepsItsSessionAndLine() {
        let window = WindowModel(session: "s")
        let target = FileTarget(line: 12)
        var opened: [FileKey] = []
        window.openInWindow = { key, whereTo in
            opened.append(key)
            XCTAssertEqual(whereTo, target)
        }
        window.openFile("notes.txt", target, isAlone: true)
        XCTAssertEqual(opened, [FileKey(place: .session("s"), path: "notes.txt")])
        XCTAssertFalse(window.hasSide)
        window.openFile("here.txt")
        XCTAssertEqual(window.file, "here.txt")
        XCTAssertEqual(opened.count, 1)
    }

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
        XCTAssertEqual(WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false), [.changes, .files, .env])
        XCTAssertEqual(WindowModel.Side.tabs(open: .env, hasPlan: false, hasChecks: false), [.changes, .files, .env])
        XCTAssertEqual(WindowModel.Side.tabs(open: .files, hasPlan: true, hasChecks: true), [.changes, .checks, .files, .env, .plan])
        XCTAssertEqual(WindowModel.Side.tabs(open: .clash, hasPlan: false, hasChecks: true), [.changes, .checks, .files, .env, .clash])
        XCTAssertEqual(WindowModel.Side.tabs(open: .plan, hasPlan: false, hasChecks: false), [.changes, .files, .env, .plan])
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

    func testNoTwoCommandsShareAKey() throws {
        let (app, defaults, name) = try makeApp()
        defer { defaults.removePersistentDomain(forName: name) }
        let built = MainMenu(desk: Desk(app: app)).buildMenu()
        var seen: [String: String] = [:]
        var menuCommandKeys: [String: String] = [:]

        func record(_ key: String, _ label: String) {
            if let existing = seen[key] {
                XCTFail("Shortcut \(key) is used by both \(existing) and \(label)")
            }
            seen[key] = label
        }

        func walk(_ menu: NSMenu) {
            for item in menu.items {
                if let key = MainMenu.shortcutText(for: item) {
                    record(key, "MainMenu.\(menu.title).\(item.title)")
                    if let raw = item.representedObject as? String {
                        menuCommandKeys[raw] = key
                    }
                }
                if let submenu = item.submenu {
                    walk(submenu)
                }
            }
        }

        walk(built.bar)
        for command in AppCommand.allCases {
            if command.menuKey.isEmpty {
                record(command.keys, "AppCommand.\(command.rawValue)")
            } else {
                XCTAssertEqual(menuCommandKeys[command.rawValue], command.keys, "Missing or mismatched menu item for \(command.rawValue)")
            }
        }
        for index in 1...9 {
            record("⌘\(index)", "Open session \(index)")
        }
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

    // MARK: - MacSentence

    func testMacSentenceForEmptyMacReadyAgentsAndLMStudio() {
        let running = HelperSupervisor.State.running(
            HelperSupervisor.Running(port: 8765, serverID: "s1", version: "1.0", owner: .app)
        )
        let memory = MemoryShare(total: 36, model: 0, free: 19.4)
        let codex = AgentInfo(id: "codex", name: "Codex", state: .ready)
        let claude = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let signedOut = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)
        let readyModel = localModel("qwen-9b", state: .ready)
        let ineligible = [
            localModel("download:d1", state: .ready),
            localModel("m-dl", state: .downloading),
            localModel("m-drive", state: .driveMissing),
            localModel("m-big", state: .tooLarge, fits: false),
        ]
        let missingDrive = ListedPlace(
            place: ModelPlace(
                path: "/Volumes/External/models",
                name: "External",
                kind: .added,
                state: .driveMissing,
                line: "Drive disconnected, External"
            )
        )

        let empty = MacSentence(
            supervisorState: running,
            modelServer: .noModels,
            memory: memory,
            readySummary: MacReadySummary(agents: [signedOut], models: ineligible)
        )
        XCTAssertEqual(empty.title, "No agent or model")
        XCTAssertEqual(empty.note, "19.4 of 36 GB memory free.")
        XCTAssertEqual(empty.short, "19.4 of 36 GB memory free.")

        let emptyWithMissingDrive = MacSentence(
            supervisorState: running,
            modelServer: .noModels,
            memory: memory,
            modelPlaces: [missingDrive],
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(emptyWithMissingDrive.title, "Drive disconnected, External")
        XCTAssertEqual(emptyWithMissingDrive.note, "19.4 of 36 GB memory free.")

        let oneAgent = MacSentence(
            supervisorState: running,
            modelServer: .noModels,
            memory: memory,
            modelPlaces: [missingDrive],
            readySummary: MacReadySummary(agents: [signedOut, codex], models: ineligible)
        )
        XCTAssertEqual(oneAgent.title, "Codex ready")
        XCTAssertEqual(oneAgent.note, "19.4 of 36 GB memory free.")

        let twoAgents = MacSentence(
            supervisorState: running,
            modelServer: .noneLoaded,
            memory: memory,
            readySummary: MacReadySummary(agents: [claude, codex], models: ineligible + [readyModel])
        )
        XCTAssertEqual(twoAgents.title, "2 agents ready")
        XCTAssertEqual(twoAgents.note, "19.4 of 36 GB memory free.")

        let modelOnly = MacSentence(
            supervisorState: running,
            modelServer: .noneLoaded,
            memory: nil,
            readySummary: MacReadySummary(agents: [], models: [readyModel])
        )
        XCTAssertEqual(modelOnly.title, "1 model ready")
        XCTAssertEqual(modelOnly.note, "A model loads when you send a message.")

        let ineligibleOnly = MacSentence(
            supervisorState: running,
            modelServer: .noneLoaded,
            memory: memory,
            readySummary: MacReadySummary(agents: [signedOut], models: ineligible)
        )
        XCTAssertEqual(ineligibleOnly.title, "No agent or model")

        let noneLoadedWithMissingDrive = MacSentence(
            supervisorState: running,
            modelServer: .noneLoaded,
            memory: memory,
            modelPlaces: [missingDrive],
            readySummary: MacReadySummary(agents: [signedOut], models: ineligible)
        )
        XCTAssertEqual(noneLoadedWithMissingDrive.title, "Drive disconnected, External")
        XCTAssertEqual(noneLoadedWithMissingDrive.note, "19.4 of 36 GB memory free.")

        let noneLoadedMissingDriveWithReadyModel = MacSentence(
            supervisorState: running,
            modelServer: .noneLoaded,
            memory: memory,
            modelPlaces: [missingDrive],
            readySummary: MacReadySummary(agents: [], models: [readyModel])
        )
        XCTAssertEqual(noneLoadedMissingDriveWithReadyModel.title, "1 model ready")
        XCTAssertEqual(noneLoadedMissingDriveWithReadyModel.note, "19.4 of 36 GB memory free.")

        let checking = MacSentence(
            supervisorState: running,
            modelServer: .unknown,
            isConnected: true,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(checking.title, "Checking for models")
        XCTAssertEqual(checking.note, "")

        let starting = MacSentence(
            supervisorState: running,
            modelServer: .unknown,
            isConnected: false,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(starting.title, "Starting")

        let disconnectedWithCachedAgent = MacSentence(
            supervisorState: running,
            modelServer: .unknown,
            isConnected: false,
            memory: memory,
            readySummary: MacReadySummary(agents: [codex], models: [])
        )
        XCTAssertEqual(disconnectedWithCachedAgent.title, "Starting")
        XCTAssertEqual(disconnectedWithCachedAgent.note, "")

        let unknownWithAgent = MacSentence(
            supervisorState: running,
            modelServer: .unknown,
            isConnected: true,
            memory: memory,
            readySummary: MacReadySummary(agents: [codex], models: [])
        )
        XCTAssertEqual(unknownWithAgent.title, "Codex ready")
        XCTAssertEqual(unknownWithAgent.note, "19.4 of 36 GB memory free.")

        let notInstalled = MacSentence(
            supervisorState: running,
            modelServer: .notInstalled,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(notInstalled.title, "LM Studio not installed")
        XCTAssertEqual(notInstalled.note, "Needed for models on this Mac.")

        let closed = MacSentence(
            supervisorState: running,
            modelServer: .closed,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(closed.title, "LM Studio isn’t open")
        XCTAssertEqual(closed.note, "Open it to run models on this Mac.")

        let farAway = MacSentence(
            supervisorState: running,
            modelServer: .farAway("10.0.0.9"),
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(farAway.title, "No models")
        XCTAssertEqual(farAway.note, "LM Studio on 10.0.0.9 isn’t responding.")

        // Sidebar prefers ready agents over LM Studio notices; default MacSentence keeps LM Studio text.
        let closedDefaultWithAgent = MacSentence(
            supervisorState: running,
            modelServer: .closed,
            memory: memory,
            readySummary: MacReadySummary(agents: [codex], models: [])
        )
        XCTAssertEqual(closedDefaultWithAgent.title, "LM Studio isn’t open")
        XCTAssertEqual(closedDefaultWithAgent.note, "Open it to run models on this Mac.")

        for server in [ModelServer.notInstalled, .closed, .farAway("10.0.0.9")] {
            let sidebarWithAgent = MacSentence(
                supervisorState: running,
                modelServer: server,
                memory: memory,
                readySummary: MacReadySummary(agents: [codex], models: []),
                prefersReadyAgents: true
            )
            XCTAssertEqual(sidebarWithAgent.title, "Codex ready")
            XCTAssertEqual(sidebarWithAgent.note, "19.4 of 36 GB memory free.")
        }
        XCTAssertEqual(MacSentence.lmStudioNotice(for: .closed)?.title, "LM Studio isn’t open")
        XCTAssertNil(MacSentence.lmStudioNotice(for: .noModels))
    }

    func testMacSentenceForLoadedModelLoadingAndHelperErrors() {
        let running = HelperSupervisor.State.running(
            HelperSupervisor.Running(port: 8765, serverID: "s1", version: "1.0", owner: .app)
        )
        let memory = MemoryShare(total: 36, model: 6.0, free: 19.4)
        let onDiskMemory = MemoryShare(total: 36, model: 2.0, modelOnDisk: 4.0, free: 19.4)
        let codex = AgentInfo(id: "codex", name: "Codex", state: .ready)

        let loaded = MacSentence(
            supervisorState: running,
            modelServer: .ready,
            memory: memory,
            loadedModelName: "Qwen3.5 9B",
            readySummary: MacReadySummary(agents: [codex], models: [])
        )
        XCTAssertEqual(loaded.title, "Qwen3.5 9B")
        XCTAssertEqual(loaded.note, "Loaded. 19.4 of 36 GB memory free.")
        XCTAssertEqual(loaded.short, "19.4 of 36 GB memory free.")

        let loadedOnDisk = MacSentence(
            supervisorState: running,
            modelServer: .ready,
            memory: onDiskMemory,
            loadedModelName: "Qwen3.5 9B",
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(loadedOnDisk.title, "Qwen3.5 9B")
        XCTAssertEqual(loadedOnDisk.note, "Loaded, mostly moved to disk. 19.4 of 36 GB memory free.")
        XCTAssertEqual(loadedOnDisk.short, loadedOnDisk.note)

        let loadedUnnamed = MacSentence(
            supervisorState: running,
            modelServer: .ready,
            memory: nil,
            loadedModelName: nil,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(loadedUnnamed.title, "Ready")
        XCTAssertEqual(loadedUnnamed.note, "Loaded.")

        let loading = MacSentence(
            loading: ModelLoading(modelID: "qwen-9b", progress: 0.42),
            loadingName: "Qwen3.5 9B",
            supervisorState: running,
            modelServer: .noneLoaded,
            readySummary: MacReadySummary(agents: [codex], models: [])
        )
        XCTAssertEqual(loading.title, "Qwen3.5 9B")
        XCTAssertEqual(loading.note, "Loading, 42%")
        XCTAssertEqual(loading.short, "Loading, 42%")

        let progressCases: [(Double, String)] = [
            (-0.1, "Loading, 0%"),
            (1.5, "Loading, 100%"),
            (.nan, "Loading, 0%"),
            (.infinity, "Loading, 0%"),
        ]
        for (raw, expected) in progressCases {
            let clamped = MacSentence(
                loading: ModelLoading(modelID: "qwen-9b", progress: raw),
                loadingName: "Qwen3.5 9B",
                supervisorState: running,
                modelServer: .noneLoaded,
                readySummary: MacReadySummary(agents: [], models: [])
            )
            XCTAssertEqual(clamped.note, expected)
        }

        let oneRestart = MacSentence(
            supervisorState: .restarting(count: 1),
            modelServer: .noModels,
            memory: memory,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(oneRestart.title, "No agent or model")

        let repeatedRestart = MacSentence(
            supervisorState: .restarting(count: 3),
            modelServer: .noModels,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(repeatedRestart.title, "Not running")
        XCTAssertEqual(repeatedRestart.note, "Hypergravity keeps stopping.")

        let portTaken = MacSentence(
            supervisorState: .portTaken(port: 8765, free: 8766),
            modelServer: .noModels,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(portTaken.title, "Not running")
        XCTAssertEqual(portTaken.note, "Port 8765 is in use.")

        let damaged = MacSentence(
            supervisorState: .damagedSettings,
            modelServer: .noModels,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(damaged.title, "Not running")
        XCTAssertEqual(damaged.note, "Can’t read settings file.")

        let failed = MacSentence(
            supervisorState: .failed("Exited"),
            modelServer: .noModels,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(failed.title, "Not running")
        XCTAssertEqual(failed.note, "Hypergravity didn’t start.")
    }

    func testAgentsEmptyStateAndModelFoldersSheetModel() {
        XCTAssertEqual(AgentsEmptyState.resolve(isOldHelper: false, agentsRouteReturned404: false), .checking)
        XCTAssertEqual(AgentsEmptyState.resolve(isOldHelper: true, agentsRouteReturned404: false), .unsupported)
        XCTAssertEqual(AgentsEmptyState.resolve(isOldHelper: false, agentsRouteReturned404: true), .unsupported)
        XCTAssertTrue(AgentsEmptyState.isRouteMissing(APIError.serverError(statusCode: 404, message: "Not Found")))
        XCTAssertFalse(AgentsEmptyState.isRouteMissing(APIError.serverError(statusCode: 500, message: "Error")))
        XCTAssertFalse(AgentsEmptyState.isRouteMissing(APIError.networkError("Timed out")))

        let silentDrive = ListedPlace(
            place: ModelPlace(path: "/Volumes/Models", name: "Models", kind: .added, state: .there, line: nil, models: 0),
            state: .driveSilent
        )
        let extraAdded = ListedPlace(
            place: ModelPlace(path: "/Users/sam/ExtraModels", name: "ExtraModels", kind: .added, state: .there, models: 2),
            state: .there
        )

        let beforeSettings = ModelFoldersSheetModel.rows(
            from: [silentDrive, extraAdded],
            customDestination: nil,
            hasLoadedSettings: false
        )
        XCTAssertNil(beforeSettings[0].countText)
        XCTAssertEqual(beforeSettings[0].problemLine, "Drive not responding, Models")
        XCTAssertTrue(beforeSettings[0].offersOpenSetting)
        XCTAssertFalse(beforeSettings[0].canForget)
        XCTAssertFalse(beforeSettings[1].canForget)
        XCTAssertFalse(ModelFoldersSheetModel.hasForgettableRow(beforeSettings))

        let afterSettings = ModelFoldersSheetModel.rows(
            from: [silentDrive, extraAdded],
            customDestination: "/Volumes/Models",
            hasLoadedSettings: true
        )
        XCTAssertNil(afterSettings[0].countText)
        XCTAssertEqual(afterSettings[0].problemLine, "Drive not responding, Models")
        XCTAssertTrue(afterSettings[0].offersOpenSetting)
        XCTAssertFalse(afterSettings[0].canForget)
        XCTAssertEqual(afterSettings[1].countText, "2 models")
        XCTAssertTrue(afterSettings[1].canForget)
        XCTAssertTrue(ModelFoldersSheetModel.hasForgettableRow(afterSettings))
    }
}

private actor FakeModelsHelper: ModelsHelper {
    var downloads: [ModelDownload]
    private(set) var downloadPolls = 0

    init(downloads: [ModelDownload]) {
        self.downloads = downloads
    }

    func fetchModelList(again: Bool) async throws -> ModelsResponse { ModelsResponse() }
    func loadModel(modelID: String, contextLength: Int) async throws -> LoadModelResponse {
        LoadModelResponse(status: "loaded", modelID: modelID, contextLength: contextLength)
    }
    func fetchModelLoading() async throws -> LoadingModel? { nil }
    func cancelModelLoad() async throws -> Bool { true }
    func unloadModels() async throws -> UnloadModelResponse { UnloadModelResponse(status: "unloaded") }
    func trashModel(modelID: String, confirmed: Bool) async throws -> TrashAnswer { .inTrash }
    func revealModel(modelID: String) async throws {}
    func fetchModelSettings() async throws -> ModelSettings { ModelSettings() }
    func changeModelSettings(_ change: ModelSettingsChange) async throws -> ModelSettings { ModelSettings() }
    func addModelPlace(path: String) async throws {}
    func forgetModelPlace(path: String) async throws {}
    func fetchSuggestedModels() async throws -> ModelOffersResponse { ModelOffersResponse() }
    func searchModels(query: String) async throws -> ModelOffersResponse { ModelOffersResponse() }
    func startDownload(repo: String, variant: String?) async throws -> ModelDownload { downloads[0] }
    func downloadHelper(modelID: String) async throws -> ModelDownload { downloads[0] }
    func fetchDownloads() async throws -> [ModelDownload] {
        downloadPolls += 1
        return downloads
    }
    func changeDownload(id: String, action: DownloadAction) async throws -> ModelDownload { downloads[0] }
}
