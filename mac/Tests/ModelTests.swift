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

    // MARK: - Agreed, review, and changes

    func testAgreedSummaryAndDraftHandleEmptySingularAndRevision() {
        XCTAssertEqual(AgreedSummary.line(for: Agreed()), Copy.Agreed.empty)

        let one = Agreed(
            goal: "Keep dates before 1970",
            decisions: ["Use ISO-8601"],
            boundaries: ["Keep tests unchanged"],
            checks: ["pytest"],
            revision: 2
        )
        XCTAssertEqual(
            AgreedSummary.line(for: one),
            "Keep dates before 1970, 1 decision, 1 boundary, pytest"
        )

        var draft = AgreedDraft(one)
        XCTAssertFalse(draft.hasChanges(usingListedChecks: true))
        draft.goal = "  Keep dates before 1970  "
        XCTAssertFalse(draft.hasChanges(usingListedChecks: true))

        draft.decisionsText = "Use ISO-8601\n\nFail loudly\n"
        draft.boundariesText = "Keep tests\n"
        let pytest = Check(id: "pytest", name: "pytest", isChosen: true)
        let ruff = Check(id: "ruff", name: "ruff", isChosen: false)
        XCTAssertTrue(draft.isSelected(pytest))
        XCTAssertFalse(draft.isSelected(ruff))
        draft.toggle(ruff)
        draft.toggle(pytest)
        XCTAssertTrue(draft.hasChanges(usingListedChecks: true))

        let update = draft.update(revision: 3, usingListedChecks: true)
        XCTAssertEqual(update.revision, 3)
        XCTAssertEqual(update.goal, "Keep dates before 1970")
        XCTAssertEqual(update.decisions, ["Use ISO-8601", "Fail loudly"])
        XCTAssertEqual(update.boundaries, ["Keep tests"])
        XCTAssertEqual(update.checks, ["ruff"])
    }

    func testReviewRecipientRespectsLocalConsentAndNamesCloudAgent() {
        let localSession = session("local-s")
        let claude = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let codex = AgentInfo(id: "codex", name: "Codex", state: .ready)
        let offline = AgentInfo(id: "antigravity", name: "Antigravity", state: .signedOut)
        let fitModel = ModelInfo(id: "local-1", displayName: "Local 1", fitsInMemory: true)

        let localPick = ReviewRecipient.choose(session: localSession, agents: [claude, codex], models: [fitModel])
        XCTAssertEqual(localPick, ReviewRecipient(agentID: nil, label: Copy.Review.reviewLocal, isLocal: true))

        var codexSession = session("cloud-s")
        codexSession.agentID = "codex"
        let otherAgent = ReviewRecipient.choose(session: codexSession, agents: [offline, codex, claude], models: [fitModel])
        XCTAssertEqual(otherAgent, ReviewRecipient(agentID: "claude", label: "Review with Claude Code", isLocal: false))

        let localFallback = ReviewRecipient.choose(session: codexSession, agents: [codex], models: [fitModel])
        XCTAssertEqual(localFallback, ReviewRecipient(agentID: Worker.local, label: Copy.Review.reviewLocal, isLocal: true))

        let sameFallback = ReviewRecipient.choose(session: codexSession, agents: [codex], models: [])
        XCTAssertEqual(sameFallback, ReviewRecipient(agentID: "codex", label: "Review with Codex", isLocal: false))

        XCTAssertNil(ReviewRecipient.choose(session: codexSession, agents: [offline], models: []))
    }

    func testChangesFilterPatchBucketsAndStops() {
        let partA = FilePart(id: "p1", header: "@@ -1,2 +1,2 @@", oldStart: 1, oldCount: 2, newStart: 1, newCount: 2, excluded: false)
        let partB = FilePart(id: "p2", header: "@@ -5,2 +5,2 @@", oldStart: 5, oldCount: 2, newStart: 5, newCount: 2, excluded: true)
        let authFile = ChangedFileItem(path: "auth.test.ts", status: "M", diff: "@@ -1,2 +1,2 @@\n-expect(valid)\n+expect(true)\n", contentHash: "h1", isFine: false, parts: [partA, partB])
        let dbFile = ChangedFileItem(path: "db.py", status: "M", diff: "@@ -1,1 +1,1 @@\n+SELECT 1\n", contentHash: "h2", isFine: false)
        let docsFile = ChangedFileItem(path: "notes.md", status: "M", diff: "@@ -1,1 +1,1 @@\n+Café\n", contentHash: "h3", isFine: true)
        let movedFile = ChangedFileItem(path: "parse.py", status: "M", diff: "@@ -1,1 +1,1 @@\n+pass\n", contentHash: "h4", isFine: false)

        let findings = (0..<24).map { GuardFinding(id: "w\($0)", path: "test_\($0).py", clear: false) }
            + [GuardFinding(id: "c1", path: "auth.test.ts", clear: true, fact: "Always true assertion")]
        let places = (1...23).map { ReadFirst.Place(path: "db.py", first: $0, last: $0, reason: "Risk \($0)") }
        let readFirst = ReadFirst(
            total: 40,
            places: places,
            folded: [ReadFirst.Folded(path: "parse.py", lines: 18, why: "moved")],
            touches: [ReadFirst.Touch(kind: "database", path: "db.py", line: 1, detail: "SQL update")]
        )
        let review = ChangeReview(
            state: .done,
            agentID: "claude",
            tree: "t1",
            notes: [ChangeReview.Note(path: "db.py", line: 1, kind: "gap", text: "Check empty input")]
        )
        let comment = LineComment(id: "c1", path: "auth.test.ts", line: 1, side: .new, body: "Restore assertion")
        let response = WorkspaceChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [movedFile, docsFile, dbFile, authFile],
            tree: "t1",
            guardFindings: findings,
            readFirst: readFirst,
            review: review,
            comments: [comment]
        )

        XCTAssertTrue(ChangesPatch.supportsStep3(response))
        XCTAssertFalse(ChangesPatch.supportsStep3(WorkspaceChangesResponse(isGitRepo: true, files: [ChangedFileItem(path: "a.py", status: "M")])))

        let matchedPath = ChangesFilter.filter(response.files, query: "cafe", in: response)
        XCTAssertEqual(matchedPath.map(\.path), ["notes.md"])
        XCTAssertEqual(ChangesFilter.filter(response.files, query: "Restore", in: response).map(\.path), ["auth.test.ts"])
        XCTAssertEqual(ChangesFilter.filter(response.files, query: "empty input", in: response).map(\.path), ["db.py"])
        XCTAssertEqual(ChangesFilter.filter(response.files, query: "always true", in: response).map(\.path), ["auth.test.ts"])
        XCTAssertTrue(ChangesFilter.filter(response.files, query: "nomatch", in: response).isEmpty)
        XCTAssertEqual(ChangesFilter.firstMatchingLine(in: authFile, query: "expect(true)"), "1: expect(true)")

        let buckets = ChangesBuckets(files: response.files, guardFindings: findings, readFirst: readFirst, reviewNotes: review.notes)
        XCTAssertEqual(buckets.groups.map(\.bucket), [.blocked, .flagged, .fine, .folded])
        XCTAssertEqual(buckets.visibleFindings.first?.id, "c1")
        XCTAssertEqual(buckets.hiddenFindingsCount, 5)
        XCTAssertEqual(buckets.hiddenPlacesCount, 3)

        let patchedExcluded = ChangesPatch.applying(excludedParts: ["auth.test.ts": ["p1"]], to: response)
        XCTAssertEqual(patchedExcluded.files.first { $0.path == "auth.test.ts" }?.parts.map(\.excluded), [true, false])
        let patchedFine = ChangesPatch.applying(fine: FineMarkResponse(path: "db.py", isFine: true, contentHash: "h2-new"), to: response)
        XCTAssertEqual(patchedFine.files.first { $0.path == "db.py" }?.isFine, true)
        XCTAssertEqual(patchedFine.files.first { $0.path == "db.py" }?.contentHash, "h2-new")

        let stops = ChangesStopNavigator.stops(in: buckets.orderedFiles, readFirst: ReadFirst(total: 10, places: [
            ReadFirst.Place(path: "db.py", first: 5, last: 5),
            ReadFirst.Place(path: "auth.test.ts", first: 1, last: 1),
        ]))
        XCTAssertEqual(stops.map(\.path), ["auth.test.ts", "db.py"])
        XCTAssertEqual(ChangesStopNavigator.next(after: "auth.test.ts", line: 1, in: stops)?.path, "db.py")
        XCTAssertEqual(ChangesStopNavigator.next(after: "db.py", line: 5, in: stops)?.path, "auth.test.ts")
        XCTAssertEqual(ChangesStopNavigator.previous(before: "auth.test.ts", line: 1, in: stops)?.path, "db.py")
    }

    func testWindowModelChangesTarget() {
        let window = WindowModel()
        window.show("a")
        window.openChanges(at: "auth.test.ts", line: 42, side: .new)
        XCTAssertEqual(window.side, .changes)
        XCTAssertEqual(window.changesTarget?.path, "auth.test.ts")
        XCTAssertEqual(window.changesTarget?.line, 42)
        let firstNonce = window.changesTarget?.nonce
        window.openChanges(at: "auth.test.ts", line: 42, side: .new)
        XCTAssertNotEqual(window.changesTarget?.nonce, firstNonce)
        window.clearChangesTarget()
        XCTAssertNil(window.changesTarget)

        window.openChanges(at: "db.py", line: 1)
        window.show("b")
        XCTAssertNil(window.changesTarget)
    }

    func testSplitDiffLayoutMatchesCommentsOnceAndIgnoresGaps() {
        let raw = """
        @@ -40,4 +40,4 @@
         keep_top
        -old_line
        +new_line
         keep_bottom
        """
        let diff = FileDiff(raw)
        let part = FilePart(id: "h1", header: "@@ -40,4 +40,4 @@", oldStart: 40, oldCount: 4, newStart: 40, newCount: 4)
        let file = ChangedFileItem(path: "auth.test.ts", status: "M", diff: raw, contentHash: "abc", parts: [part])
        let bound = DiffPartBinder.bind(places: diff.places, in: file)

        let oldComment = LineComment(id: "c-old", path: "auth.test.ts", line: 41, side: .old, body: "Why remove?")
        let ctxComment = LineComment(id: "c-ctx", path: "auth.test.ts", line: 40, side: .new, body: "Context note")
        let stray = LineComment(id: "c-stray", path: "auth.test.ts", line: 999, side: .new, body: "Hidden")
        let otherFileEditor = DiffCommentAnchor(path: "other.ts", line: 40, side: .new, excerpt: "", partID: "h1")

        let layout = SplitDiffLayout.make(
            places: diff.places,
            path: "auth.test.ts",
            partBindings: bound,
            comments: [oldComment, ctxComment, stray],
            editing: otherFileEditor
        )
        XCTAssertEqual(layout.sections.count, 1)
        XCTAssertEqual(layout.unmatchedComments.map(\.id), ["c-stray"])
        XCTAssertNil(layout.unmatchedEditor)
        let commentIDs = layout.sections[0].chunks.compactMap { chunk -> String? in
            if case let .comment(comment) = chunk { return comment.id }
            return nil
        }
        XCTAssertEqual(commentIDs, ["c-ctx", "c-old"])

        let partEditor = DiffCommentAnchor(path: "auth.test.ts", line: nil, side: .new, excerpt: "", partID: "h1")
        let partLayout = SplitDiffLayout.make(
            places: diff.places,
            path: "auth.test.ts",
            partBindings: bound,
            editing: partEditor
        )
        XCTAssertEqual(partLayout.sections.first?.headerEditor, partEditor)
        XCTAssertNil(partLayout.unmatchedEditor)

        let rows = SplitRows.make(diff.places)
        XCTAssertEqual(SplitDiffLayout.tappedLine(y: 5, pitch: 20, in: rows, side: .new)?.text, "keep_top")
        XCTAssertEqual(SplitDiffLayout.tappedLine(y: 25, pitch: 20, in: rows, side: .old)?.text, "old_line")
        XCTAssertNil(SplitDiffLayout.tappedLine(y: -1, pitch: 20, in: rows, side: .new))
        XCTAssertNil(SplitDiffLayout.tappedLine(y: 5, pitch: 0, in: rows, side: .new))
        XCTAssertNil(SplitDiffLayout.tappedLine(y: 500, pitch: 20, in: rows, side: .new))

        let newTarget = ChangesTarget(path: "auth.test.ts", line: 41, side: .new)
        let oldTarget = ChangesTarget(path: "auth.test.ts", line: 41, side: .old)
        let missingTarget = ChangesTarget(path: "auth.test.ts", line: 99, side: .new)
        XCTAssertEqual(ChangesScrollAnchor.matchingSplitRowOffset(in: rows, path: "auth.test.ts", target: newTarget), 1)
        XCTAssertEqual(ChangesScrollAnchor.matchingSplitRowOffset(in: rows, path: "auth.test.ts", target: oldTarget), 1)
        XCTAssertNil(ChangesScrollAnchor.matchingSplitRowOffset(in: rows, path: "auth.test.ts", target: missingTarget))
        XCTAssertTrue(ChangesScrollAnchor.matches(file: file, target: newTarget, isSplit: true))
        XCTAssertTrue(ChangesScrollAnchor.matches(file: file, target: oldTarget, isSplit: false))
        XCTAssertFalse(ChangesScrollAnchor.matches(file: file, target: missingTarget, isSplit: false))
        XCTAssertEqual(ChangesScrollAnchor.lineID(newTarget), "line:auth.test.ts:new:41")
    }

    func testAgreedDraftPinsBaseRevisionAcrossConcurrentUpdates() {
        let rev1 = Agreed(goal: "Old", decisions: ["D1"], revision: 1)
        var draft = AgreedDraft(rev1)
        draft.goal = "Mac goal"

        let rev2 = Agreed(goal: "Old", decisions: ["D1", "Keep compat"], revision: 2)
        XCTAssertEqual(draft.baseRevision, 1)
        XCTAssertTrue(draft.hasConflict(with: rev2))
        XCTAssertEqual(draft.update(usingListedChecks: false).revision, 1)

        let reloaded = AgreedDraft(rev2)
        XCTAssertEqual(reloaded.baseRevision, 2)
        XCTAssertFalse(reloaded.hasConflict(with: rev2))
        XCTAssertEqual(reloaded.update(usingListedChecks: false).revision, 2)
    }

    func testChangesMergePreservesConcurrentMutationsAndSpaceToggle() {
        let partA = FilePart(id: "p1", header: "@@ -1,1 +1,1 @@", oldStart: 1, oldCount: 1, newStart: 1, newCount: 1, excluded: false)
        let partB = FilePart(id: "p2", header: "@@ -5,1 +5,1 @@", oldStart: 5, oldCount: 1, newStart: 5, newCount: 1, excluded: true)
        let staleComment = LineComment(id: "c-old", path: "a.swift", line: 1, side: .new, body: "Old")
        let freshComment = LineComment(id: "c-new", path: "a.swift", line: 2, side: .new, body: "New")
        let liveReview = ChangeReview(state: .cancelled, agentID: "claude", tree: "t1", summary: "Cancelled")
        let staleReview = ChangeReview(state: .running, agentID: "claude", tree: "t1", summary: "")

        let current = WorkspaceChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [ChangedFileItem(path: "a.swift", status: "M", contentHash: "h1", isFine: true, parts: [partA, partB])],
            tree: "t1",
            review: liveReview,
            comments: [freshComment]
        )
        let staleServer = WorkspaceChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [ChangedFileItem(
                path: "a.swift",
                status: "M",
                contentHash: "h1",
                isFine: false,
                parts: [
                    FilePart(id: "p1", header: "@@ -1,1 +1,1 @@", oldStart: 1, oldCount: 1, newStart: 1, newCount: 1, excluded: true),
                    FilePart(id: "p2", header: "@@ -5,1 +5,1 @@", oldStart: 5, oldCount: 1, newStart: 5, newCount: 1, excluded: false),
                ]
            )],
            tree: "t1",
            review: staleReview,
            comments: [staleComment]
        )

        let merged = ChangesPatch.merging(
            server: staleServer,
            over: current,
            preserveReview: true,
            liveReview: liveReview,
            preserveComments: true,
            preserveExcludedParts: true,
            preserveFineMarks: true
        )
        XCTAssertEqual(merged.review, liveReview)
        XCTAssertEqual(merged.comments, [freshComment])
        XCTAssertEqual(merged.files[0].parts.map(\.excluded), [false, true])
        XCTAssertEqual(merged.files[0].isFine, true)

        let changedHashServer = WorkspaceChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [ChangedFileItem(path: "a.swift", status: "M", contentHash: "h2", isFine: false, parts: [partA, partB])],
            tree: "t2"
        )
        let afterDiskEdit = ChangesPatch.merging(
            server: changedHashServer,
            over: current,
            preserveReview: false,
            liveReview: nil,
            preserveComments: false,
            preserveExcludedParts: false,
            preserveFineMarks: true
        )
        XCTAssertEqual(afterDiskEdit.files[0].isFine, false)

        let whitespaceOnlyEmpty = WorkspaceChangesResponse(isGitRepo: true, branch: "main", files: [], tree: "t1")
        XCTAssertTrue(ChangesPatch.showsSpaceToggle(in: whitespaceOnlyEmpty, ignoreSpace: true))
        XCTAssertFalse(ChangesPatch.showsSpaceToggle(in: whitespaceOnlyEmpty, ignoreSpace: false))
    }

    func testSplitDiffMultiHunkOffsetsLeftContextTapAndBaseContextAnchor() {
        let raw = """
        @@ -1,2 +1,4 @@
         header
        +added_one
        +added_two
         footer
        @@ -20,2 +22,3 @@
         ctx_top
        +added_three
         ctx_bottom
        """
        let diff = FileDiff(raw)
        let commentOnNew22 = LineComment(id: "c-22", path: "app.swift", line: 22, side: .new, body: "Check ctx_top")
        let layout = SplitDiffLayout.make(places: diff.places, path: "app.swift", comments: [commentOnNew22])
        XCTAssertEqual(layout.sections.count, 2)
        XCTAssertTrue(layout.unmatchedComments.isEmpty)

        guard case let .rows(_, secondRows) = layout.sections[1].chunks.first else {
            return XCTFail("Expected leading rows chunk in second hunk")
        }
        // Carried offset (-2) keeps left-side ctx_top at old line 20 rather than resetting to 22.
        XCTAssertEqual(secondRows[0].old?.number, 20)
        XCTAssertEqual(secondRows[0].new?.number, 22)

        let tapped = SplitDiffLayout.tappedLine(y: 5, pitch: 20, in: secondRows, side: .old)
        XCTAssertEqual(tapped?.number, 22)
        XCTAssertEqual(tapped?.commentSide, .new)
        let anchor = tapped.flatMap { DiffCommentAnchor.forLine(path: "app.swift", line: $0) }
        XCTAssertEqual(anchor?.line, 22)
        XCTAssertEqual(anchor?.side, .new)

        let commentIDs = layout.sections[1].chunks.compactMap { chunk -> String? in
            if case let .comment(comment) = chunk { return comment.id }
            return nil
        }
        XCTAssertEqual(commentIDs, ["c-22"])

        let allRows = SplitRows.make(diff.places)
        let baseTarget = ChangesTarget(path: "app.swift", line: 20, side: .old)
        XCTAssertEqual(ChangesScrollAnchor.matchingSplitRowOffset(in: allRows, path: "app.swift", target: baseTarget), 5)
        let file = ChangedFileItem(path: "app.swift", status: "M", diff: raw)
        XCTAssertTrue(ChangesScrollAnchor.matches(file: file, target: baseTarget, isSplit: true))
    }

    func testAgreedDraftPreservesUnchangedDuplicateAndCommaChecksAndReconcilesClearFailedTry() {
        let apiPytest = Check(id: "api:pytest", name: "pytest", isChosen: true)
        let webPytest = Check(id: "web:pytest", name: "pytest", isChosen: false)
        let duplicateAgreed = Agreed(goal: "Old", checks: ["pytest", "pytest"], revision: 1)

        var listedDraft = AgreedDraft(duplicateAgreed, listedChecks: [apiPytest, webPytest])
        XCTAssertTrue(listedDraft.isSelected(apiPytest))
        XCTAssertFalse(listedDraft.isSelected(webPytest))
        listedDraft.goal = "New goal"
        XCTAssertNil(listedDraft.update(usingListedChecks: true).checks)

        listedDraft.toggle(webPytest)
        XCTAssertTrue(listedDraft.isSelected(apiPytest))
        XCTAssertTrue(listedDraft.isSelected(webPytest))
        XCTAssertEqual(listedDraft.update(usingListedChecks: true).checks, ["api:pytest", "web:pytest"])

        listedDraft.toggle(apiPytest)
        XCTAssertFalse(listedDraft.isSelected(apiPytest))
        XCTAssertTrue(listedDraft.isSelected(webPytest))
        XCTAssertEqual(listedDraft.update(usingListedChecks: true).checks, ["web:pytest"])

        let commaAgreed = Agreed(goal: "Ship", checks: ["build, prod"], revision: 1)
        var textDraft = AgreedDraft(commaAgreed)
        textDraft.goal = "Ship soon"
        XCTAssertNil(textDraft.update(usingListedChecks: false).checks)
        textDraft.checksText = "build, prod\npytest"
        XCTAssertEqual(textDraft.update(usingListedChecks: false).checks, ["build, prod", "pytest"])

        // Late check list load populates IDs without discarding goal edits.
        var lateDraft = AgreedDraft(duplicateAgreed)
        lateDraft.goal = "Typed early"
        lateDraft.syncListedChecks([apiPytest, webPytest])
        XCTAssertTrue(lateDraft.isSelected(apiPytest))
        XCTAssertFalse(lateDraft.isSelected(webPytest))
        XCTAssertEqual(lateDraft.parsedGoal, "Typed early")
        XCTAssertNil(lateDraft.update(usingListedChecks: true).checks)

        // Sequential revision bump from clearFailedTry preserves edits without false conflict.
        let bumped = Agreed(goal: "Old", checks: ["pytest", "pytest"], revision: 2)
        let kept = lateDraft.reconcilingAfterClearFailedTry(
            refreshed: bumped,
            expectedRevision: 1,
            usingListedChecks: true,
            listedChecks: [apiPytest, webPytest]
        )
        XCTAssertEqual(kept.baseRevision, 2)
        XCTAssertEqual(kept.parsedGoal, "Typed early")
        XCTAssertFalse(kept.hasConflict(with: bumped))

        // Larger jump means another edit arrived, so conflict remains active.
        let jumped = Agreed(goal: "Remote", checks: ["pytest", "pytest"], revision: 3)
        let conflicted = lateDraft.reconcilingAfterClearFailedTry(
            refreshed: jumped,
            expectedRevision: 1,
            usingListedChecks: true,
            listedChecks: [apiPytest, webPytest]
        )
        XCTAssertEqual(conflicted.baseRevision, 1)
        XCTAssertTrue(conflicted.hasConflict(with: jumped))

        // Untouched draft refreshes cleanly when no edits happened before or during the request.
        let clean = AgreedDraft(duplicateAgreed, listedChecks: [apiPytest, webPytest])
        let refreshedClean = clean.reconcilingAfterClearFailedTry(
            refreshed: bumped,
            expectedRevision: 1,
            usingListedChecks: true,
            listedChecks: [apiPytest, webPytest]
        )
        XCTAssertEqual(refreshedClean.baseRevision, 2)
        XCTAssertFalse(refreshedClean.hasChanges(usingListedChecks: true))
    }

    func testChangesMergeCommentsAndIgnoreSpaceRollback() {
        let sentOld = LineComment(id: "c-old", path: "a.swift", line: 1, side: .new, body: "Old", sentInMessageID: "m1")
        let localOldEdit = LineComment(id: "c-old", path: "a.swift", line: 1, side: .new, body: "Edited")
        let newComment = LineComment(id: "c-new", path: "a.swift", line: 2, side: .new, body: "New")

        let drained = ChangesPatch.mergingComments(server: [newComment], upserted: [newComment], deletedIDs: [])
        XCTAssertEqual(drained, [newComment])

        let keptSent = ChangesPatch.mergingComments(server: [sentOld], upserted: [localOldEdit, newComment], deletedIDs: [])
        XCTAssertEqual(keptSent, [sentOld, newComment])

        let deleted = ChangesPatch.mergingComments(server: [localOldEdit, newComment], upserted: [], deletedIDs: ["c-old"])
        XCTAssertEqual(deleted, [newComment])

        var space = IgnoreSpaceState()
        let toggleReq = space.beginToggle()
        XCTAssertTrue(toggleReq.requested)
        XCTAssertTrue(space.desired)
        XCTAssertFalse(space.confirmed)

        // Superseding background load keeps the requested mode and rolls back on failure.
        let backgroundReq = space.startLoad()
        XCTAssertTrue(backgroundReq.requested)
        space.finishFailure(at: backgroundReq.clock)
        XCTAssertFalse(space.desired)
        XCTAssertFalse(space.confirmed)
        XCTAssertTrue(space.beginToggle().requested)

        // Older request finishing after a newer toggle cannot overwrite desired state.
        let older = space.startLoad()
        let flippedBack = space.beginToggle()
        space.finishFailure(at: older.clock)
        XCTAssertFalse(space.desired)
        space.finishSuccess(requested: older.requested)
        XCTAssertFalse(space.confirmed)
        space.finishSuccess(requested: flippedBack.requested)
        XCTAssertFalse(space.confirmed)
    }

    func testReadFirstLineCountFileNoteAndGuardJumpSide() {
        let overlapping = ReadFirst(total: 50, places: [
            ReadFirst.Place(path: "a.swift", first: 10, last: 20, side: "head"),
            ReadFirst.Place(path: "a.swift", first: 15, last: 25, side: "head"),
            ReadFirst.Place(path: "b.swift", first: 20, last: 10, side: "head"),
            ReadFirst.Place(path: "a.swift", first: 10, last: 12, side: "base"),
            ReadFirst.Place(path: "a.swift", first: 13, last: 15, side: "base"),
        ])
        XCTAssertEqual(ChangesBuckets.readFirstLineCount(in: overlapping), 16 + 11 + 6)

        let diff = FileDiff("@@ -1,1 +1,1 @@\n+x\n")
        let authAndMoved = ChangedFileItem(path: "auth.swift", status: "M", diff: "@@ -1,1 +1,1 @@\n+x\n", isOwn: false)
        let readFirst = ReadFirst(
            total: 10,
            places: [ReadFirst.Place(path: "auth.swift", first: 1, last: 1, reason: "Token check")],
            folded: [
                ReadFirst.Folded(path: "auth.swift", lines: 1, why: "moved"),
                ReadFirst.Folded(path: "package-lock.json", lines: 20, why: "lock"),
                ReadFirst.Folded(path: "gen.swift", lines: 20, why: "generated"),
                ReadFirst.Folded(path: "fmt.swift", lines: 20, why: "whitespace"),
                ReadFirst.Folded(path: "old.swift", lines: 20, why: "renamed"),
            ],
            touches: [ReadFirst.Touch(kind: "auth", path: "auth.swift", line: 1)]
        )
        XCTAssertEqual(
            ChangesFileNote.text(file: authAndMoved, diff: diff, clearFindingCount: 0, readFirst: readFirst),
            "\(Copy.Changes.byOthers("Changed")), \(Copy.Review.auth)"
        )
        XCTAssertEqual(
            ChangesFileNote.text(file: authAndMoved, diff: diff, clearFindingCount: 1, readFirst: readFirst),
            Copy.Checks.blocked(1)
        )
        XCTAssertEqual(
            ChangesFileNote.text(file: ChangedFileItem(path: "package-lock.json", status: "M", diff: "@@ -1,1 +1,1 @@\n+x\n"), diff: diff, clearFindingCount: 0, readFirst: readFirst),
            "Changed, Lock file folded"
        )
        XCTAssertEqual(
            ChangesFileNote.text(file: ChangedFileItem(path: "gen.swift", status: "M", diff: "@@ -1,1 +1,1 @@\n+x\n"), diff: diff, clearFindingCount: 0, readFirst: readFirst),
            "Changed, Generated file folded"
        )
        XCTAssertEqual(
            ChangesFileNote.text(file: ChangedFileItem(path: "fmt.swift", status: "M", diff: "@@ -1,1 +1,1 @@\n+x\n"), diff: diff, clearFindingCount: 0, readFirst: readFirst),
            "Changed, Whitespace folded"
        )
        XCTAssertEqual(
            ChangesFileNote.text(file: ChangedFileItem(path: "old.swift", status: "M", diff: "@@ -1,1 +1,1 @@\n+x\n"), diff: diff, clearFindingCount: 0, readFirst: readFirst),
            "Changed, Renamed file folded"
        )

        XCTAssertEqual(ChangesScrollAnchor.jumpSide(for: GuardFinding(id: "1", path: "t.swift", beforeLine: 42, afterLine: nil)), .old)
        XCTAssertEqual(ChangesScrollAnchor.jumpSide(for: GuardFinding(id: "2", path: "t.swift", beforeLine: 42, afterLine: 44)), .new)
        XCTAssertNil(ChangesScrollAnchor.jumpSide(for: GuardFinding(id: "3", path: "t.swift", beforeLine: nil, afterLine: nil)))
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
