import SwiftUI
import XCTest

/// The lists, words and choices of the Mac app, without any window.
@MainActor
final class ModelTests: XCTestCase {
    func testSwarmFieldEditsTheTaskWithoutLosingTheModelOrAttachments() {
        let prefix = "@gpt-6.3-astra:codex Swarm of 3 at Max\n"
        var raw = prefix
        let draft = Binding(get: { raw }, set: { raw = $0 })
        let field = HelperSelection.taskField(PastedDraft.field(draft))
        XCTAssertTrue(HelperSelection.needsTask(raw))
        XCTAssertTrue(HelperSelection.needsTask(HelperSelection.planned(raw, .copies)))
        XCTAssertTrue(HelperSelection.needsTask(HelperSelection.planned(raw, .ordered)))
        XCTAssertTrue(HelperSelection.needsTask(HelperSelection.planned(raw, .review)))
        XCTAssertFalse(HelperSelection.needsTask("Swarm of bees"))
        XCTAssertEqual(field.wrappedValue, "")
        let paste = PastedDraft.File(text: "Material").block
        raw = prefix + "Audit\n\n" + paste
        field.wrappedValue = "Audit two files"
        XCTAssertEqual(field.wrappedValue, "Audit two files")
        XCTAssertEqual(raw, prefix + "Audit two files\n\n" + paste)
        XCTAssertFalse(HelperSelection.needsTask(raw))
        raw = ""
        field.wrappedValue = "Plain task"
        XCTAssertEqual(raw, "Plain task")
    }

    func testSwarmShortcutOnlyOffersAReadyModelOnThisMac() {
        let worker = Worker(agentID: "codex", modelID: "gpt-6.3-astra")
        let lead = HelperSelection.Lead(worker: worker, effort: .max, mode: .agent)
        XCTAssertEqual(lead.token, "@gpt-6.3-astra:codex")
        XCTAssertTrue(lead.canEdit("/example/shuttle"))
        XCTAssertFalse(lead.canEdit(nil))
        XCTAssertFalse(lead.canEdit(WithoutProject.folder))
        for mode in [AgentMode.ask, .plan] {
            XCTAssertFalse(HelperSelection.Lead(worker: worker, effort: .max, mode: mode).canEdit("/example/shuttle"))
        }
        let remote = Worker(agentID: worker.agentID, modelID: worker.modelID, placeID: "other")
        XCTAssertNil(HelperSelection.Lead(worker: remote, effort: .max, mode: .auto).token)
        let model = AgentInfo.Model(id: worker.modelID, name: "GPT-6.3-Astra", efforts: [.max])
        let agent = AgentInfo(id: "codex", name: "Codex", models: [model])
        let offline = AgentInfo(id: "codex", name: "Codex", state: .signedOut, models: [model])
        XCTAssertNil(HelperSelection.model(lead.token!, providers: [offline]))
        XCTAssertNil(HelperSelection.model("@gpt-6.3-astra:another", providers: [agent]))
        XCTAssertEqual(HelperSelection.model(lead.token!, providers: [agent])?.efforts, [.max])
    }

    func testSwarmCountAndEffortOnlyChangeTheTeamHeader() {
        let token = "@gpt-6.3-astra:codex"
        let original = "Fix totals\n1: change fare\n2: cover refunds"
        let draft = token + " " + original
        let three = HelperSelection.choosing(3, effort: .max, in: draft)
        XCTAssertEqual(three, token + " Swarm of 3 at Max\n" + original)
        XCTAssertEqual(HelperSelection.swarm(in: three)?.effort, .max)
        XCTAssertEqual(HelperSelection.selected(in: three), [token])
        let ordered = HelperSelection.planned(three, .ordered)
        XCTAssertEqual(ordered, token + " Swarm of 3 at Max\nWork in copies: Fix totals\n1: change fare\n2 after 1: cover refunds")
        let two = HelperSelection.choosing(2, effort: .high, in: ordered)
        XCTAssertEqual(two, ordered.replacingOccurrences(of: "3 at Max", with: "2 at High"))
        XCTAssertEqual(HelperSelection.choosing(1, effort: nil, in: three), draft)
        XCTAssertEqual(HelperSelection.toggling(token, in: three), original)
        XCTAssertEqual(HelperSelection.toggling("@other", in: three), three)
        XCTAssertEqual(HelperSelection.choosing(3, effort: nil, in: "@a @b review"), "@a @b review")
        XCTAssertEqual(HelperSelection.choosing(4, effort: .max, in: draft), draft)
        let empty = HelperSelection.choosing(2, effort: nil, in: token + " ")
        XCTAssertEqual(empty, token + " Swarm of 2\n")
        XCTAssertEqual(HelperSelection.swarm(in: empty)?.count, 2)
        XCTAssertNil(HelperSelection.swarm(in: token + " Swarm of 2 people visited"))
    }

    func testTeamPlanPreservesAssignments() {
        let draft = "@sonnet:claude @codex Fix totals\n1: update fare\n2: cover refunds"
        let ordered = HelperSelection.planned(draft, .ordered)
        XCTAssertEqual(ordered, "@sonnet:claude @codex Work in copies: Fix totals\n1: update fare\n2 after 1: cover refunds")
        XCTAssertEqual(HelperSelection.planned(ordered, .ordered), ordered)
        XCTAssertEqual(HelperSelection.planned(ordered, .review), ordered.replacingOccurrences(of: "Work in copies", with: "Review together"))
        XCTAssertEqual(HelperSelection.planned("@codex alone", .ordered), "@codex alone")
        XCTAssertEqual(HelperSelection.swapping(draft), "@codex @sonnet:claude Fix totals\n1: update fare\n2: cover refunds")
        let team = TeamEvidence(["team_id": "one", "owner": 2, "read_only": true, "separate_copy": true,
                                 "phase": "Reviewed", "after": [1], "reported": ["sample-model"]])
        XCTAssertEqual(team?.after, [1])
        XCTAssertEqual(team?.reported, "sample-model")
        XCTAssertEqual(team?.separate, true)
        XCTAssertNil(TeamEvidence(["owner": 2]))
    }

    func testHelperSelectionKeepsTheTaskAndDoesNotSendAnything() {
        let original = "Review apple.cpp\nCheck the material."
        let first = HelperSelection.toggling("@sonnet:claude", in: original)
        XCTAssertEqual(first, "@sonnet:claude " + original)
        let both = HelperSelection.toggling("@codex", in: first)
        XCTAssertEqual(both, "@sonnet:claude @codex " + original)
        XCTAssertEqual(HelperSelection.toggling("@codex", in: both), first)
        XCTAssertEqual(HelperSelection.toggling("@sonnet:claude", in: first), original)
        XCTAssertEqual(HelperSelection.toggling("@codex", in: ""), "@codex ")
        XCTAssertEqual(HelperSelection.toggling("@bad agent", in: original), original)
        let full = "@a @b @c Review"
        XCTAssertEqual(HelperSelection.toggling("@d", in: full), full)
    }

    func testGuestReplyStaysDismissedAfterLateCreation() throws {
        let client = APIClient(config: .init(macName: "Test", lanURL: "http://127.0.0.1:9", token: "test"))
        let socket = SessionSocket(sessionID: "s", apiClient: client)
        let created = Data(#"{"type":"guest_suggestion_created","suggestion":{"id":"a","session_id":"s","text":"Look here"}}"#.utf8)
        socket.handleIncomingData(created)
        socket.handleIncomingData(created)
        XCTAssertEqual(socket.guestSuggestions.map(\.text), ["Look here"])
        socket.handleIncomingData(Data(#"{"type":"guest_suggestion_updated","suggestion":{"id":"a","session_id":"s","status":"dismissed"}}"#.utf8))
        socket.handleIncomingData(created)
        XCTAssertTrue(socket.guestSuggestions.isEmpty)
        let raw = Data(#"{"id":"a","link":"https://relay.invalid/guest#once","pending_suggestions":2}"#.utf8)
        let guest = try JSONDecoder().decode(CreatedGuestLink.self, from: raw)
        XCTAssertEqual(guest.link.waitingSuggestions, 2)
        XCTAssertTrue(guest.url.hasSuffix("#once"))
    }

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

    func testAnotherModelStartsAtTheUsualSpeed() {
        let astra = Worker(agentID: "codex", modelID: "gpt-6.3-astra")
        var new = NewSession()
        new.worker = astra
        new.isFast = true
        new.worker = astra
        XCTAssertTrue(new.isFast)
        new.worker = Worker(agentID: "claude", modelID: "default")
        XCTAssertFalse(new.isFast)
    }

    func testSessionModes() throws {
        let decoder = JSONDecoder()
        let encoder = JSONEncoder()
        for enabled in [false, true] {
            let data = Data((enabled ? #"{"bypass_modes":true}"# : "{}").utf8)
            let status = try decoder.decode(ServerStatus.self, from: data)
            XCTAssertEqual(AgentMode.offered(bypass: status.bypassModes).count, enabled ? 5 : 4)
        }
        let worker = AgentInfo(id: "codex", name: "Codex")
        for mode in AgentMode.allCases {
            var item = session("s")
            item.agentMode = mode
            let create = CreateSessionRequest(title: nil, workspacePath: "/repo", modelID: "local",
                                              reasoningEffort: .medium, agentMode: mode, contextLength: 4096, autoApprove: false)
            let post = try encoder.encode(create)
            let patch = try encoder.encode(UpdateSessionRequest(agentMode: mode))
            let saved = try encoder.encode(item)
            XCTAssertEqual(try decoder.decode(SessionSummary.self, from: saved).agentMode, mode)
            XCTAssertEqual(try decoder.decode(CreateSessionRequest.self, from: post).agentMode, mode)
            XCTAssertEqual(try decoder.decode(UpdateSessionRequest.self, from: patch).agentMode, mode)
            let socket = try encoder.encode(ClientEvent.setMode(mode, bypass: false, code: nil))
            for data in [post, patch, saved, socket] {
                let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
                XCTAssertEqual(body["agent_mode"] as? String, mode == .bypass ? "auto" : mode.rawValue)
                XCTAssertEqual(body["bypass"] as? Bool ?? false, mode == .bypass)
            }
            XCTAssertEqual(Sure.draft(method: "POST", path: "/api/sessions", body: post) != nil, mode == .bypass)
            XCTAssertEqual(Sure.draft(method: "PATCH", path: "/api/sessions/s", body: patch) != nil, mode == .bypass)
            XCTAssertEqual(mode.showsSandbox(for: worker), mode == .agent)
            XCTAssertEqual(mode.reviewNote(for: worker)?.contains("Codex") == true, mode == .auto)
            var endpoint = worker
            endpoint.kind = .api
            XCTAssertEqual(mode.showsSandbox(for: endpoint), mode == .agent || mode == .auto)
            XCTAssertEqual(mode.showsSandbox(for: nil), mode == .agent || mode == .auto)
        }
        var active = session("s")
        active.agentMode = .bypass
        XCTAssertEqual(SessionChanges(mode: .auto).applied(to: active).agentMode, .bypass)
        let title = try encoder.encode(UpdateSessionRequest(title: "Fix"))
        XCTAssertEqual(try JSONSerialization.jsonObject(with: title) as? [String: String], ["title": "Fix"])
        var future = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(session("s"))) as? [String: Any])
        future["agent_mode"] = "future"
        future["bypass"] = true
        let data = try JSONSerialization.data(withJSONObject: [future])
        XCTAssertEqual(try decoder.decode([SessionSummary].self, from: data).first?.agentMode, .agent)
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

    func testNonTextReplacementKeepsEditsUntilDiscardSucceeds() async throws {
        let key = FileKey(place: .session("s"), path: "notes.txt")
        let service = MadeUpFiles([key: MadeUpFiles.file("notes")])
        let work = FileWork(key, service: service, pause: .seconds(30)) {
            CodeLook.of(key.path, ColorStore.shared.palette)
        }
        work.open()
        await work.settled()
        let text = try XCTUnwrap(work.text)
        text.storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "My ")
        text.didEdit(in: nil)
        XCTAssertTrue(work.hasUnsaved)
        await service.put(key, MadeUpFiles.file("image") { $0.kind = .picture })
        work.open()
        await work.settled()
        XCTAssertEqual(work.question, .replaced(.picture))
        XCTAssertEqual(work.text?.string, "My notes")
        work.save(isAsked: true)
        await service.set(failures: [.serverError(statusCode: 503, message: "Offline")])
        work.discardEdits()
        await work.settled()
        XCTAssertTrue(work.hasUnsaved)
        XCTAssertEqual(work.text?.string, "My notes")
        work.discardEdits()
        await work.settled()
        XCTAssertEqual(work.file?.kind, .picture)
        XCTAssertFalse(work.hasUnsaved)
        let saves = await service.saves
        XCTAssertEqual(saves, 0)
    }

    func testFileLookupRejectsStaleReturnAndKeepsPartialResults() async {
        let place = FilePlace.session("s")
        let key = FileKey(place: place, path: "notes.txt")
        let service = MadeUpFiles([key: .init(raw: "notes", first: "notes")])
        let lookup = FileLookup("notes")
        await lookup.load(service, in: place, contents: false)
        XCTAssertEqual(lookup.selection(for: "notes", chosen: "old"), key.path)
        XCTAssertNil(lookup.selection(for: "other", chosen: key.path))
        await service.set(failures: [.serverError(statusCode: 503, message: "Offline")])
        let partial = FileLookup("notes")
        await partial.load(service, in: place, contents: true)
        XCTAssertEqual(partial.problem, "Offline")
        XCTAssertFalse(partial.loading)
        XCTAssertEqual(partial.lines.first?.path, key.path)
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
        XCTAssertEqual(SessionLine(stopped).stackedReason, "field-notes\nstopped by you")
        var fresh = session("new")
        fresh.messageCount = 0
        XCTAssertEqual(SessionLine(fresh).stackedReason, "field-notes\nnot started")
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
        let defaults = try TestDefaults.make(in: self)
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

    private func makeApp() throws -> AppModel {
        let defaults = try TestDefaults.make(in: self)
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        return AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
    }

    private func localModel(_ id: String, state: ModelState, fits: Bool = true, line: String? = nil) -> ModelInfo {
        ModelInfo(id: id, displayName: id, fitsInMemory: fits, state: state, line: line)
    }

    func testOpenedRequestIsVisibleBeforeTheNextSessionPoll() throws {
        let app = try makeApp()
        app.openedRequest(session("review"))
        app.openedRequest(session("review", title: "Updated"))
        XCTAssertEqual(app.sessions.map(\.id), ["review"])
        XCTAssertEqual(app.session("review")?.title, "Updated")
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

    func testFirstAnswerRoutes() throws {
        let codex = AgentInfo(id: "codex", name: "Codex")
        let signedOut = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut, command: "claude auth login")
        XCTAssertFalse(signedOut.needsSetupHeading)
        XCTAssertEqual(signedOut.setupProblem, Copy.PullRequest.notSignedIn(host: signedOut.displayName, command: "claude auth login"))
        let large = localModel("Large", state: .tooLarge, fits: false)
        let small = localModel("Small", state: .ready)
        let cases: [([AgentInfo], [ModelInfo], FirstStartState.Primary)] = [
            ([], [], .model), ([codex], [], .folder), ([signedOut], [], .agent("claude")), ([], [large], .model)
        ]
        for (agents, models, expected) in cases {
            let app = try makeApp()
            let window = WindowModel()
            app.take([], PendingWork(), archivedCount: 0)
            app.setOverviewForTesting(models: models, agents: agents)
            XCTAssertEqual(app.firstStartLayout, .fullSetup)
            func next() -> FirstStartState.Primary {
                .choose(agents: app.agents, hasWorker: app.suggestedWorker != nil, hasFolder: window.new.folder != nil)
            }
            XCTAssertEqual(next(), expected)
            if expected == .model { app.setOverviewForTesting(models: models + [small], agents: agents) }
            if expected == .agent("claude") {
                app.setOverviewForTesting(models: [], agents: [AgentInfo(id: "claude", name: "Claude Code")])
            }
            XCTAssertEqual(next(), .folder)
            window.new.folder = WithoutProject.folder
            XCTAssertEqual(next(), .start)
            XCTAssertFalse(window.canSendFromStart(app: app))
            window.new.text = "How do weekends affect shipping dates?"
            XCTAssertTrue(window.canSendFromStart(app: app))
            window.new.text = ""
        }
    }

    func testWindowModelStartEligibilityAndQueuedStartLifecycle() throws {
        let app = try makeApp()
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

        XCTAssertTrue(window.canSendFromStart(suggestedWorker: nil, selectedDownload: running, models: [], isConnected: true))
        XCTAssertTrue(window.canSendFromStart(suggestedWorker: nil, selectedDownload: paused, models: [], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: nil, selectedDownload: failed, models: [], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: nil, selectedDownload: helper, models: [], isConnected: true))
        window.new.worker = nil
        XCTAssertTrue(window.canSendFromStart(suggestedWorker: claude, selectedDownload: nil, models: [], agents: [claudeReady], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: claude, selectedDownload: nil, models: [], agents: [claudeSignedOut], isConnected: true))
        XCTAssertFalse(window.canSendFromStart(suggestedWorker: Worker(modelID: "missing"), selectedDownload: nil, models: [readyModel], isConnected: true))
        window.new.worker = Worker(modelID: "download:d1")

        // Auto still checks keys.
        XCTAssertEqual(window.armQueuedStart(download: running, app: app), .needsKeyReview)
        XCTAssertNil(window.queuedStart)
        XCTAssertNil(window.ask)

        window.keys.leave(window.new.text)
        guard case let .armed(armed) = window.armQueuedStart(download: running, app: app) else {
            XCTFail("Expected QueuedStart to arm after key review")
            return
        }
        XCTAssertNil(window.ask)
        XCTAssertEqual(armed.draft.mode, .auto)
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
        window.keys.read(window.new.text)
        window.keys.leave(window.new.text)
        _ = window.armQueuedStart(download: running, app: app)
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
        window.keys.read(window.new.text)
        window.keys.leave(window.new.text)
        _ = window.armQueuedStart(download: running, app: app)
        XCTAssertNotNil(window.queuedStart)
        window.new.text += " now"
        window.disarmQueuedStartIfNeeded(fallbackFolder: nil)
        XCTAssertNil(window.queuedStart)
        XCTAssertTrue(window.new.text.hasSuffix(" now"))

        window.keys.read(window.new.text)
        window.keys.leave(window.new.text)
        _ = window.armQueuedStart(download: running, app: app)
        XCTAssertNotNil(window.queuedStart)
        window.new.worker = claude
        window.disarmQueuedStartIfNeeded(fallbackFolder: nil)
        XCTAssertNil(window.queuedStart)
        XCTAssertEqual(window.new.worker, claude)

        window.new.worker = Worker(modelID: "download:d1")
        window.keys.read(window.new.text)
        window.keys.leave(window.new.text)
        _ = window.armQueuedStart(download: running, app: app)
        XCTAssertNotNil(window.queuedStart)
        window.new.folder = "/Users/sam/Developer/other"
        window.disarmQueuedStartIfNeeded(fallbackFolder: nil)
        XCTAssertNil(window.queuedStart)
        XCTAssertEqual(window.new.folder, "/Users/sam/Developer/other")

        window.keys.read(window.new.text)
        window.keys.leave(window.new.text)
        _ = window.armQueuedStart(download: running, app: app)
        XCTAssertNotNil(window.queuedStart)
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

    @MainActor
    func testAFormulaIsDrawnWithTheFontThatLiesInTheApp() {
        XCTAssertNotNil(MathPicture.of("\\frac{a}{b}", isDisplay: true, fontSize: 15))
    }

    func testOpeningAFileLeavesTheTextOfATableBehind() {
        let window = WindowModel(session: "s")
        window.openFile("prices.csv")
        window.isTableText = true
        window.openFile("notes.txt")
        XCTAssertFalse(window.isTableText)
        XCTAssertFalse(window.isAsText)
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
        for width: CGFloat in [780, 1000, 1039, 1040, 1440] {
            let open = WindowSpace(width: width, showsSidebar: true, hasSide: true, wanted: 5000)
            let closed = WindowSpace(width: width, showsSidebar: true, hasSide: false, wanted: 5000)
            XCTAssertFalse(open.sideCovers)
            XCTAssertEqual(width - open.sidebar - open.side, 420)
            XCTAssertEqual(open.sidebar, width < 1040 ? 0 : closed.sidebar)
            XCTAssertGreaterThan(closed.sidebar, 0)
        }
        let small = WindowSpace(width: 720, showsSidebar: true, hasSide: true, wanted: 420)
        XCTAssertTrue(small.sideCovers)
        XCTAssertEqual(small.side, 460)
        let large = WindowSpace(width: 1400, showsSidebar: true, hasSide: true, wanted: 420)
        XCTAssertFalse(large.sideCovers)
        XCTAssertEqual(large.side, 420)
        XCTAssertEqual(WindowSpace(width: 1400, showsSidebar: true, hasSide: true, wanted: 5000).side, 680)
        XCTAssertEqual(WindowSpace(width: 1400, showsSidebar: true, hasSide: true, wanted: 10).side, 360)
        XCTAssertEqual(WindowSpace(width: 1000, showsSidebar: true, hasSide: false, wanted: 420).side, 0)
    }

    // MARK: - Keys and choices

    #if HG_TESTING
    func testDictateNeverStartsWithAnAttachedClipOrWhileTheQueueLoads() throws {
        let desk = Desk(app: try makeApp())
        let window = WindowModel()
        desk.setCurrentForTesting(window)
        XCTAssertTrue(desk.can(.dictate))
        XCTAssertFalse(desk.can(.readAloud))
        window.startVoice.state.attachedClip = AudioPayload(id: "clip", rawData: Data([1]), durationSeconds: 1)
        XCTAssertFalse(desk.can(.dictate))
        window.startVoice.removeClip()
        window.showDecisions()
        XCTAssertFalse(desk.can(.dictate))
        XCTAssertFalse(desk.can(.readAloud))
    }
    #endif

    func testDecisionShortcuts() {
        XCTAssertEqual(AppCommand.decisions.keys, "⌥⌘J")
        XCTAssertEqual(AppCommand.dictate.keys, "⌥⌘M")
        XCTAssertEqual(AppCommand.readAloud.keys, "⌃⌘L")
    }

    func testNoTwoCommandsShareAKey() throws {
        let app = try makeApp()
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

    func testChoicesIncludeAutoAndIgnoreUnconfirmedBypass() throws {
        let defaults = try TestDefaults.make(name: "net.oovra.hypergravity.mac.tests.choices", in: self)

        let first = Preferences(defaults: defaults)
        XCTAssertFalse(first.hasQuickQuestion)
        XCTAssertTrue(first.keepsAwake)
        first.hasQuickQuestion = true
        first.keepsAwake = false
        first.quickQuestionKey = KeyChoice(code: 5, modifiers: NSEvent.ModifierFlags.control.rawValue, character: "g")
        let codex = Worker(agentID: "codex", modelID: "default").modeAgent(in: [])
        XCTAssertFalse(AgentMode.auto.showsSandbox(for: codex))
        let endpoint = Worker(agentID: "api:local", modelID: "default").modeAgent(in: [])
        XCTAssertTrue(AgentMode.auto.showsSandbox(for: endpoint))
        let pi = Worker(agentID: "pi", modelID: "default").modeAgent(in: [])
        XCTAssertEqual(AgentMode.auto.reviewNote(for: pi), Copy.Freely.pi)
        XCTAssertEqual(NewSession().mode, .auto)
        XCTAssertEqual(first.lastMode, .auto)
        XCTAssertEqual(AgentMode.plan.remembered(after: .bypass, in: "/repo"), .plan)
        XCTAssertEqual(AgentMode.plan.remembered(after: .auto, in: "/repo"), .auto)
        XCTAssertEqual(AgentMode.auto.remembered(after: .ask, in: ConversationDisplay.questionFolder), .auto)
        first.lastMode = .plan
        XCTAssertEqual(Preferences(defaults: defaults).lastMode, .plan)
        first.lastMode = .auto
        first.used(folder: "/a")
        first.used(folder: "/b")
        first.used(folder: "/a")

        let second = Preferences(defaults: defaults)
        XCTAssertTrue(second.hasQuickQuestion)
        XCTAssertFalse(second.keepsAwake)
        XCTAssertEqual(second.quickQuestionKey.text, "⌃G")
        XCTAssertEqual(second.lastMode, .auto)
        defaults.set("bypass", forKey: "LastMode")
        XCTAssertEqual(Preferences(defaults: defaults).lastMode, .auto)
        defaults.set("future", forKey: "LastMode")
        XCTAssertEqual(Preferences(defaults: defaults).lastMode, .auto)
        XCTAssertEqual(second.recentFolders, ["/a", "/b"])
    }

    func testCommandSummariesShorteningAndSubagentPinning() {
        let summarized = ToolCallItem(
            id: "c1",
            name: "run_command",
            argumentsJSON: #"{"command":"git show 1234 && echo done","summary":"Check commit details"}"#,
            status: .completed
        )
        XCTAssertTrue(StepWords.describe(summarized).plain.contains("Check commit details"))
        XCTAssertFalse(StepWords.describe(summarized).plain.contains("echo done"))

        let pending = ToolCallItem(
            id: "c2",
            name: "run_command",
            argumentsJSON: #"{"command":"rm -rf build && echo ok","summary":"Clean folder"}"#,
            status: .pendingApproval
        )
        XCTAssertTrue(StepWords.describe(pending).plain.contains("rm -rf build"))
        XCTAssertFalse(StepWords.describe(pending).plain.contains("Clean folder"))

        XCTAssertEqual(StepWords.shortCommand("cd /repo && git status && echo done"), "git status …")
        XCTAssertLessThanOrEqual(StepWords.shortCommand(String(repeating: "a", count: 120)).count, 74)

        let helper = ToolCallItem(
            id: "h1",
            name: "helper",
            argumentsJSON: #"{"agent":"Bug Investigator (Gemini Neon)","task":"Inspect acp.py"}"#,
            status: .running
        )
        XCTAssertTrue(StepWords.hasDetails(helper))
        XCTAssertEqual(StepWords.askedTask(helper), "Inspect acp.py")

        let steps = [
            TranscriptStep(id: "s0", tools: [summarized]),
            TranscriptStep(id: "s1", tools: [helper]),
            TranscriptStep(id: "s2", tools: [summarized]),
            TranscriptStep(id: "s3", tools: [summarized]),
            TranscriptStep(id: "s4", tools: [summarized]),
            TranscriptStep(id: "s5", tools: [summarized]),
        ]
        let view = ConversationDisplay.partition(steps, quiet: false, expanded: false, visible: 3)
        XCTAssertEqual(view.hiddenCount, 2)
        XCTAssertEqual(view.pinned.map(\.id), ["s1"])
        XCTAssertEqual(view.shown.map(\.id), ["s3", "s4", "s5"])
        XCTAssertEqual(WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false), [.changes, .files, .env])
        XCTAssertTrue(WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false, hasAgents: true).contains(.agents))
        XCTAssertTrue(WindowModel.Side.tabs(open: .agents, hasPlan: false, hasChecks: false, hasAgents: false).contains(.agents))

        let followUp = ToolCallItem(
            id: "m1",
            name: "helper",
            argumentsJSON: #"{"agent":"Bug Investigator (Gemini Neon)","task":"Check Steps.swift"}"#,
            status: .completed,
            parentCallID: "h1"
        )
        let msg = ChatMessage(id: "msg1", sessionID: "s1", role: .assistant, content: "", toolCalls: [helper, followUp])
        let collected = AgentsPanelView.collect(from: [msg])
        XCTAssertEqual(collected.count, 1)
        XCTAssertEqual(collected[0].children.map(\.id), ["m1"])
        let named = ToolCallItem(
            id: "model", name: "helper",
            argumentsJSON: #"{"agent":"Claude Code","model":"sonnet","model_name":"Sonnet 5.6","session":"child","task":"Check the mesh"}"#,
            status: .running
        )
        let updating = ChatMessage(id: "record", sessionID: "s1", role: .assistant, content: "", toolCalls: [named])
        XCTAssertEqual(AgentsPanelView.collect(from: [updating]).first?.model, "Sonnet 5.6")

        XCTAssertEqual(ProviderMark.canonicalID(for: "antigravity"), "antigravity")
        XCTAssertEqual(ProviderMark.canonicalID(for: "agy"), "antigravity")
        XCTAssertEqual(ProviderMark.canonicalID(for: "Gemini Neon (High)"), "gemini neon (high)")
        XCTAssertEqual(ProviderMark.canonicalID(for: "my-gemini-proxy"), "my-gemini-proxy")
        XCTAssertEqual(ProviderMark.canonicalID(for: "custom-gpt-4"), "custom-gpt-4")
        XCTAssertEqual(ProviderMark.canonicalID(for: "openai-compatible"), "openai-compatible")
        XCTAssertEqual(ProviderMark.displayName(for: "my-gemini-proxy"), "my-gemini-proxy")
        XCTAssertEqual(ProviderMark.displayName(for: "custom-gpt-4"), "custom-gpt-4")
        XCTAssertEqual(ProviderMark.displayName(for: "antigravity"), "Antigravity")
        XCTAssertEqual(ProviderMark.displayName(for: "claude"), "Claude Code")
        XCTAssertEqual(ProviderMark.displayName(for: "claude-code"), "Claude Code")
        XCTAssertEqual(ProviderMark.displayName(for: "codex"), "Codex")

        // Completed historical swarm does not flip back to .working when parentIsActive is true.
        let swarmAdd = ToolCallItem(
            id: "sw1",
            name: "helper",
            argumentsJSON: #"{"provider":"antigravity","kind":"swarm","swarm_action":"add","swarm_title":"UI Review","agent":"reviewer","task":"Inspect","worker_count":2,"swarm_workers":[{"name":"reviewer-1","task":"Check Mac"},{"name":"reviewer-2","task":"Check iOS"}]}"#,
            status: .completed
        )
        let swarmKill = ToolCallItem(
            id: "sw2",
            name: "helper",
            argumentsJSON: #"{"provider":"antigravity","kind":"swarm","swarm_action":"kill","agent":"reviewer-1"}"#,
            status: .completed,
            parentCallID: "sw1"
        )
        let swarmMsg = ChatMessage(id: "msg2", sessionID: "s1", role: .assistant, content: "", toolCalls: [swarmAdd, swarmKill])
        let swarmEntries = AgentsPanelView.collect(from: [swarmMsg], parentAgentID: "antigravity", parentIsActive: true)
        XCTAssertEqual(swarmEntries.count, 1)
        XCTAssertEqual(swarmEntries[0].providerID, "antigravity")
        XCTAssertEqual(swarmEntries[0].swarmWorkers.count, 2)
        XCTAssertEqual(swarmEntries[0].activeCount, 0)
        XCTAssertEqual(swarmEntries[0].swarmWorkers[0].status, .unfinished)
        XCTAssertEqual(swarmEntries[0].swarmWorkers[1].status, .arrived)

        // Running swarm, scoped kill across reused names, scoped model override, error, and rejected statuses.
        let swarmA = ToolCallItem(
            id: "swA",
            name: "helper",
            argumentsJSON: #"{"provider":"antigravity","kind":"swarm","swarm_action":"add","agent":"reviewer","model":"flash","swarm_workers":[{"name":"reviewer-1","task":"A1"},{"name":"reviewer-2","task":"A2"}]}"#,
            status: .running
        )
        let swarmAKill = ToolCallItem(
            id: "swAKill",
            name: "helper",
            argumentsJSON: #"{"provider":"antigravity","kind":"swarm","swarm_action":"kill","agent":"reviewer-1"}"#,
            status: .completed,
            parentCallID: "swA"
        )
        let swarmAModel = ToolCallItem(
            id: "swAModel",
            name: "helper",
            argumentsJSON: #"{"provider":"antigravity","kind":"swarm","swarm_action":"model","agent":"reviewer-2","model":"pro"}"#,
            status: .completed,
            parentCallID: "swA"
        )
        let swarmB = ToolCallItem(
            id: "swB",
            name: "helper",
            argumentsJSON: #"{"provider":"codex","kind":"swarm","swarm_action":"add","agent":"reviewer","model":"o4","swarm_workers":[{"name":"reviewer-1","task":"B1"}]}"#,
            status: .running
        )
        let swarmErr = ToolCallItem(
            id: "swErr",
            name: "helper",
            argumentsJSON: #"{"provider":"codex","kind":"swarm","swarm_action":"add","agent":"broken","swarm_workers":[{"name":"broken-1","task":"Fail"}]}"#,
            status: .error
        )
        let swarmRej = ToolCallItem(
            id: "swRej",
            name: "helper",
            argumentsJSON: #"{"provider":"codex","kind":"swarm","swarm_action":"add","agent":"denied","swarm_workers":[{"name":"denied-1","task":"Deny"}]}"#,
            status: .rejected
        )
        let swarmExplicit = ToolCallItem(
            id: "swExp",
            name: "helper",
            argumentsJSON: #"{"provider":"claude","kind":"swarm","swarm_action":"add","agent":"explicit","swarm_workers":[{"name":"explicit-1","task":"Run","status":"working"},{"name":"explicit-2","task":"Stop","status":"killed"}]}"#,
            status: .completed
        )
        let multiMsg = ChatMessage(
            id: "msg3",
            sessionID: "s1",
            role: .assistant,
            content: "",
            toolCalls: [swarmA, swarmAKill, swarmAModel, swarmB, swarmErr, swarmRej, swarmExplicit]
        )
        let multi = AgentsPanelView.collect(from: [multiMsg], parentAgentID: "antigravity", parentIsActive: false)
        XCTAssertEqual(multi.count, 5)
        XCTAssertEqual(multi[0].swarmWorkers[0].status, .unfinished)
        XCTAssertEqual(multi[0].swarmWorkers[1].status, .working)
        XCTAssertEqual(multi[0].swarmWorkers[1].model, "pro")
        XCTAssertEqual(multi[1].swarmWorkers[0].status, .working)
        XCTAssertEqual(multi[1].swarmWorkers[0].model, "o4")
        XCTAssertEqual(multi[2].swarmWorkers[0].status, .failed)
        XCTAssertEqual(multi[3].swarmWorkers[0].status, .unfinished)
        XCTAssertEqual(multi[4].swarmWorkers[0].status, .working)
        XCTAssertEqual(multi[4].swarmWorkers[1].status, .unfinished)

        let cached1 = AgentsPanelView.collectCached(from: [multiMsg], parentAgentID: "antigravity", parentIsActive: false)
        let streamMsg = ChatMessage(
            id: "msg3",
            sessionID: "s1",
            role: .assistant,
            content: "streaming text delta",
            toolCalls: [swarmA, swarmAKill, swarmAModel, swarmB, swarmErr, swarmRej, swarmExplicit]
        )
        let cached2 = AgentsPanelView.collectCached(from: [streamMsg], parentAgentID: "antigravity", parentIsActive: false)
        XCTAssertEqual(cached1, cached2)

        // Streaming tool output updates on a helper call invalidate the cache so detailView stays live.
        let swarmAUpdated = ToolCallItem(
            id: "swA",
            name: "helper",
            argumentsJSON: swarmA.argumentsJSON,
            status: .running,
            output: "Progress update from worker"
        )
        let outputMsg = ChatMessage(
            id: "msg3",
            sessionID: "s1",
            role: .assistant,
            content: "streaming text delta",
            toolCalls: [swarmAUpdated, swarmAKill, swarmAModel, swarmB, swarmErr, swarmRej, swarmExplicit]
        )
        let cached3 = AgentsPanelView.collectCached(from: [outputMsg], parentAgentID: "antigravity", parentIsActive: false)
        XCTAssertEqual(cached3[0].helper.output, "Progress update from worker")
    }

    func testTheFirstPortCanBeChosen() {
        XCTAssertEqual(SavedSettings.firstPort([:]), 8765)
        XCTAssertEqual(SavedSettings.firstPort(["HYPERGRAVITY_PORT": "18765"]), 18765)
        XCTAssertEqual(SavedSettings.firstPort(["HYPERGRAVITY_PORT": "none"]), 8765)
    }

    func testKeepingAwakeCanBeTakenBack() {
        let awake = KeepAwake(onAC: { true })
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
        XCTAssertEqual(empty.title, Copy.FirstStart.noAgentOrModel)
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
        XCTAssertEqual(ineligibleOnly.title, Copy.FirstStart.noAgentOrModel)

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
        XCTAssertEqual(checking.title, "This computer")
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
        XCTAssertEqual(notInstalled.note, "Needed for models on this computer.")

        let closed = MacSentence(
            supervisorState: running,
            modelServer: .closed,
            readySummary: MacReadySummary(agents: [], models: [])
        )
        XCTAssertEqual(closed.title, "LM Studio isn’t open")
        XCTAssertEqual(closed.note, "Open it to run models on this computer.")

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
        XCTAssertEqual(closedDefaultWithAgent.note, "Open it to run models on this computer.")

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
        XCTAssertEqual(oneRestart.title, Copy.FirstStart.noAgentOrModel)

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
        XCTAssertEqual(portTaken.note, "Another program is using Hypergravity’s connection.")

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

    // MARK: - Merge queue, PR tab, and why-line popover

    func testRequestTabAndWhyLineWindowLifecycle() {
        XCTAssertEqual(
            WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: true, hasRequest: true),
            [.request, .changes, .checks, .files, .env]
        )
        XCTAssertEqual(
            WindowModel.Side.tabs(open: .request, hasPlan: false, hasChecks: false, hasRequest: false),
            [.request, .changes, .files, .env]
        )
        XCTAssertEqual(WindowModel.Side.request.title(requestNumber: 214), "PR 214")
        XCTAssertEqual(WindowModel.Side.request.title(), "PR")
        XCTAssertNil(WindowModel.Side.request.place)

        let window = WindowModel()
        window.show("a")
        window.openRequestTab()
        XCTAssertEqual(window.side, .request)
        window.openWhyLine(path: "/repo", file: "router.ts", line: 0, sessionID: "a")
        XCTAssertEqual(window.whyLine?.line, 1)
        XCTAssertEqual(window.whyLine?.displayLocation, "router.ts:1")

        window.openMessage(sessionID: "b", messageID: "m-1")
        XCTAssertEqual(window.sessionID, "b")
        XCTAssertNil(window.side)
        XCTAssertNil(window.whyLine)
        XCTAssertEqual(window.messageTarget?.sessionID, "b")
        XCTAssertEqual(window.messageTarget?.messageID, "m-1")

        window.openWhyLine(path: "/repo", file: "a.swift", line: 9, sessionID: "b")
        window.open(.checks)
        XCTAssertNil(window.whyLine)

        window.open(.changes)
        window.openWhyLine(path: "/repo", file: "a.swift", line: 9, sessionID: "b")
        window.toggle(.changes)
        XCTAssertNil(window.side)
        XCTAssertNil(window.whyLine)

        window.open(.changes)
        window.openWhyLine(path: "/repo", file: "a.swift", line: 9, sessionID: "b")
        window.closeSide()
        XCTAssertNil(window.side)
        XCTAssertNil(window.whyLine)

        window.openWhyLine(path: "/repo", file: "a.swift", line: 9, sessionID: "b")
        window.showProject("/repo")
        XCTAssertNil(window.whyLine)
        XCTAssertNil(window.messageTarget)

        let single = WindowModel(session: "only")
        single.openMessage(sessionID: "other", messageID: "m-9")
        XCTAssertNil(single.messageTarget)
        single.openMessage(sessionID: "only", messageID: "m-2")
        XCTAssertEqual(single.messageTarget?.messageID, "m-2")

        // Cross-window forwarding preserves messageID for both existing session windows and main window.
        let otherWindow = WindowModel(session: "other")
        var shownExisting: String?
        let mainWindow = WindowModel()
        WhyLineNavigation.openMessage(
            from: single,
            targetSessionID: "other",
            messageID: "m-42",
            existingWindow: { $0 == "other" ? otherWindow : nil },
            showExisting: { shownExisting = $0 },
            openMainWindow: { mainWindow }
        )
        XCTAssertEqual(shownExisting, "other")
        XCTAssertEqual(otherWindow.messageTarget?.sessionID, "other")
        XCTAssertEqual(otherWindow.messageTarget?.messageID, "m-42")
        XCTAssertNil(mainWindow.messageTarget)

        WhyLineNavigation.openMessage(
            from: single,
            targetSessionID: "third",
            messageID: "m-7",
            existingWindow: { _ in nil },
            showExisting: { _ in XCTFail("Expected main window path") },
            openMainWindow: { mainWindow }
        )
        XCTAssertEqual(mainWindow.sessionID, "third")
        XCTAssertEqual(mainWindow.messageTarget?.sessionID, "third")
        XCTAssertEqual(mainWindow.messageTarget?.messageID, "m-7")
    }

    func testPullRequestsStandOnlyWhereThereIsAHost() {
        XCTAssertFalse(ProjectMergePolicy.showsRequests(host: ProjectHost(), count: 0))
        XCTAssertFalse(ProjectMergePolicy.showsRequests(host: nil, count: 0))
        XCTAssertTrue(ProjectMergePolicy.showsRequests(host: ProjectHost(kind: .github), count: 0))
    }

    func testProjectMergePolicyGuardsAndFormatting() {
        XCTAssertNil(ProjectMergePolicy.mergeButtonTitle(eligibleCount: 0, branch: "main", hasQueue: true))
        XCTAssertNil(ProjectMergePolicy.mergeButtonTitle(eligibleCount: 3, branch: "main", hasQueue: false))
        XCTAssertEqual(ProjectMergePolicy.mergeButtonTitle(eligibleCount: 1, branch: "main", hasQueue: true), "Merge into main")
        XCTAssertEqual(ProjectMergePolicy.mergeButtonTitle(eligibleCount: 3, branch: "main", hasQueue: true), "Merge all 3")

        let eligible = (1...200).map { MergeQueue.Eligible(sessionID: "s\($0)", title: "Session \($0)") }
        let preview = ProjectMergePolicy.visibleConfirmTitles(from: eligible)
        XCTAssertEqual(preview.shown.count, 8)
        XCTAssertEqual(preview.moreCount, 192)

        let item1 = MergeQueue.Item(sessionID: "s1", title: "Rate limits", place: 1, step: "prove", line: "Verifying lines in main")
        let item2 = MergeQueue.Item(sessionID: "s2", title: "Cache headers", place: 2, step: "wait", line: "", parentBranch: "hyg/rate-limits")
        let item3 = MergeQueue.Item(sessionID: "s3", title: "Retry logic", place: 3, step: "compare", line: "", resolveRound: 1)
        var parentSession = session("s1", title: "Rate limits")
        parentSession.branch = "hyg/rate-limits"

        XCTAssertEqual(ProjectMergePolicy.queueMark(for: item1), .working)
        XCTAssertEqual(ProjectMergePolicy.queueMark(for: item2), .ready)
        XCTAssertEqual(ProjectMergePolicy.queueMark(for: item3), .waiting)
        XCTAssertEqual(ProjectMergePolicy.queueLine(for: item2, in: [item1, item2, item3]), "Waiting for Rate limits")
        XCTAssertEqual(ProjectMergePolicy.queueLine(for: item3, in: [item1, item2, item3]), "Resolving clash")
        XCTAssertEqual(
            ProjectMergePolicy.stackParentLabel(parentBranch: "hyg/rate-limits", eligible: eligible, items: [item1, item2], sessions: [parentSession]),
            "Stacked on Rate limits"
        )
        XCTAssertEqual(
            ProjectMergePolicy.readyOutsideQueue(eligible: Array(eligible.prefix(3)), items: [item1, item2]).map(\.sessionID),
            ["s3"]
        )

        let now = TimestampFormatter.parse("2026-12-26T00:00:00Z")!
        XCTAssertEqual(ProjectMergePolicy.trashCountdownText(autoTrashAt: "2026-12-26T17:10:00Z", now: now), "Moves to Trash in 18 h")
        XCTAssertNil(ProjectMergePolicy.trashCountdownText(autoTrashAt: nil, now: now))

        let signedOut = ProjectHost(kind: .gitlab, cli: "glab", signedIn: false)
        XCTAssertEqual(
            ProjectMergePolicy.hostNotSignedInNote(signedOut),
            "Not signed in to GitLab. Run `glab auth login` in Terminal."
        )
        XCTAssertNil(ProjectMergePolicy.hostNotSignedInNote(ProjectHost(kind: .github, cli: "gh", signedIn: true)))

        XCTAssertFalse(ProjectMergePolicy.shouldShowMergeRules(snapshot: nil))
        XCTAssertFalse(ProjectMergePolicy.shouldShowMergeRules(snapshot: ProjectMergeSnapshot(path: "/repo")))
        XCTAssertTrue(ProjectMergePolicy.shouldShowMergeRules(snapshot: ProjectMergeSnapshot(path: "/repo", hasAutoTrashSetting: true, autoTrashHours: nil)))

        let customOptions = ProjectMergePolicy.autoTrashOptions(currentHours: 48)
        XCTAssertEqual(customOptions.map(\.hours), [nil, 24, 48, 168])

        XCTAssertFalse(ProjectMergePolicy.canStartIssue(isReadOnly: false, hasHandler: false))
        XCTAssertFalse(ProjectMergePolicy.canStartIssue(isReadOnly: true, hasHandler: true))
        XCTAssertTrue(ProjectMergePolicy.canStartIssue(isReadOnly: false, hasHandler: true))

        let extraReasons = ProjectMergePolicy.unshownRefusalReasons(
            ["s1": "tip moved", "s2": "still ready", "s9": "   "],
            ready: [MergeQueue.Eligible(sessionID: "s2", title: "Cache headers")],
            items: [],
            sessions: [parentSession],
            submittedTitles: ["s3": "Retry logic"]
        )
        XCTAssertEqual(extraReasons, [ProjectMergePolicy.RefusalReasonRow(sessionID: "s1", label: "Rate limits", reason: "tip moved")])

        let fallbackReasons = ProjectMergePolicy.unshownRefusalReasons(
            ["s3": "checks stale"],
            ready: [],
            items: [],
            sessions: [],
            submittedTitles: ["s3": "Retry logic"]
        )
        XCTAssertEqual(fallbackReasons, [ProjectMergePolicy.RefusalReasonRow(sessionID: "s3", label: "Retry logic", reason: "checks stale")])
    }

    func testGitDraftPolicyGuardsSessionFormAndRoute404() {
        let token = GitDraftToken(generation: 3, sessionID: "a", form: .commit)
        XCTAssertTrue(GitDraftPolicy.shouldApply(replyToken: token, currentGeneration: 3, currentSessionID: "a", currentForm: .commit))
        XCTAssertFalse(GitDraftPolicy.shouldApply(replyToken: token, currentGeneration: 4, currentSessionID: "a", currentForm: .commit))
        XCTAssertFalse(GitDraftPolicy.shouldApply(replyToken: token, currentGeneration: 3, currentSessionID: "b", currentForm: .commit))
        XCTAssertFalse(GitDraftPolicy.shouldApply(replyToken: token, currentGeneration: 3, currentSessionID: "a", currentForm: .pullRequest))

        XCTAssertTrue(GitDraftPolicy.isUnsupportedError(APIError.serverError(statusCode: 404, message: "Not Found")))
        XCTAssertTrue(GitDraftPolicy.isUnsupportedError(APIError.serverError(statusCode: 404, message: "")))
        XCTAssertTrue(GitDraftPolicy.isUnsupportedError(APIError.serverError(statusCode: 405, message: "Method Not Allowed")))
        XCTAssertFalse(GitDraftPolicy.isUnsupportedError(APIError.serverError(statusCode: 404, message: "Session not found")))
        XCTAssertFalse(GitDraftPolicy.isUnsupportedError(APIError.serverError(statusCode: 500, message: "Failed")))
    }

    func testProjectMergeModelHandlesOlderHelperRefusalAndRuleValidation() async {
        let helper = FakeProjectMergeHelper()
        await helper.setSnapshotError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let oldModel = ProjectMergeModel(path: "/repo", client: helper)
        await oldModel.load()
        XCTAssertNil(oldModel.snapshot)
        XCTAssertNil(oldModel.problem)
        XCTAssertFalse(oldModel.capabilities.mergeQueue)
        XCTAssertFalse(oldModel.capabilities.hasRules)

        let s1 = MergeQueue.Eligible(sessionID: "s1", title: "Rate limits", tip: "t1", tree: "tr1")
        let s2 = MergeQueue.Eligible(sessionID: "s2", title: "Cache headers", tip: "t2", tree: "tr2")
        let snapshot = ProjectMergeSnapshot(
            path: "/repo",
            target: "main",
            mergeQueue: MergeQueue(batchID: "b1", eligible: [s1], items: [MergeQueue.Item(sessionID: "s0", title: "First", place: 1, step: "merge")]),
            hasAutoTrashSetting: true,
            autoTrashHours: 24,
            stripAgentNames: false,
            fetchBeforeMerge: true,
            host: ProjectHost(kind: .github, cli: "gh", signedIn: true, account: "sam", accounts: ["sam"])
        )
        await helper.setSnapshotError(nil)
        await helper.setSnapshot(snapshot)
        await helper.setRequestsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await helper.setIssuesError(APIError.serverError(statusCode: 404, message: "Not Found"))

        var cancelledItems: [String] = []
        let model = ProjectMergeModel(path: "/repo", client: helper) { id in
            cancelledItems.append(id)
            return nil
        }
        await model.load()
        XCTAssertTrue(model.capabilities.mergeQueue)
        XCTAssertFalse(model.capabilities.requests)
        XCTAssertFalse(model.capabilities.issues)
        XCTAssertNil(model.requestsProblem)
        XCTAssertNil(model.issuesProblem)

        let refusal = MergeAllRefusal(detail: "Moved.", eligible: [s2], reasons: ["s1": "stale"])
        await helper.setMergeAllError(MergeAllError.refused(refusal))
        let outcome = await model.startMergeAll(target: "main", sessions: [s1], autoResolve: true)
        XCTAssertEqual(outcome, .refused)
        XCTAssertEqual(model.eligible, [s2])
        XCTAssertEqual(model.refusalReasons, ["s1": "stale"])
        XCTAssertEqual(model.problem, "Moved.")

        // 409 with empty reasons still closes as .refused and updates eligible.
        await helper.setMergeAllError(MergeAllError.refused(MergeAllRefusal(detail: "Target moved.", eligible: [s1], reasons: [:])))
        let targetMovedOutcome = await model.startMergeAll(target: "main", sessions: [s2], autoResolve: true)
        XCTAssertEqual(targetMovedOutcome, .refused)
        XCTAssertEqual(model.eligible, [s1])
        XCTAssertEqual(model.problem, "Target moved.")

        // Malformed empty 409 still returns .refused and refreshes instead of wiping eligible.
        await helper.setMergeAllError(MergeAllError.refused(MergeAllRefusal()))
        let emptyRefusalOutcome = await model.startMergeAll(target: "main", sessions: [s1], autoResolve: true)
        XCTAssertEqual(emptyRefusalOutcome, .refused)
        XCTAssertEqual(model.eligible, [s1])
        XCTAssertEqual(model.problem, Copy.Row.changedMeanwhile)

        // 409 missing `eligible` (decoded as []) refreshes snapshot instead of wiping eligible, keeps reasons, and later refresh clears them.
        await helper.setMergeAllError(MergeAllError.refused(MergeAllRefusal(detail: "Session state changed.", eligible: [], reasons: ["s1": "tip moved"])))
        let missingEligibleOutcome = await model.startMergeAll(target: "main", sessions: [s1], autoResolve: true)
        XCTAssertEqual(missingEligibleOutcome, .refused)
        XCTAssertEqual(model.eligible, [s1])
        XCTAssertEqual(model.refusalReasons, ["s1": "tip moved"])
        XCTAssertEqual(model.lastSubmittedTitles["s1"], "Rate limits")
        XCTAssertEqual(model.problem, "Session state changed.")
        await model.refreshSnapshot()
        XCTAssertTrue(model.refusalReasons.isEmpty)
        XCTAssertTrue(model.lastSubmittedTitles.isEmpty)

        // Non-409 failures return .failed so the confirm sheet stays open showing the error.
        await helper.setMergeAllError(APIError.serverError(statusCode: 500, message: "Server down"))
        let serverErrorOutcome = await model.startMergeAll(target: "main", sessions: [s1], autoResolve: true)
        XCTAssertEqual(serverErrorOutcome, .failed)
        XCTAssertEqual(model.problem, "Server down")

        // Route-level 404s keep sections enabled and surface errors; failed filter switches preserve displayed tab.
        let routeModel = ProjectMergeModel(path: "/missing", client: helper)
        await helper.setRequestsError(APIError.serverError(statusCode: 404, message: "No such folder"))
        await helper.setIssuesError(APIError.serverError(statusCode: 404, message: "No such folder"))
        await routeModel.load()
        XCTAssertTrue(routeModel.capabilities.requests)
        XCTAssertTrue(routeModel.capabilities.issues)
        XCTAssertEqual(routeModel.requestsProblem, "No such folder")
        XCTAssertEqual(routeModel.issuesProblem, "No such folder")

        let prOpen = PullRequestSummary(number: 214, title: "Rate limits", url: "https://github.com/sam/repo/pull/214", host: .github)
        await helper.setRequestsError(nil)
        await helper.setRequestsList(PullRequestListResponse(requests: [prOpen], page: 1, hasMore: false))
        await routeModel.loadRequests(view: .open, page: 1, append: false)
        XCTAssertEqual(routeModel.requestView, .open)
        XCTAssertEqual(routeModel.requests, [prOpen])

        await helper.setRequestsError(APIError.serverError(statusCode: 500, message: "Host error"))
        await routeModel.loadRequests(view: .mine, page: 1, append: false)
        XCTAssertEqual(routeModel.requestView, .open)
        XCTAssertEqual(routeModel.failedRequestView, .mine)
        XCTAssertEqual(routeModel.requests, [prOpen])
        XCTAssertEqual(routeModel.requestsProblem, "Host error")

        // Issue search failure keeps loadedIssueQuery separate from the failed query.
        await helper.setIssuesError(nil)
        await helper.setIssuesList(IssueListResponse(issues: [ProjectIssue(number: 88, title: "Dates")], page: 1, hasMore: false))
        await routeModel.loadIssues(query: "", page: 1, append: false)
        XCTAssertEqual(routeModel.loadedIssueQuery, "")
        await helper.setIssuesError(APIError.serverError(statusCode: 500, message: "Search failed"))
        await routeModel.loadIssues(query: "date", page: 1, append: false)
        XCTAssertEqual(routeModel.loadedIssueQuery, "")
        XCTAssertEqual(routeModel.failedIssueQuery, "date")
        XCTAssertEqual(routeModel.issuesProblem, "Search failed")

        // openRequestSession preserves full SessionSummary and records failedOpenRequest on error.
        let prSession = session("s-pr", title: "PR 214")
        await helper.setOpenRequestResponse(OpenRequestResponse(session: prSession, sessionID: prSession.id))
        let opened = await routeModel.openRequestSession(number: 214, ownCopy: true, request: prOpen)
        XCTAssertEqual(opened?.session, prSession)
        XCTAssertEqual(opened?.sessionID, "s-pr")
        XCTAssertNil(routeModel.failedOpenRequest)

        await helper.setOpenRequestError(APIError.serverError(statusCode: 403, message: "Forbidden"))
        let failedOpen = await routeModel.openRequestSession(number: 214, ownCopy: true, request: prOpen)
        XCTAssertNil(failedOpen)
        XCTAssertEqual(routeModel.failedOpenRequest, prOpen)
        XCTAssertEqual(routeModel.requestsProblem, "Forbidden")
        routeModel.dismissRequestsProblem()
        XCTAssertNil(routeModel.failedOpenRequest)
        XCTAssertNil(routeModel.failedRequestView)

        let badRule = await model.updateRules(ProjectMergeRulesChange(autoTrashHours: .hours(0)))
        XCTAssertFalse(badRule)
        XCTAssertNotNil(model.problem)
        let ruleCallsBefore = await helper.ruleCallCount
        XCTAssertEqual(ruleCallsBefore, 0)

        let batchCancelled = await model.cancelBatch()
        let itemCancelled = await model.cancelItem(sessionID: "s0")
        XCTAssertTrue(batchCancelled)
        XCTAssertTrue(itemCancelled)
        XCTAssertEqual(cancelledItems, ["s0"])

        model.syncLostLines(from: [ProjectPiece(id: "p1", title: "Lost", stage: .lost, lostLines: 3)])
        XCTAssertEqual(model.haltedLostLines, 3)
        model.syncLostLines(from: [ProjectPiece(id: "p1", title: "Clean", stage: .landed)])
        XCTAssertNil(model.haltedLostLines)

        // Lost pieces synced before load() reconcile automatically once the snapshot loads.
        let reopenModel = ProjectMergeModel(path: "/repo", client: helper)
        reopenModel.syncLostLines(from: [ProjectPiece(id: "p1", title: "Lost", stage: .lost, lostLines: 4)])
        XCTAssertNil(reopenModel.haltedLostLines)
        await reopenModel.load()
        XCTAssertEqual(reopenModel.haltedLostLines, 4)

        // startMergeAll reconciles haltedLostLines again after refreshing snapshot.
        await helper.setMergeAllError(nil)
        let started = await reopenModel.startMergeAll(target: "main", sessions: [s1], autoResolve: true)
        XCTAssertEqual(started, .started)
        XCTAssertEqual(reopenModel.haltedLostLines, 4)
    }

    func testQueuedEditSurvivesDeliveryWhileTypingOrSaving() {
        var box = "Next question"
        func recover(_ text: String) { box = QueueEdit.keeping(text, in: box) }
        let typing = QueueEdit("Original")
        typing.text = "Half written"
        typing.leave(recover: recover)
        typing.leave(recover: recover)
        XCTAssertEqual(box, "Next question\n\nHalf written")
        for saved in [true, false] {
            let edit = QueueEdit("Original")
            edit.text = "Updated"
            edit.saving = true
            edit.leave(recover: recover)
            XCTAssertFalse(box.contains("Updated"))
            edit.finish(saved: saved, submitted: edit.text, recover: recover)
        }
        let cancelled = QueueEdit("Original")
        cancelled.text = "Discard"
        cancelled.cancel()
        cancelled.leave(recover: recover)
        QueueEdit("Same").leave(recover: recover)
        XCTAssertEqual(box, "Next question\n\nHalf written\n\nUpdated")
    }

    func testPullRequestPanelPolicyAndFallbackMode() {
        let open = PullRequestDetail(
            request: PullRequestSummary(number: 214, title: "Rate limits", state: "open", failed: 1, waitsFor: "checks", unresolvedComments: 1, headSHA: "sha-1", host: .github),
            base: "hyg/parent",
            headSHA: "sha-1",
            autoMerge: false
        )
        XCTAssertFalse(open.recommendsMerge)
        var changed = PullRequestDetail(request: PullRequestSummary(number: 214, headSHA: "abc"))
        XCTAssertTrue(changed.recommendsMerge)
        changed.checks = [PullRequestCheck(name: "Tests", state: "running")]
        XCTAssertFalse(changed.recommendsMerge)
        XCTAssertEqual(changed.displayRequest?.statusSummary, Copy.Screen.labelChecksRunning)
        changed.checks[0].state = "failed"
        XCTAssertEqual(changed.displayRequest?.failed, 1)
        XCTAssertFalse(changed.recommendsMerge)
        changed.checks = []
        for reason in ["clash", "changes", "review", "checks"] {
            changed.request?.waitsFor = reason
            XCTAssertFalse(changed.recommendsMerge)
        }
        changed.request?.waitsFor = nil
        changed.request?.state = "unknown"
        XCTAssertTrue(PullRequestPanelPolicy.availableActions(for: changed).isEmpty)
        XCTAssertFalse(changed.recommendsMerge)
        XCTAssertEqual(PullRequestPanelPolicy.hostName(for: open), "GitHub")
        XCTAssertEqual(PullRequestPanelPolicy.stateSummary(for: open), "Open on GitHub, 1 check failed, 1 unresolved comment")
        XCTAssertEqual(PullRequestPanelPolicy.baseLine(for: open), "Into hyg/parent, auto-merge off")
        XCTAssertEqual(PullRequestPanelPolicy.availableActions(for: open), [.merge, .squash, .autoMerge, .close, .updateBase])
        XCTAssertEqual(PullRequestPanelPolicy.actionTitle(.autoMerge, autoMerge: true), "Disable auto-merge")
        XCTAssertEqual(PullRequestPanelPolicy.actionTitle(.updateBase, autoMerge: false), "Retarget to main")
        XCTAssertTrue(PullRequestPanelPolicy.hasValidHeadSHA(open))
        XCTAssertTrue(PullRequestPanelPolicy.isPrimaryAction(.merge))
        XCTAssertFalse(PullRequestPanelPolicy.isPrimaryAction(.squash))

        XCTAssertTrue(PullRequestPanelPolicy.requiresConfirmation(.merge))
        XCTAssertTrue(PullRequestPanelPolicy.requiresConfirmation(.squash))
        XCTAssertTrue(PullRequestPanelPolicy.requiresConfirmation(.close))
        XCTAssertFalse(PullRequestPanelPolicy.requiresConfirmation(.ready))
        XCTAssertFalse(PullRequestPanelPolicy.requiresConfirmation(.reopen))
        XCTAssertFalse(PullRequestPanelPolicy.requiresConfirmation(.autoMerge))
        XCTAssertFalse(PullRequestPanelPolicy.requiresConfirmation(.updateBase))

        let mergePrompt = PullRequestPanelPolicy.confirmPrompt(for: .merge, number: 214, headSHA: "abcdef123456")
        XCTAssertEqual(mergePrompt?.title, "Merge pull request 214 at abcdef1?")
        XCTAssertEqual(mergePrompt?.note, Copy.PullRequest.confirmNote)
        XCTAssertEqual(mergePrompt?.button, Copy.PullRequest.merge)
        let squashPrompt = PullRequestPanelPolicy.confirmPrompt(for: .squash, number: 214, headSHA: "  ")
        XCTAssertEqual(squashPrompt?.title, "Squash and merge pull request 214?")
        XCTAssertEqual(squashPrompt?.button, Copy.PullRequest.squash)
        let closePrompt = PullRequestPanelPolicy.confirmPrompt(for: .close, number: 214, headSHA: "abcdef1")
        XCTAssertEqual(closePrompt?.title, "Close pull request 214?")
        XCTAssertEqual(closePrompt?.button, Copy.PullRequest.close)
        XCTAssertNil(PullRequestPanelPolicy.confirmPrompt(for: .ready, number: 214, headSHA: "abcdef1"))

        let draft = PullRequestDetail(request: PullRequestSummary(number: 1, state: "open", isDraft: true), base: "main")
        XCTAssertEqual(PullRequestPanelPolicy.availableActions(for: draft), [.ready, .close])
        XCTAssertFalse(PullRequestPanelPolicy.hasValidHeadSHA(draft))

        let masterBase = PullRequestDetail(request: PullRequestSummary(number: 2, state: "open"), base: "master", headSHA: "sha-2")
        XCTAssertEqual(PullRequestPanelPolicy.availableActions(for: masterBase, targetBranch: "master"), [.merge, .squash, .autoMerge, .close])
        let stackedOnMaster = PullRequestDetail(request: PullRequestSummary(number: 3, state: "open"), base: "hyg/parent", headSHA: "sha-3")
        XCTAssertEqual(PullRequestPanelPolicy.availableActions(for: stackedOnMaster, targetBranch: "master"), [.merge, .squash, .autoMerge, .close, .updateBase])
        XCTAssertEqual(PullRequestPanelPolicy.actionTitle(.updateBase, autoMerge: false, targetBranch: "master"), "Retarget to master")

        let closed = PullRequestDetail(request: PullRequestSummary(number: 1, state: "closed"))
        XCTAssertEqual(PullRequestPanelPolicy.availableActions(for: closed), [.reopen])

        let merged = PullRequestDetail(request: PullRequestSummary(number: 1, state: "merged"))
        XCTAssertTrue(PullRequestPanelPolicy.availableActions(for: merged).isEmpty)

        XCTAssertTrue(PullRequestPanelPolicy.showsFallbackOnly(isUnsupported: true, fallbackURL: URL(string: "https://github.com/a/b/pull/1")))
        XCTAssertFalse(PullRequestPanelPolicy.showsFallbackOnly(isUnsupported: false, fallbackURL: URL(string: "https://github.com/a/b/pull/1")))
        XCTAssertTrue(PullRequestPanelPolicy.shouldOfferPushUpdate(detail: PullRequestDetail(watchStopped: true), hasUnpushed: false))
        XCTAssertEqual(
            PullRequestPanelPolicy.threadHeader(PullRequestThread(id: "t1", path: "router.ts", line: 42, author: "sam")),
            "sam: router.ts:42"
        )
        XCTAssertEqual(PullRequestPanelPolicy.checkMark(for: PullRequestCheck(name: "test", state: "failure")), .failed)
        XCTAssertEqual(PullRequestPanelPolicy.checkMark(for: PullRequestCheck(name: "lint", state: "success")), .arrived)
    }

    func testWhyLineHitTestDisplayAndModel() async {
        let diff = FileDiff("@@ -10,2 +10,2 @@\n-old_line\n+new_line\n@@ -20,1 +20,1 @@\n same\n")
        // Removed lines are skipped because Origins.why diffs against HEAD.
        XCTAssertNil(WhyLineHitTest.unifiedLine(y: 12, pitch: 20, topPadding: 8, places: diff.places))
        XCTAssertEqual(WhyLineHitTest.unifiedLine(y: 32, pitch: 20, topPadding: 8, places: diff.places), 10)
        XCTAssertNil(WhyLineHitTest.unifiedLine(y: 52, pitch: 20, topPadding: 8, places: diff.places))
        XCTAssertEqual(WhyLineHitTest.unifiedLine(y: 72, pitch: 20, topPadding: 8, places: diff.places), 20)
        // Interactive diffs separate hunks with a 1 pt Rule rather than a 20 pt gap row.
        XCTAssertNil(WhyLineHitTest.unifiedLine(y: 48.5, pitch: 20, topPadding: 8, places: diff.places, usesCompactGaps: false))
        XCTAssertEqual(WhyLineHitTest.unifiedLine(y: 52, pitch: 20, topPadding: 8, places: diff.places, usesCompactGaps: false), 20)
        XCTAssertNil(WhyLineHitTest.unifiedLine(y: 32, pitch: 20, topPadding: 8, places: diff.places, hasOverlays: true))
        XCTAssertNil(WhyLineHitTest.splitLine(y: 12, pitch: 20, topPadding: 8, places: diff.places, isLeftHalf: true))
        XCTAssertEqual(WhyLineHitTest.splitLine(y: 12, pitch: 20, topPadding: 8, places: diff.places, isLeftHalf: false), 10)
        XCTAssertEqual(WhyLineHitTest.splitLine(y: 32, pitch: 20, topPadding: 8, places: diff.places, isLeftHalf: true, usesCompactGaps: false), 20)
        XCTAssertNil(WhyLineHitTest.splitLine(y: 12, pitch: 20, topPadding: 8, places: diff.places, isLeftHalf: false, hasOverlays: true))

        let removedOnly = FileDiff("@@ -5,1 +5,0 @@\n-gone\n")
        XCTAssertNil(WhyLineHitTest.firstCurrentLine(in: removedOnly))
        XCTAssertEqual(WhyLineHitTest.firstCurrentLine(in: diff), 10)

        let held = WhyLine(
            file: "auth.ts",
            line: 7,
            kind: "step",
            isHeldBack: true,
            commit: "1234567890",
            session: "s1",
            step: "tc-1",
            messageID: "m-1",
            message: "SECRET",
            note: "Written in a session"
        )
        let heldDisplay = WhyLineDisplay(held)
        XCTAssertNil(heldDisplay.messageExcerpt)
        XCTAssertFalse(heldDisplay.canOpenMessage)
        XCTAssertNil(heldDisplay.messageID)
        XCTAssertEqual(heldDisplay.shortCommit, "1234567")

        let outside = WhyLine(file: "app.ts", line: 3, kind: "git", author: "Sam", date: "2026-12-03T12:00:00Z")
        let outsideDisplay = WhyLineDisplay(outside)
        XCTAssertTrue(outsideDisplay.note.hasPrefix("Committed by Sam"))
        XCTAssertFalse(outsideDisplay.canOpenMessage)

        let missingDisplay = WhyLineDisplay(WhyLine(file: "app.ts", line: 3))
        XCTAssertEqual(missingDisplay.note, Copy.WhyLine.missing)
        XCTAssertFalse(missingDisplay.canOpenMessage)

        let helper = FakeWhyLineHelper()
        await helper.setError(APIError.serverError(statusCode: 404, message: "No such line"))
        let model = WhyLineModel(client: helper)
        let target = WhyLineTarget(path: "/repo", file: "router.ts", line: 42, sessionID: "s1")
        model.load(target)
        for _ in 0..<20 where model.phase == .loading {
            try? await Task.sleep(for: .milliseconds(5))
        }
        XCTAssertEqual(model.phase, .failed("No such line"))

        await helper.setError(APIError.serverError(statusCode: 404, message: "Not Found"))
        model.load(target)
        for _ in 0..<20 where model.phase == .loading {
            try? await Task.sleep(for: .milliseconds(5))
        }
        XCTAssertEqual(model.phase, .unsupported)

        await helper.setError(nil)
        await helper.setResult(WhyLine(file: "router.ts", line: 42, kind: "step", session: "s1", messageID: "m-14", note: "Asked Dec 3"))
        model.load(target)
        for _ in 0..<20 where model.phase == .loading {
            try? await Task.sleep(for: .milliseconds(5))
        }
        if case let .loaded(why) = model.phase {
            XCTAssertEqual(why.messageID, "m-14")
        } else {
            XCTFail("Expected loaded why-line response")
        }
        model.cancel()
        XCTAssertEqual(model.phase, .idle)
    }

    func testBackReturnsToTheLibraryOrSearchWhereTheModelWasOpened() {
        let window = WindowModel()
        window.showMac()
        window.openModelPage(.downloadedModels)
        window.openModelPage(.getModel)
        window.openModelPage(.model("test"))
        for parent in [WindowModel.MacPage.getModel, .downloadedModels, .overview] {
            window.backFromModelPage()
            XCTAssertEqual(window.macPage, parent)
        }
        window.openModelPage(.downloadedModels)
        window.openModelPage(.getModel)
        window.showMac(.getModel)
        window.backFromModelPage()
        XCTAssertEqual(window.macPage, .overview)
    }

    // MARK: - Tools and taint banner

    func testWindowModelMacPageSupportsToolsPages() {
        let window = WindowModel()
        window.isSearching = true
        window.projectSide = .piece("p1")

        window.showMac(.tools)
        XCTAssertEqual(window.place, .mac)
        XCTAssertEqual(window.macPage, .tools)
        XCTAssertFalse(window.isSearching)
        XCTAssertNil(window.projectSide)

        window.showMac(.toolServer("srv_linear"))
        XCTAssertEqual(window.macPage, .toolServer("srv_linear"))

        window.showMac(.skill("sk_swift"))
        XCTAssertEqual(window.macPage, .skill("sk_swift"))
    }

    func testMacToolsStoreGuardsMissingRoutesAndRecoversOnReconnect() async {
        let helper = FakeToolsHelper()
        await helper.setFetchError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let store = MacToolsStore(helper: helper, isReachable: true)

        await store.loadSnapshot()
        XCTAssertFalse(store.isSupported)
        XCTAssertFalse(store.showsOverviewRow)
        XCTAssertTrue(store.hasLoaded)
        XCTAssertNil(store.snapshot)
        XCTAssertNil(store.problem)

        await helper.setResetCareError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let resetMissing = await ResetCareRunner.run(sessionID: "s1", helper: helper)
        XCTAssertEqual(resetMissing, .unsupported(Copy.Tools.updateMac))

        let resetWork = Work(state: .ready, why: "checked", line: "All good")
        await helper.setResetCareError(nil)
        await helper.setResetCareWork(resetWork)
        let resetOK = await ResetCareRunner.run(sessionID: "s1", helper: helper)
        XCTAssertEqual(resetOK, .cleared(resetWork))

        await helper.setResetCareError(APIError.serverError(statusCode: 500, message: "Helper busy"))
        let resetFailed = await ResetCareRunner.run(sessionID: "s1", helper: helper)
        XCTAssertEqual(resetFailed, .failed("Helper busy"))

        // Reconnect clears the unsupported flag so an upgraded helper loads normally.
        let snapshot = ToolsSnapshot(
            web: ToolsWeb(enabled: false, provider: .duckDuckGo),
            servers: [ToolServer(id: "srv_1", name: "Linear", state: .ready, toolCount: 2)],
            skills: [ToolSkill(id: "sk_1", name: "swift-checks", source: .project)]
        )
        await helper.setFetchError(nil)
        await helper.setSnapshot(snapshot)
        store.attach(helper: helper, isConnected: true, connectionGeneration: 2)
        await store.loadSnapshot()
        XCTAssertTrue(store.isSupported)
        XCTAssertTrue(store.showsOverviewRow)
        XCTAssertEqual(store.snapshot?.summaryLine, "Web access off, 1 server, 1 skill")
    }

    func testMacToolsStoreMutationsRollbackAndRedactSecrets() async {
        let helper = FakeToolsHelper()
        let tool = ToolServer.Tool(name: "list_issues", description: "Lists issues", mode: .ask)
        let server = ToolServer(
            id: "srv_lin",
            name: "Linear",
            transport: .http,
            enabled: true,
            state: .failed,
            lastError: "Start failed",
            url: "https://mcp.linear.app/mcp",
            headerName: "Authorization",
            authKind: .header,
            hasSecret: false,
            tools: [tool]
        )
        let skill = ToolSkill(id: "sk_1", name: "swift-checks", source: .project, enabled: true, isHidden: false)
        await helper.setSnapshot(ToolsSnapshot(
            web: ToolsWeb(enabled: false, provider: .duckDuckGo),
            servers: [server],
            skills: [skill]
        ))
        let store = MacToolsStore(helper: helper, isReachable: true)
        await store.loadSnapshot()

        // Web toggle failure reverts optimistic value.
        await helper.setWebError(APIError.serverError(statusCode: 500, message: "Save failed"))
        await store.toggleWeb(true)
        XCTAssertEqual(store.snapshot?.web.enabled, false)
        XCTAssertEqual(store.problem, "Save failed")

        // Web toggle timeout reverts cleanly within the timeout budget.
        await helper.setWebError(nil)
        await helper.setWebDelay(.milliseconds(200))
        await store.toggleWeb(true, timeout: .milliseconds(30))
        XCTAssertEqual(store.snapshot?.web.enabled, false)
        XCTAssertEqual(store.problem, Copy.Tools.requestTimedOut)
        await helper.setWebDelay(.zero)

        // Secret errors redact echoed values.
        await helper.setSecretError(APIError.serverError(statusCode: 400, message: "Bad value sk-secret-123"))
        let secretProblem = await store.saveServerHeaderSecret(id: "srv_lin", header: "Authorization", value: "sk-secret-123")
        XCTAssertEqual(secretProblem, "Bad value [redacted]")
        XCTAssertFalse(store.serverProblems["srv_lin"]?.contains("sk-secret-123") ?? false)

        await helper.setSecretError(nil)
        let savedProblem = await store.saveServerHeaderSecret(id: "srv_lin", header: "Authorization", value: "sk-secret-456")
        XCTAssertNil(savedProblem)
        XCTAssertEqual(store.server(id: "srv_lin")?.hasSecret, true)

        await helper.setSecretError(APIError.serverError(statusCode: 400, message: "Bad web key web-secret-999"))
        let webSecretProblem = await store.saveWebSecret("web-secret-999")
        XCTAssertEqual(webSecretProblem, "Bad web key [redacted]")
        await helper.setSecretError(nil)
        let webSaved = await store.saveWebSecret("web-secret-111")
        XCTAssertNil(webSaved)
        XCTAssertEqual(store.snapshot?.web.hasSecret, true)
        let webCleared = await store.clearWebSecret()
        XCTAssertNil(webCleared)
        XCTAssertEqual(store.snapshot?.web.hasSecret, false)

        // Stop, retry, and skill folder actions update snapshot state.
        await store.stopServer(id: "srv_lin")
        XCTAssertEqual(store.server(id: "srv_lin")?.state, .stopped)
        XCTAssertEqual(store.server(id: "srv_lin")?.enabled, false)
        await store.retryServer(id: "srv_lin")
        XCTAssertEqual(store.server(id: "srv_lin")?.state, .ready)
        await store.addSkillFolder(path: "/Users/me/custom-skills")
        XCTAssertEqual(store.snapshot?.skillFolders.map(\.path), ["/Users/me/custom-skills"])
        let removedFolder = await store.removeSkillFolder(path: "/Users/me/custom-skills")
        XCTAssertTrue(removedFolder)
        XCTAssertEqual(store.snapshot?.skillFolders.isEmpty, true)

        // Tool trust update reverts when helper rejects it.
        await store.loadServerDetail(id: "srv_lin")
        await helper.setUpdateServerError(APIError.serverError(statusCode: 409, message: "Schema changed"))
        await store.setToolTrust(serverID: "srv_lin", toolName: "list_issues", mode: .allow)
        XCTAssertEqual(store.server(id: "srv_lin")?.tools.first?.mode, .ask)
        XCTAssertEqual(store.serverProblems["srv_lin"], "Schema changed")

        // Failed removal leaves the server row intact.
        await helper.setDeleteError(APIError.serverError(statusCode: 500, message: "Still running"))
        let removed = await store.removeServer(id: "srv_lin")
        XCTAssertFalse(removed)
        XCTAssertNotNil(store.server(id: "srv_lin"))

        // Skill toggle failure reverts cleanly.
        await helper.setUpdateSkillError(APIError.serverError(statusCode: 500, message: "Disk busy"))
        await store.updateSkill(id: "sk_1", ToolSkillUpdate(enabled: false))
        XCTAssertEqual(store.skill(id: "sk_1")?.enabled, true)
        XCTAssertEqual(store.skillProblems["sk_1"], "Disk busy")

        // Network failure after load keeps cached rows dimmed and read-only.
        await helper.setFetchError(APIError.networkError("Offline"))
        await store.loadSnapshot()
        let overview = store.overview()
        XCTAssertTrue(overview.cachedRowsDimmed)
        XCTAssertTrue(overview.isReadOnly)
        XCTAssertEqual(overview.primaryAction, .tryAgain)

        // Specific server 404 marks only that server missing, not the whole Tools feature.
        await helper.setFetchError(nil)
        store.attach(helper: helper, isConnected: true, connectionGeneration: 2)
        await store.loadSnapshot()
        await helper.setServerDetailError(APIError.serverError(statusCode: 404, message: "Unknown server"))
        await store.loadServerDetail(id: "srv_gone")
        XCTAssertTrue(store.isSupported)
        XCTAssertTrue(store.serverMissing.contains("srv_gone"))
    }

    func testToolsFormsSignInURLAndSelectionHelpers() {
        var httpForm = ToolServerFormState()
        httpForm.name = "Docs"
        httpForm.transport = .http
        httpForm.url = "http://example.com/mcp"
        XCTAssertEqual(httpForm.validate(), Copy.Tools.invalidURL)

        httpForm.url = "http://127.0.0.1:8080/mcp"
        XCTAssertNil(httpForm.validate())
        XCTAssertEqual(httpForm.makeCreate()?.transport, .http)

        var stdioForm = ToolServerFormState()
        stdioForm.name = "Postgres"
        stdioForm.transport = .stdio
        stdioForm.command = "npx"
        stdioForm.argsText = #"-y "@org/pg mcp" 'read only'"#
        stdioForm.envKeysText = "PGHOST, PGUSER\nPGHOST"
        stdioForm.scope = .project
        stdioForm.projectPath = ""
        XCTAssertEqual(stdioForm.validate(), Copy.Tools.projectRequired)
        stdioForm.projectPath = "/work/harbor"
        let created = stdioForm.makeCreate()
        XCTAssertEqual(created?.args, ["-y", "@org/pg mcp", "read only"])
        XCTAssertEqual(created?.envKeys, ["PGHOST", "PGUSER"])

        let initialWeb = ToolsWeb(
            enabled: true,
            provider: .custom,
            customURL: "https://search.example.com/v1",
            hasSecret: true,
            allowedDomains: ["docs.rs"]
        )
        var webForm = ToolsWebFormState(initialWeb)
        XCTAssertFalse(webForm.showsOriginChangeWarning)
        webForm.customURL = "https://other.example.com/v1"
        XCTAssertTrue(webForm.showsOriginChangeWarning)
        webForm.provider = .duckDuckGo
        XCTAssertTrue(webForm.showsOriginChangeWarning)
        XCTAssertTrue(webForm.makeUpdate().clearCustomURL)

        XCTAssertNotNil(MacToolsStore.allowedSignInURL("https://auth.linear.app/authorize"))
        XCTAssertNotNil(MacToolsStore.allowedSignInURL("http://127.0.0.1:5123/callback"))
        XCTAssertNil(MacToolsStore.allowedSignInURL("http://example.com/login"))
        XCTAssertNil(MacToolsStore.allowedSignInURL("file:///etc/passwd"))

        let overview = ToolsOverview.make(
            snapshot: ToolsSnapshot(
                servers: [ToolServer(id: "s1", name: "Alpha")],
                skills: [ToolSkill(id: "k1", name: "beta")]
            ),
            device: .mac
        )
        let items = ToolsListSelection.items(in: overview)
        XCTAssertEqual(ToolsListSelection.move(nil, delta: 1, in: items), .server("s1"))
        XCTAssertEqual(ToolsListSelection.move(.server("s1"), delta: 1, in: items), .skill("k1"))
        XCTAssertEqual(ToolsListSelection.move(.skill("k1"), delta: -1, in: items), .server("s1"))
    }

    func testToolServerFormRoundTripsArgsDiffOnlyAndPreservesExtraProjects() {
        let complexArgs = ["-y", "@org/pg mcp", "read only", "", "a\"b", "c\\d", "e'f", "line1\nline2"]
        let stdio = ToolServer(
            id: "srv_pg",
            name: "Postgres",
            transport: .stdio,
            command: "npx",
            args: complexArgs,
            envKeys: ["PGHOST"],
            authKind: .env,
            scope: .project,
            projects: ["/work/a", "/work/b"],
            timeoutSeconds: 30
        )
        var stdioForm = ToolServerFormState(server: stdio)
        XCTAssertEqual(ToolServerFormState.tokenizeArgs(stdioForm.argsText), complexArgs)
        XCTAssertNil(stdioForm.makeUpdate(against: stdio))

        stdioForm.timeoutText = "60"
        let timeoutOnly = stdioForm.makeUpdate(against: stdio)
        XCTAssertEqual(timeoutOnly?.timeoutSeconds, 60)
        XCTAssertNil(timeoutOnly?.name)
        XCTAssertNil(timeoutOnly?.command)
        XCTAssertNil(timeoutOnly?.args)
        XCTAssertNil(timeoutOnly?.envKeys)
        XCTAssertNil(timeoutOnly?.authKind)
        XCTAssertNil(timeoutOnly?.scope)
        XCTAssertNil(timeoutOnly?.projects)

        stdioForm.projectPath = "/work/c"
        XCTAssertEqual(stdioForm.makeUpdate(against: stdio)?.projects, ["/work/c", "/work/b"])

        let http = ToolServer(
            id: "srv_lin",
            name: "Linear",
            transport: .http,
            url: "https://mcp.linear.app/mcp",
            headerName: "X-API-Key",
            authKind: .header,
            scope: .project,
            projects: ["/work/a", "/work/b"],
            timeoutSeconds: 30
        )
        var httpForm = ToolServerFormState(server: http)
        httpForm.timeoutText = "45"
        let httpUpdate = httpForm.makeUpdate(against: http)
        XCTAssertEqual(httpUpdate?.timeoutSeconds, 45)
        XCTAssertNil(httpUpdate?.url)
        XCTAssertNil(httpUpdate?.headerName)
        XCTAssertEqual(httpUpdate?.clearHeaderName, false)
        XCTAssertNil(httpUpdate?.authKind)
        XCTAssertNil(httpUpdate?.projects)

        let skill = ToolSkill(id: "sk_1", name: "checks", scope: .project, projects: ["/work/a", "/work/b"])
        var skillDraft = SkillScopeDraft(skill: skill)
        XCTAssertNil(skillDraft.makeUpdate(against: skill))
        skillDraft.projectPath = "/work/c"
        XCTAssertEqual(skillDraft.makeUpdate(against: skill)?.projects, ["/work/c", "/work/b"])
    }

    func testMacToolsStoreSummaryMergePreservesDetailFields() async {
        let helper = FakeToolsHelper()
        let fullServer = ToolServer(
            id: "srv_pg",
            name: "Postgres",
            transport: .stdio,
            state: .ready,
            line: "Ready, 1 tool",
            command: "npx",
            args: ["-y", "pg-mcp"],
            envKeys: ["PGHOST"],
            headerName: "X-API-Key",
            authKind: .env,
            tools: [ToolServer.Tool(name: "query", mode: .allow)]
        )
        let summaryServer = ToolServer(
            id: "srv_pg",
            name: "Postgres",
            transport: .stdio,
            state: .connecting,
            line: "Connecting",
            command: "npx",
            authKind: .env,
            toolCount: 1
        )
        let fullSkill = ToolSkill(
            id: "sk_1",
            name: "swift-checks",
            source: .project,
            allowedTools: ["read_file"],
            scripts: ["run.sh"],
            body: "# Checks",
            fileCount: 3,
            sizeBytes: 1024
        )
        let summarySkill = ToolSkill(id: "sk_1", name: "swift-checks", source: .project)

        await helper.setSnapshot(ToolsSnapshot(servers: [summaryServer], skills: [summarySkill]))
        await helper.setServerDetail(fullServer)
        await helper.setSkillDetail(fullSkill)
        let store = MacToolsStore(helper: helper, isReachable: true)
        await store.loadSnapshot()
        await store.loadServerDetail(id: "srv_pg")
        await store.loadSkillDetail(id: "sk_1")

        let baseline = ToolServerFormState(server: store.server(id: "srv_pg")!)
        await store.loadSnapshot()

        let mergedServer = store.server(id: "srv_pg")!
        XCTAssertEqual(mergedServer.state, .connecting)
        XCTAssertEqual(mergedServer.args, ["-y", "pg-mcp"])
        XCTAssertEqual(mergedServer.envKeys, ["PGHOST"])
        XCTAssertEqual(mergedServer.headerName, "X-API-Key")
        XCTAssertEqual(mergedServer.tools.map(\.name), ["query"])
        XCTAssertEqual(ToolServerFormState(server: mergedServer), baseline)

        let mergedSkill = store.skill(id: "sk_1")!
        XCTAssertEqual(mergedSkill.body, "# Checks")
        XCTAssertEqual(mergedSkill.scripts, ["run.sh"])
        XCTAssertEqual(mergedSkill.allowedTools, ["read_file"])
        XCTAssertEqual(mergedSkill.fileCount, 3)
        XCTAssertEqual(mergedSkill.sizeBytes, 1024)
    }

    func testMacToolsStorePollsMultipleTicksAndUsesWatcherCount() async throws {
        let helper = FakeToolsHelper()
        await helper.setSnapshot(ToolsSnapshot(servers: [ToolServer(id: "srv_1", name: "Linear", state: .connecting)]))
        let store = MacToolsStore(helper: helper, isReachable: true, pollInterval: .milliseconds(15))
        await store.loadSnapshot()

        // Overlapping transition: incoming view starts watching before outgoing stops.
        store.startWatching()
        store.startWatching()
        store.stopWatching()

        for _ in 0..<40 {
            if await helper.fetchCalls >= 4 { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        let ticksWhileConnecting = await helper.fetchCalls
        XCTAssertGreaterThanOrEqual(ticksWhileConnecting, 4)

        await helper.setSnapshot(ToolsSnapshot(servers: [ToolServer(id: "srv_1", name: "Linear", state: .ready)]))
        for _ in 0..<20 {
            if store.server(id: "srv_1")?.state == .ready { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        try await Task.sleep(for: .milliseconds(40))
        let settled = await helper.fetchCalls
        try await Task.sleep(for: .milliseconds(60))
        let afterReady = await helper.fetchCalls
        XCTAssertEqual(afterReady, settled)
        store.stopWatching()
    }

    func testMacToolsStoreReconnectDiscardsStaleDetailAndMutation() async {
        let helperA = FakeToolsHelper()
        let helperB = FakeToolsHelper()
        let serverA = ToolServer(id: "srv_1", name: "Old Server", state: .ready, args: ["old"])
        let serverB = ToolServer(id: "srv_1", name: "New Server", state: .ready, args: ["new"])
        await helperA.setSnapshot(ToolsSnapshot(servers: [serverA]))
        await helperA.setServerDetail(serverA)
        await helperA.setDetailDelay(.milliseconds(120))
        await helperA.setUpdateDelay(.milliseconds(120))
        await helperA.setUpdateServerError(APIError.serverError(statusCode: 500, message: "Old error"))
        await helperB.setSnapshot(ToolsSnapshot(servers: [serverB]))
        await helperB.setServerDetail(serverB)

        let store = MacToolsStore(helper: helperA, isReachable: true)
        await store.loadSnapshot()

        let staleDetailTask = Task { await store.loadServerDetail(id: "srv_1") }
        let staleUpdateTask = Task { await store.updateServer(id: "srv_1", ToolServerUpdate(enabled: false)) }
        try? await Task.sleep(for: .milliseconds(20))

        store.attach(helper: helperB, isConnected: true, connectionGeneration: 2)
        XCTAssertTrue(store.isSavingServer.isEmpty)
        await store.loadSnapshot()
        await store.loadServerDetail(id: "srv_1")

        _ = await staleDetailTask.value
        _ = await staleUpdateTask.value

        XCTAssertEqual(store.server(id: "srv_1")?.name, "New Server")
        XCTAssertEqual(store.server(id: "srv_1")?.args, ["new"])
        XCTAssertNil(store.serverProblems["srv_1"])
        XCTAssertTrue(store.serverMissing.isEmpty)
        XCTAssertTrue(store.isSavingServer.isEmpty)
    }

    func testApprovalTaintTextBalancesTruncatedBackticks() {
        let short = ApprovalTaintText.line(source: "https://docs.rs/tokio", action: "Waiting to run `npm test`")
        XCTAssertEqual(short, "After reading docs.rs: waiting to run `npm test`")

        let long = ApprovalTaintText.line(
            source: "https://very-long-subdomain.example-company-domain.co.uk/docs/api",
            action: "Waiting to run `npm test --workspace=core --coverage`"
        )
        XCTAssertLessThanOrEqual(long.count, 60)
        XCTAssertEqual(long.filter { $0 == "`" }.count % 2, 0)
    }

    func testUpdateWebConfigReportsBusyInsteadOfSilentlyDropping() async {
        let helper = FakeToolsHelper()
        await helper.setSnapshot(ToolsSnapshot(web: ToolsWeb(enabled: false, provider: .duckDuckGo)))
        await helper.setWebDelay(.milliseconds(120))
        let store = MacToolsStore(helper: helper, isReachable: true)
        await store.loadSnapshot()

        let toggleTask = Task { await store.toggleWeb(true) }
        try? await Task.sleep(for: .milliseconds(20))

        let busyError = await store.updateWebConfig(ToolsWebUpdate(provider: .custom, customURL: "https://search.example.com"))
        XCTAssertEqual(busyError, Copy.Tools.webSaving)
        await toggleTask.value
        XCTAssertEqual(store.snapshot?.web.enabled, true)
        XCTAssertEqual(store.snapshot?.web.provider, .duckDuckGo)
    }

    func testServerSecretReloadsStateKeepsHeaderNameAndMergesNewEnvKeys() async {
        let helper = FakeToolsHelper()
        let http = ToolServer(
            id: "srv_http",
            name: "Linear",
            transport: .http,
            enabled: true,
            state: .ready,
            url: "https://mcp.linear.app/mcp",
            headerName: "Authorization",
            authKind: .header,
            hasSecret: false
        )
        let stdio = ToolServer(
            id: "srv_pg",
            name: "Postgres",
            transport: .stdio,
            enabled: true,
            state: .ready,
            command: "npx",
            envKeys: ["PGHOST"],
            authKind: .env,
            timeoutSeconds: 30
        )
        await helper.setSnapshot(ToolsSnapshot(servers: [http, stdio]))
        let store = MacToolsStore(helper: helper, isReachable: true)
        await store.loadSnapshot()
        await store.loadServerDetail(id: "srv_http")
        await store.loadServerDetail(id: "srv_pg")

        // Saving a header secret stops the server and preserves the helper's existing header_name.
        let headerError = await store.saveServerHeaderSecret(id: "srv_http", header: "X-API-Key", value: "sk-123")
        XCTAssertNil(headerError)
        XCTAssertEqual(store.server(id: "srv_http")?.state, .stopped)
        XCTAssertEqual(store.server(id: "srv_http")?.headerName, "Authorization")
        XCTAssertEqual(store.server(id: "srv_http")?.hasSecret, true)

        // If the follow-up detail fetch fails, save still succeeds without overwriting headerName locally.
        await helper.setServerDetailError(APIError.serverError(statusCode: 500, message: "Refresh failed"))
        let retryHeaderError = await store.saveServerHeaderSecret(id: "srv_http", header: "X-Other", value: "sk-456")
        XCTAssertNil(retryHeaderError)
        XCTAssertEqual(store.server(id: "srv_http")?.headerName, "Authorization")
        await helper.setServerDetailError(nil)

        // Saving an env secret while timeout has pending edits merges the new key so Save keeps it.
        var synced = ToolServerFormState(server: store.server(id: "srv_pg")!)
        var form = synced
        form.timeoutText = "60"
        let envError = await store.saveServerEnvSecret(id: "srv_pg", key: "PGPASSWORD", value: "pw-789")
        XCTAssertNil(envError)
        let refreshedPG = store.server(id: "srv_pg")!
        XCTAssertEqual(refreshedPG.state, .stopped)
        XCTAssertEqual(refreshedPG.envKeys, ["PGHOST", "PGPASSWORD"])

        ToolServerFormState.mergingNewEnvKeys(into: &form, synced: &synced, serverKeys: refreshedPG.envKeys)
        let update = form.makeUpdate(against: refreshedPG)
        XCTAssertEqual(update?.timeoutSeconds, 60)
        XCTAssertNil(update?.envKeys)

        // Keys explicitly removed by the user from form are not restored when a new secret is added.
        form.envKeysText = ""
        ToolServerFormState.mergingNewEnvKeys(into: &form, synced: &synced, serverKeys: ["PGHOST", "PGPASSWORD", "PGUSER"])
        XCTAssertEqual(ToolServerFormState.parseEnvKeys(form.envKeysText), ["PGUSER"])
        XCTAssertEqual(ToolServerFormState.parseEnvKeys(synced.envKeysText), ["PGHOST", "PGPASSWORD", "PGUSER"])

        // Secret name validation runs before clearing the pasted value.
        XCTAssertEqual(
            ToolServerSecretValidation.validate(transport: .stdio, name: "  ", value: "pw"),
            Copy.Tools.envKeyRequired
        )
        XCTAssertEqual(
            ToolServerSecretValidation.validate(transport: .http, name: "", value: "tok"),
            Copy.Tools.headerNameRequired
        )
        XCTAssertNil(ToolServerSecretValidation.validate(transport: .http, name: "Authorization", value: "tok"))
        XCTAssertNil(ToolServerSecretValidation.validate(transport: .stdio, name: "", value: ""))
    }

    func testSignInServerDoesNotDoubleOpenBrowserOnMac() async {
        let helper = FakeToolsHelper()
        let server = ToolServer(
            id: "srv_oauth",
            name: "Linear",
            transport: .http,
            state: .signInNeeded,
            url: "https://mcp.linear.app/mcp",
            authKind: .oauth,
            signInOn: ["mac"]
        )
        await helper.setSnapshot(ToolsSnapshot(servers: [server]))
        await helper.setSignInResponse(ToolServerSignInResponse(
            server: nil,
            signIn: AgentInfo.SignIn(
                state: "waiting",
                on: "mac",
                link: "https://auth.linear.app/authorize",
                code: nil,
                line: "Finish sign-in in your browser."
            )
        ))
        let store = MacToolsStore(helper: helper, isReachable: true)
        var opened: [URL] = []
        store.openSignInURL = { opened.append($0) }
        await store.loadSnapshot()

        await store.signInServer(id: "srv_oauth")
        XCTAssertTrue(opened.isEmpty)
        XCTAssertEqual(store.server(id: "srv_oauth")?.state, .signingIn)
        XCTAssertEqual(store.server(id: "srv_oauth")?.signIn?.link, "https://auth.linear.app/authorize")

        let phoneSignIn = AgentInfo.SignIn(state: "waiting", on: "phone", link: "https://auth.linear.app/authorize", code: nil, line: "Open page")
        XCTAssertEqual(MacToolsStore.shouldAutoOpenSignIn(phoneSignIn)?.absoluteString, "https://auth.linear.app/authorize")
        let unsafePhoneSignIn = AgentInfo.SignIn(state: "waiting", on: "phone", link: "http://example.com/login", code: nil, line: "Open page")
        XCTAssertNil(MacToolsStore.shouldAutoOpenSignIn(unsafePhoneSignIn))
    }

    func testMacToolsStoreReloadsServerDetailAfterConnectAndToolChanges() async {
        let helper = FakeToolsHelper()
        let connecting = ToolServer(id: "srv_1", name: "Linear", state: .connecting, toolCount: 0, tools: [])
        let readySummary = ToolServer(id: "srv_1", name: "Linear", state: .ready, toolCount: 1, tools: [])
        let readyDetail = ToolServer(
            id: "srv_1",
            name: "Linear",
            state: .ready,
            toolCount: 1,
            tools: [ToolServer.Tool(name: "list_issues", mode: .ask)]
        )
        await helper.setSnapshot(ToolsSnapshot(servers: [connecting]))
        let store = MacToolsStore(helper: helper, isReachable: true)
        await store.loadSnapshot()
        await store.loadServerDetail(id: "srv_1")
        XCTAssertTrue(store.server(id: "srv_1")?.tools.isEmpty == true)

        await helper.setSnapshot(ToolsSnapshot(servers: [readySummary]))
        await helper.setServerDetail(readyDetail)
        await store.loadSnapshot()
        XCTAssertEqual(store.server(id: "srv_1")?.state, .ready)
        XCTAssertEqual(store.server(id: "srv_1")?.tools.map(\.name), ["list_issues"])

        let callsAfterConnect = await helper.detailCalls
        await store.loadSnapshot()
        let callsAfterSteadyPoll = await helper.detailCalls
        XCTAssertEqual(callsAfterSteadyPoll, callsAfterConnect)

        // Schema change count bump triggers a detail reload too.
        let changedSummary = ToolServer(id: "srv_1", name: "Linear", state: .ready, toolCount: 1, schemaChangedCount: 1, tools: [])
        XCTAssertTrue(MacToolsStore.needsDetailRefresh(previous: readyDetail, summary: changedSummary))
        await helper.setSnapshot(ToolsSnapshot(servers: [changedSummary]))
        await store.loadSnapshot()
        let callsAfterSchemaChange = await helper.detailCalls
        XCTAssertEqual(callsAfterSchemaChange, callsAfterConnect + 1)
    }

    func testStaleDetailLoadsDoNotOverwriteNewerMutations() async {
        let helper = FakeToolsHelper()
        let initialServer = ToolServer(
            id: "srv_1",
            name: "Linear",
            enabled: true,
            state: .ready,
            tools: [ToolServer.Tool(name: "list_issues", mode: .ask)]
        )
        let initialSkill = ToolSkill(id: "sk_1", name: "swift-checks", enabled: true)
        await helper.setSnapshot(ToolsSnapshot(servers: [initialServer], skills: [initialSkill]))
        await helper.setServerDetail(initialServer)
        await helper.setSkillDetail(initialSkill)
        await helper.setDetailDelay(.milliseconds(120))
        await helper.setSkillDetailDelay(.milliseconds(120))

        let store = MacToolsStore(helper: helper, isReachable: true)
        await store.loadSnapshot()

        let slowServerLoad = Task { await store.loadServerDetail(id: "srv_1") }
        let slowSkillLoad = Task { await store.loadSkillDetail(id: "sk_1") }
        try? await Task.sleep(for: .milliseconds(20))

        await store.updateServer(id: "srv_1", ToolServerUpdate(enabled: false))
        await store.updateSkill(id: "sk_1", ToolSkillUpdate(enabled: false))

        _ = await slowServerLoad.value
        _ = await slowSkillLoad.value

        XCTAssertEqual(store.server(id: "srv_1")?.enabled, false)
        XCTAssertEqual(store.skill(id: "sk_1")?.enabled, false)
    }

    // MARK: - Multi-repository views

    private func changedFile(_ path: String, status: String = "M", diff: String = "@@ -1 +1 @@\n-old\n+new\n") -> ChangedFileItem {
        let json: [String: Any] = ["path": path, "status": status, "diff": diff]
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(ChangedFileItem.self, from: data)
    }

    private func checkItem(_ id: String, name: String, state: String? = nil) -> Check {
        var json: [String: Any] = ["id": id, "name": name, "command": "run \(id)", "is_chosen": true]
        if let state {
            json["result"] = ["state": state, "passed": state == "passed" ? 2 : 0, "failed": state == "failed" ? 1 : 0]
        }
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(Check.self, from: data)
    }

    private func pullRequest(number: Int, url: String, title: String = "PR") -> GitState.PullRequest {
        let json: [String: Any] = ["number": number, "url": url, "state": "open", "title": title]
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(GitState.PullRequest.self, from: data)
    }

    func testMultiRepoHeaderTextOnlyAppliesToTwoOrMoreRepos() {
        XCTAssertNil(MultiRepoHeaderText.multiRepoCount(in: nil))
        XCTAssertNil(MultiRepoHeaderText.multiRepoCount(in: Work(state: .ready, why: "changed", line: "Ok")))
        let single = Work(state: .ready, why: "changed", line: "Ok", repos: [WorkRepo(id: "only")])
        XCTAssertNil(MultiRepoHeaderText.multiRepoCount(in: single))
        XCTAssertNil(MultiRepoHeaderText.subtitle(place: "harbor, Codex", isInCopy: true, repoCount: 1))

        let multi = Work(state: .ready, why: "changed", line: "Ok", repos: [WorkRepo(id: "api"), WorkRepo(id: "app"), WorkRepo(id: "web")])
        XCTAssertEqual(MultiRepoHeaderText.multiRepoCount(in: multi), 3)
        XCTAssertEqual(MultiRepoHeaderText.subtitle(place: "harbor, Codex", isInCopy: true, repoCount: 3), "harbor, Codex, 3 repositories in a copy")
        XCTAssertEqual(MultiRepoHeaderText.subtitle(place: "harbor, Codex", isInCopy: false, repoCount: 3), "harbor, Codex, 3 repositories")
        XCTAssertEqual(MultiRepoHeaderText.suffix(workerName: "", isInCopy: false, repoCount: 1), "")
        XCTAssertEqual(MultiRepoHeaderText.suffix(workerName: " ", fast: true, isInCopy: false, repoCount: 1), ", " + Copy.Agents.speedFast)
        XCTAssertEqual(MultiRepoHeaderText.suffix(workerName: "", isInCopy: true, repoCount: 1), ", in its own copy")
        XCTAssertEqual(MultiRepoHeaderText.suffix(workerName: "", isInCopy: false, repoCount: 3), ", 3 repositories")
        XCTAssertEqual(MultiRepoHeaderText.suffix(workerName: "Codex", isInCopy: true, repoCount: 3), ", Codex, 3 repositories in a copy")
        XCTAssertEqual(MultiRepoHeaderText.suffix(workerName: "Codex", isInCopy: false, repoCount: 1), ", Codex")
    }

    func testMultiRepoChangesSummaryDisambiguatesAndFolds200Repos() {
        var repos: [RepoChanges] = [
            RepoChanges(id: "a", name: "app", relPath: "ios/app", branch: "feat", target: "main", remote: "origin", files: [changedFile("a.swift")]),
            RepoChanges(id: "b", name: "app", relPath: "web/app", branch: "feat", target: "main", remote: "origin", files: [changedFile("b.ts")], clash: .init(state: .lines)),
            RepoChanges(id: "plain", name: "notes", relPath: "notes", kind: "plain", isGitRepo: false, files: [changedFile("todo.md")]),
            RepoChanges(id: "ro", name: "vendor", relPath: "vendor", readOnly: true, files: [changedFile("lib.c")]),
        ]
        for index in 0..<196 {
            repos.append(RepoChanges(id: "svc-\(index)", name: "svc-\(index)", relPath: "services/svc-\(index)", branch: "main", target: "main", remote: "origin"))
        }

        let summary = MultiRepoChangesSummary(repos: repos, work: nil, showAllClean: false)
        XCTAssertEqual(summary.displayNames["a"], "ios/app")
        XCTAssertEqual(summary.displayNames["b"], "web/app")
        XCTAssertEqual(summary.changedCount, 4)
        XCTAssertEqual(summary.unchangedCount, 196)
        XCTAssertEqual(summary.readyCount, 1)
        XCTAssertEqual(summary.targetBranch, "main")
        XCTAssertEqual(summary.folded.hiddenUnchanged.count, 196)
        XCTAssertEqual(summary.folded.expanded.count, 4)
        XCTAssertEqual(summary.totalsByRepoID["a"], MultiRepoLineTotals(added: 1, removed: 1))
        XCTAssertNil(summary.totalsByRepoID["plain"])
        XCTAssertTrue(summary.canShowMerge)

        let expandedClean = MultiRepoChangesSummary(repos: repos, work: nil, showAllClean: true)
        XCTAssertEqual(expandedClean.folded.collapsed.count, 196)
        XCTAssertTrue(expandedClean.folded.hiddenUnchanged.isEmpty)
    }

    func testMultiRepoMainRowSummaryFormatsPlainReadOnlyNoRemoteAndPush() {
        let plain = WorkRepo(id: "notes", name: "notes", relPath: "notes", kind: "plain", changes: .init(files: 2), main: .init(state: .lost, missing: 9))
        let plainRow = MultiRepoMainRowSummary.make(repo: plain, displayName: "notes")
        XCTAssertTrue(plainRow.isPlain)
        XCTAssertEqual(plainRow.stateText, "notes, 2 files changed")
        XCTAssertTrue(plainRow.notes.isEmpty)
        XCTAssertNil(plainRow.pullRequest)

        let readOnly = WorkRepo(id: "vendor", name: "vendor", readOnly: true, changes: .init(files: 1))
        let readOnlyRow = MultiRepoMainRowSummary.make(repo: readOnly, displayName: "vendor")
        XCTAssertEqual(readOnlyRow.stateText, Copy.Multi.readOnlyNote)
        XCTAssertTrue(readOnlyRow.notes.isEmpty)

        let refused = WorkRepo(
            id: "api",
            name: "api",
            remote: nil,
            checks: .init(state: .failed),
            main: .init(state: .inMain, branch: "main"),
            request: .init(number: 14, url: "http://insecure.example/14"),
            pushState: "refused",
            pushError: "protected"
        )
        let refusedRow = MultiRepoMainRowSummary.make(repo: refused, displayName: "api")
        XCTAssertTrue(refusedRow.isPushRefused)
        XCTAssertNil(refusedRow.pullRequest)
        XCTAssertEqual(refusedRow.stateText, "In main")
        XCTAssertEqual(refusedRow.notes, [Copy.Multi.noRemote, "Push refused: protected", Copy.Fact.checksFailed])

        let validPR = WorkRepo(
            id: "app",
            name: "app",
            remote: "origin",
            main: .init(state: .inMain, branch: "main"),
            request: .init(number: 22, url: "https://github.com/org/app/pull/22"),
            pushState: "pushed"
        )
        let prRow = MultiRepoMainRowSummary.make(repo: validPR, displayName: "app")
        XCTAssertEqual(prRow.pullRequest?.number, 22)
        XCTAssertEqual(prRow.pullRequest?.url.absoluteString, "https://github.com/org/app/pull/22")
        XCTAssertEqual(prRow.notes, [Copy.Multi.pushed])
    }

    func testMultiRepoPullRequestDraftsValidateAndKeepFailedDrafts() {
        let sub = WorkRepo(id: "sub", name: "sub", remote: "origin", changes: .init(commits: 1), parentRepoID: "parent")
        let parent = WorkRepo(id: "parent", name: "parent", remote: "origin", main: .init(state: .open, ahead: 1))
        let local = WorkRepo(id: "local", name: "local", remote: nil, changes: .init(commits: 1))
        let existing = WorkRepo(id: "done", name: "done", remote: "origin", changes: .init(commits: 1), request: .init(number: 3, url: "https://github.com/org/done/pull/3"))
        let plain = WorkRepo(id: "plain", name: "plain", kind: "plain", remote: "origin", changes: .init(files: 1))
        let readOnly = WorkRepo(id: "ro", name: "ro", readOnly: true, remote: "origin", changes: .init(commits: 1))
        let clean = WorkRepo(id: "clean", name: "clean", remote: "origin")
        let merged = WorkRepo(id: "merged", name: "merged", remote: "origin", changes: .init(commits: 1), main: .init(state: .inMain, ahead: 0))

        let eligible = MultiRepoPullRequestDrafts.eligibleRepos(in: [parent, sub, local, existing, plain, readOnly, clean, merged])
        XCTAssertEqual(eligible.map(\.id), ["sub", "parent"])

        var drafts = MultiRepoPullRequestDrafts()
        drafts.prefill(for: eligible, sessionTitle: "Fix retries...", names: ["sub": "sub", "parent": "parent"])
        XCTAssertEqual(drafts["sub"].title, "Fix retries")
        XCTAssertTrue(drafts.canOpen(for: eligible))

        drafts["parent"].title = "  "
        XCTAssertFalse(drafts.canOpen(for: eligible))
        XCTAssertEqual(drafts.missingTitles(for: eligible).map(\.id), ["parent"])

        drafts["parent"].title = "Parent PR"
        let request = drafts.request(for: eligible)
        XCTAssertEqual(request.items.map(\.repoID), ["sub", "parent"])

        let partial = MultiRepoPullRequestsResponse(
            opened: ["sub": pullRequest(number: 1, url: "https://github.com/org/sub/pull/1", title: "Sub PR")],
            failed: ["parent": "auth expired"]
        )
        drafts.apply(partial)
        XCTAssertEqual(drafts["sub"].title, "")
        XCTAssertEqual(drafts["parent"].title, "Parent PR")
        XCTAssertEqual(
            drafts.partialBanner(for: partial, in: eligible, names: ["sub": "sub", "parent": "parent"]),
            "Opened for sub #1. Stopped at parent: auth expired."
        )
    }

    func testMultiRepoPushPlanSkipsPlainReadOnlyAndNoRemote() {
        let plan = MultiRepoPushPlan(workRepos: [
            WorkRepo(id: "parent", name: "parent", remote: "origin", main: .init(state: .open, ahead: 1)),
            WorkRepo(id: "sub", name: "sub", remote: "origin", changes: .init(commits: 1), parentRepoID: "parent"),
            WorkRepo(id: "local", name: "local", remote: nil, changes: .init(commits: 1)),
            WorkRepo(id: "plain", name: "plain", kind: "plain", remote: "origin", changes: .init(files: 1)),
            WorkRepo(id: "ro", name: "ro", readOnly: true, remote: "origin", changes: .init(commits: 1)),
            WorkRepo(id: "clean", name: "clean", remote: "origin"),
            WorkRepo(id: "pushed", name: "pushed", remote: "origin", changes: .init(commits: 1), main: .init(state: .inMain, ahead: 0), pushState: "pushed"),
        ])
        XCTAssertEqual(plan.repos.map(\.id), ["sub", "parent"])
        XCTAssertEqual(plan.request().repos.map(\.repoID), ["sub", "parent"])

        let partial = PushAllResponse(pushed: ["sub": "main"], refused: ["parent": "protected"])
        XCTAssertEqual(plan.partialBanner(for: partial), "Pushed sub. Stopped at parent: protected.")
    }

    func testMultiRepoActionRoutingOpensConfirmSheets() {
        let multi = Work(state: .ready, why: "checked", line: "Ready", repos: [WorkRepo(id: "api"), WorkRepo(id: "app")])
        let single = Work(state: .ready, why: "checked", line: "Ready", repos: [WorkRepo(id: "only")])

        XCTAssertEqual(MultiRepoActionRouting.confirmSheet(for: Work.Step(.land, "Merge into main"), in: multi), .merge)
        XCTAssertNil(MultiRepoActionRouting.confirmSheet(for: Work.Step(.land, "Merge into main"), in: single))
        XCTAssertEqual(MultiRepoActionRouting.confirmSheet(for: Work.Step(.pushAll, Copy.Multi.pushAll), in: multi), .push)
        XCTAssertEqual(MultiRepoActionRouting.confirmSheet(for: Work.Step(.undoMerge, Copy.Multi.undoMerge), in: multi), .undoMerge)
    }

    func testMultiRepoWorkFilterExcludesMergedAndUntouchedRepos() {
        let merged = WorkRepo(id: "api", changes: .init(commits: 1), main: .init(state: .inMain, branch: "main", ahead: 0))
        let untouched = WorkRepo(id: "web", changes: .init(files: 0, commits: 0), main: .init(state: .open, branch: "main", ahead: 0))
        let dirty = RepoChanges(id: "app", files: [changedFile("a.swift")])
        let work = Work(state: .done, why: "in_main", line: "Merged", repos: [merged, untouched])

        let summary = MultiRepoChangesSummary(
            repos: [
                RepoChanges(id: "api", files: [], main: .init(state: .inMain, branch: "main", ahead: 0)),
                RepoChanges(id: "web", files: [], main: .init(state: .open, branch: "main", ahead: 0)),
            ],
            work: work,
            showAllClean: false
        )
        XCTAssertEqual(summary.participatingCount, 0)
        XCTAssertEqual(summary.readyCount, 0)
        XCTAssertFalse(summary.canShowMerge)
        XCTAssertNil(summary.readyLine)

        XCTAssertTrue(MultiRepoWorkFilter.needsMerge(repo: dirty, workRepo: nil))
        XCTAssertFalse(MultiRepoWorkFilter.needsMerge(workRepo: merged))
        XCTAssertFalse(MultiRepoWorkFilter.needsMerge(workRepo: untouched))

        let brandNew = [
            WorkRepo(id: "api", remote: "origin"),
            WorkRepo(id: "app", remote: "origin"),
        ]
        XCTAssertTrue(MultiRepoPushPlan(workRepos: brandNew).isEmpty)
        XCTAssertTrue(MultiRepoPullRequestDrafts.eligibleRepos(in: brandNew).isEmpty)
    }

    func testMultiRepoUndoPlanBlocksEmptyLandingID() {
        let missingID = Work(
            state: .done,
            why: "in_main",
            line: "Merged",
            landing: .init(step: "merge", line: "", landingID: nil),
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain, branch: "main")),
                WorkRepo(id: "app", main: .init(state: .inMain, branch: "main")),
            ]
        )
        let plan = MultiRepoUndoPlan(work: missingID)
        XCTAssertFalse(plan.eligibility.isAllowed)
        XCTAssertEqual(plan.eligibility.blockReason, Copy.Multi.undoMissingLandingID)
    }

    func testMultiRepoPullRequestPartialExcludesOpenedAndRefreshesWork() async {
        let helper = FakeMultiRepoHelper()
        await helper.setChangesResponse(MultiRepoChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [],
            repos: [
                RepoChanges(id: "api", name: "api", remote: "origin", files: [changedFile("a.py")]),
                RepoChanges(id: "app", name: "app", remote: "origin", files: [changedFile("b.swift")]),
            ]
        ))
        var refreshCount = 0
        let refreshedWork = Work(
            state: .ready,
            why: "changed",
            line: "Updated",
            repos: [
                WorkRepo(id: "api", name: "api", remote: "origin", changes: .init(commits: 1)),
                WorkRepo(id: "app", name: "app", remote: "origin", changes: .init(commits: 1)),
            ]
        )
        let model = MultiRepoChangesModel(
            sessionID: "s1",
            client: helper,
            initialWorkRepos: refreshedWork.repos ?? [],
            refreshWork: {
                refreshCount += 1
                return refreshedWork
            }
        )
        await model.load(sessionTitle: "Fix retries")
        model.prefillPullRequests(sessionTitle: "Fix retries")
        await helper.setPullRequestsResponse(MultiRepoPullRequestsResponse(
            opened: ["api": pullRequest(number: 42, url: "https://github.com/org/api/pull/42", title: "Fix retries")],
            failed: ["app": "not signed in to GitHub"]
        ))

        let result = await model.openPullRequests()
        XCTAssertEqual(result?.opened["api"]?.number, 42)
        XCTAssertEqual(refreshCount, 1)
        XCTAssertEqual(model.prEligibleRepos.map(\.id), ["app"])
        XCTAssertEqual(model.pullRequestBanner, "Opened for api #42. Stopped at app: not signed in to GitHub.")
        XCTAssertEqual(model.pullRequestDrafts["app"].title, "Fix retries")
        XCTAssertTrue(model.pullRequestDrafts.canOpen(for: model.prEligibleRepos))

        await helper.setPushResponse(PushAllResponse(pushed: ["api": "main", "app": "main"], refused: [:]))
        _ = await model.pushAll()
        XCTAssertEqual(refreshCount, 2)
        XCTAssertEqual(model.pushNotice, "Pushed 2 repositories")
    }

    func testMultiRepoMergeBlockedWhenChangesNotLoaded() async {
        let helper = FakeMultiRepoHelper()
        let model = MultiRepoChangesModel(sessionID: "s1", client: helper)
        let outcome = await model.landAll(why: "not_landed", sessionTitle: "Fix retries")
        XCTAssertFalse(outcome.succeeded)
        XCTAssertNil(outcome.work)
        XCTAssertEqual(model.problem, Copy.Multi.changesNotLoaded)
        let landCount = await helper.landCallCount
        XCTAssertEqual(landCount, 0)
    }

    func testProjectReposEditorKeepsSectionVisibleWhenOneOfTwoExcluded() async {
        let helper = FakeMultiRepoHelper()
        await helper.setProjectSnapshot(ProjectReposSnapshot(
            path: "/proj",
            repos: [],
            discoveredRepos: [
                ProjectRepo(id: "api", name: "api", relPath: "api", target: "main", remote: "origin"),
                ProjectRepo(id: "app", name: "app", relPath: "app", target: "main", remote: "origin"),
            ],
            hasMultiRepoSupport: true
        ))
        let model = MultiRepoProjectReposModel(path: "/proj", client: helper)
        await model.load()
        XCTAssertTrue(model.shouldShow)
        XCTAssertEqual(model.editor?.rows.count, 2)

        model.editor?.rows[0].included = true
        let saved = await model.save()
        XCTAssertTrue(saved)
        XCTAssertTrue(model.shouldShow)
        XCTAssertEqual(model.editor?.rows.count, 2)
        XCTAssertEqual(model.editor?.rows[0].included, true)
        XCTAssertEqual(model.editor?.rows[1].included, false)
    }

    func testMultiRepoChangesAndChecksDiscardStaleResponses() async {
        let helper = FakeMultiRepoHelper()
        let changesModel = MultiRepoChangesModel(sessionID: "s1", client: helper)
        let gateA = AsyncGate()
        let gateB = AsyncGate()
        let staleResponse = MultiRepoChangesResponse(isGitRepo: true, branch: "stale", repos: [RepoChanges(id: "a"), RepoChanges(id: "b")])
        let freshResponse = MultiRepoChangesResponse(isGitRepo: true, branch: "fresh", repos: [RepoChanges(id: "a"), RepoChanges(id: "b")])
        await helper.enqueueChanges(gate: gateA, response: staleResponse)
        await helper.enqueueChanges(gate: gateB, response: freshResponse)

        let taskA = Task { await changesModel.toggleIgnoreSpace(sessionTitle: "Fix") }
        await gateA.waitUntilEntered()
        let taskB = Task { await changesModel.load(sessionTitle: "Fix") }
        await gateB.waitUntilEntered()

        let requestedFlags = await helper.recordedIgnoreSpaceFlags
        XCTAssertEqual(requestedFlags, [true, true])

        await gateB.release()
        await taskB.value
        await gateA.release()
        await taskA.value
        XCTAssertEqual(changesModel.response?.branch, "fresh")
        XCTAssertTrue(changesModel.ignoreSpace)

        let checksModel = MultiRepoChecksModel(sessionID: "s1", client: helper)
        let checksGateA = AsyncGate()
        let checksGateB = AsyncGate()
        await helper.enqueueChecks(gate: checksGateA, response: MultiRepoChecksResponse(repos: [RepoChecks(id: "old1"), RepoChecks(id: "old2")]))
        await helper.enqueueChecks(gate: checksGateB, response: MultiRepoChecksResponse(repos: [RepoChecks(id: "new1"), RepoChecks(id: "new2")]))

        let checksTaskA = Task { await checksModel.load() }
        await checksGateA.waitUntilEntered()
        let checksTaskB = Task { await checksModel.load() }
        await checksGateB.waitUntilEntered()
        await checksGateB.release()
        await checksTaskB.value
        await checksGateA.release()
        await checksTaskA.value
        XCTAssertEqual(checksModel.response?.repos?.map(\.id), ["new1", "new2"])
    }

    func testMultiRepoChecksGroupFoldsUnchangedAndDisambiguates() {
        var repos: [RepoChecks] = [
            RepoChecks(id: "a", name: "app", relPath: "ios/app", checks: [checkItem("t1", name: "Tests", state: "failed")], hasChanges: true),
            RepoChecks(id: "b", name: "app", relPath: "web/app", checks: [checkItem("t2", name: "Tests", state: "passed")], hasChanges: false),
        ]
        for index in 0..<6 {
            repos.append(RepoChecks(id: "c-\(index)", name: "svc-\(index)", relPath: "svc-\(index)", checks: [], hasChanges: false))
        }
        let group = MultiRepoChecksGroup(repos: repos, showAllUnchanged: false)
        XCTAssertEqual(group.displayNames["a"], "ios/app")
        XCTAssertEqual(group.displayNames["b"], "web/app")
        XCTAssertEqual(group.expanded.map(\.id), ["a"])
        XCTAssertTrue(group.collapsed.isEmpty)
        XCTAssertEqual(group.hiddenUnchanged.count, 7)

        let expanded = MultiRepoChecksGroup(repos: repos, showAllUnchanged: true)
        XCTAssertEqual(expanded.collapsed.count, 7)
        XCTAssertTrue(expanded.hiddenUnchanged.isEmpty)
    }

    func testMultiRepoUndoPlanReflectsPartialState() {
        let partial = Work(
            state: .needsYou,
            why: "not_landed",
            line: "api merged, app didn’t",
            landing: .init(step: "merge", line: "", landingID: "land-42"),
            repos: [
                WorkRepo(id: "api", main: .init(state: .inMain, branch: "main")),
                WorkRepo(id: "app", main: .init(state: .open, branch: "main")),
            ]
        )
        let plan = MultiRepoUndoPlan(work: partial)
        XCTAssertTrue(plan.eligibility.isAllowed)
        XCTAssertTrue(plan.eligibility.onlySafe)
        XCTAssertEqual(plan.title, Copy.Multi.undoMergeSafeTitle)
        XCTAssertEqual(plan.note, Copy.Multi.undoMergeSafeNote)
        XCTAssertEqual(plan.affectedRepos.map(\.id), ["api"])
        XCTAssertEqual(plan.request().landingID, "land-42")
        XCTAssertTrue(plan.request().onlySafe)
    }

    func testProjectReposEditorFolds200AndValidatesSubmodules() {
        let parent = ProjectRepo(id: "parent", name: "parent", relPath: "parent", kind: "git", target: "main", remote: "origin")
        let sub = ProjectRepo(id: "sub", name: "sub", relPath: "parent/sub", kind: "submodule", target: nil, remote: "origin", parentRepoID: "parent")
        var discovered: [ProjectRepo] = []
        for index in 0..<198 {
            discovered.append(ProjectRepo(id: "d-\(index)", name: "svc-\(index)", relPath: "services/svc-\(index)", kind: "git", target: "main", remote: "origin"))
        }
        let snapshot = ProjectReposSnapshot(path: "/proj", repos: [parent, sub], discoveredRepos: discovered, hasMultiRepoSupport: true)
        var editor = ProjectReposEditorState(snapshot: snapshot)

        XCTAssertEqual(editor.rows.count, 200)
        XCTAssertEqual(editor.folded.visible.count, 20)
        XCTAssertEqual(editor.folded.hiddenCount, 180)
        XCTAssertFalse(editor.isDirty)
        XCTAssertEqual(editor.validationError, "sub needs a target branch.")

        editor.showAll = true
        XCTAssertEqual(editor.folded.visible.count, 200)

        editor.rows[1].target = "main"
        XCTAssertNil(editor.validationError)
        XCTAssertTrue(editor.isDirty)
        XCTAssertTrue(editor.canSave)

        editor.rows[0].included = false
        XCTAssertEqual(editor.validationError, "sub can’t be included without parent.")
        XCTAssertFalse(editor.canSave)

        editor.rows[1].readOnly = true
        XCTAssertNil(editor.validationError)
        XCTAssertTrue(editor.canSave)
        let choices = editor.choices()
        XCTAssertEqual(choices[0].included, false)
        XCTAssertEqual(choices[1].readOnly, true)
        XCTAssertNil(choices[1].target)
    }

    func testMultiRepoChangesModelOlderHelperFallbackAndPartialCommit() async {
        let helper = FakeMultiRepoHelper()
        await helper.setChangesError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let model = MultiRepoChangesModel(sessionID: "s1", client: helper)
        await model.load(sessionTitle: "Fix retries")
        XCTAssertTrue(model.isUnsupported)
        XCTAssertTrue(model.shouldFallback)
        XCTAssertNil(model.problem)

        await helper.setChangesError(nil)
        await helper.setChangesResponse(MultiRepoChangesResponse(
            isGitRepo: true,
            branch: "main",
            files: [],
            repos: [
                RepoChanges(id: "api", name: "api", branch: "feat", target: "main", remote: "origin", files: [changedFile("a.py")]),
                RepoChanges(id: "app", name: "app", branch: "feat", target: "main", remote: "origin", files: [changedFile("b.swift")]),
            ]
        ))
        await model.load(sessionTitle: "Fix retries")
        XCTAssertFalse(model.isUnsupported)
        XCTAssertFalse(model.shouldFallback)
        XCTAssertEqual(model.commitMessages["api"], "Fix retries")
        XCTAssertEqual(model.commitMessages["app"], "Fix retries")

        await helper.setCommitResponse(MultiRepoCommitResponse(commits: ["api": "abc"], failed: ["app": "secret found"]))
        let allOK = await model.commitAll(sessionTitle: "Fix retries")
        XCTAssertFalse(allOK)
        XCTAssertEqual(model.commitBanner, "Committed api. Stopped at app: secret found.")
        XCTAssertEqual(model.commitMessages["api"], "")
        XCTAssertEqual(model.commitMessages["app"], "Fix retries")
    }

    func testMultiRepoChecksModelFallbackAndGrouping() async {
        let helper = FakeMultiRepoHelper()
        await helper.setChecksError(APIError.serverError(statusCode: 405, message: "Method Not Allowed"))
        let model = MultiRepoChecksModel(sessionID: "s1", client: helper)
        await model.load()
        XCTAssertTrue(model.isUnsupported)
        XCTAssertTrue(model.shouldFallback)
        XCTAssertNil(model.problem)

        await helper.setChecksError(nil)
        await helper.setChecksResponse(MultiRepoChecksResponse(repos: [
            RepoChecks(id: "api", name: "api", hasChanges: true),
            RepoChecks(id: "web", name: "web", hasChanges: false),
        ]))
        await model.load()
        XCTAssertFalse(model.shouldFallback)
        XCTAssertEqual(model.response?.repos?.count, 2)
    }

    func testMultiRepoProjectReposModelFallbackAndSave() async {
        let helper = FakeMultiRepoHelper()
        await helper.setProjectError(APIError.serverError(statusCode: 404, message: "Not Found"))
        let model = MultiRepoProjectReposModel(path: "/proj", client: helper)
        await model.load()
        XCTAssertTrue(model.isUnsupported)
        XCTAssertFalse(model.shouldShow)
        XCTAssertNil(model.problem)

        await helper.setProjectError(nil)
        await helper.setProjectSnapshot(ProjectReposSnapshot(
            path: "/proj",
            repos: [ProjectRepo(id: "only", name: "only", target: "main")],
            discoveredRepos: [],
            hasMultiRepoSupport: true
        ))
        await model.load()
        XCTAssertFalse(model.shouldShow)

        await helper.setProjectSnapshot(ProjectReposSnapshot(
            path: "/proj",
            repos: [
                ProjectRepo(id: "api", name: "api", target: "main", remote: "origin"),
                ProjectRepo(id: "app", name: "app", target: "main", remote: "origin"),
            ],
            discoveredRepos: [],
            hasMultiRepoSupport: true
        ))
        await model.load()
        XCTAssertTrue(model.shouldShow)
        model.editor?.rows[1].readOnly = true
        let saved = await model.save()
        XCTAssertTrue(saved)
        XCTAssertEqual(model.savedNotice, Copy.Multi.savedRepositories)
        let savedCount = await helper.updateProjectCallCount
        XCTAssertEqual(savedCount, 1)
    }

    func testMultiRepoMacDraftCopyFollowsVoiceRules() {
        let lines = [
            Copy.Multi.commit,
            Copy.Multi.committing,
            Copy.Multi.pushing,
            Copy.Multi.merging,
            Copy.Multi.openingPullRequests,
            Copy.Multi.undoing,
            Copy.Multi.saving,
            Copy.Multi.savedRepositories,
            Copy.Multi.mergeInto("main"),
            Copy.Multi.pushed,
            Copy.Multi.pushRefused(nil),
            Copy.Multi.pushRefused("protected"),
            Copy.Multi.pushPartial(pushed: ["api"], refusedName: "app", detail: "protected"),
            Copy.Multi.pullRequestsPartial(opened: ["api"], failedName: "app", detail: "expired"),
            Copy.Multi.pullRequestTitle("api"),
            Copy.Multi.pullRequestBody,
            Copy.Multi.openAsDraft,
            Copy.Multi.openPullRequestsTitle(2),
            Copy.Multi.openPullRequestsNote,
            Copy.Multi.openPullRequestsButton(2),
            Copy.Multi.openPullRequestLink(12),
            Copy.Multi.targetBranch,
            Copy.Multi.includeSwitch,
            Copy.Multi.submoduleKind,
            Copy.Multi.plainKind,
            Copy.Multi.readOnlyKind,
            Copy.Multi.submoduleNeedsTarget("sub"),
            Copy.Multi.submoduleNeedsParent("sub", parent: "parent"),
            Copy.Multi.blankPullRequestTitle("api"),
            Copy.Multi.mergeMissingMessages(["api", "app"]),
            Copy.Multi.stateInMain("main"),
            Copy.Multi.stateNotMerged("main"),
            Copy.Multi.stateVerifying("main"),
            Copy.Multi.stateUnclear("main"),
            Copy.Multi.stateMissing(3, branch: "main"),
            Copy.Multi.undoSkipped(reverted: ["api"], skippedName: "app", detail: "moved"),
            Copy.Multi.undoDone,
            Copy.Multi.noRemoteShort,
            Copy.Multi.askAboutChanges,
            Copy.Multi.restore,
            Copy.Multi.singleColumn,
            Copy.Multi.sideBySide,
            Copy.Multi.pushedAll(2),
            Copy.Multi.undoMissingLandingID,
            Copy.Multi.changesNotLoaded,
        ]
        let banned = ["worktree", "reflog", "cherry-pick", "staging area", "hunk", "rebase", "conflict"]
        for line in lines {
            XCTAssertFalse(line.contains("\u{2014}"), "Em dash in \(line)")
            XCTAssertFalse(line.contains("--"), "Double dash in \(line)")
            XCTAssertFalse(line.contains("!"), "Exclamation in \(line)")
            XCTAssertFalse(line.contains("\u{00B7}"), "Middle dot in \(line)")
            XCTAssertFalse(line.contains("|"), "Pipe in \(line)")
            XCTAssertFalse(line.contains("/"), "Slash in \(line)")
            let lower = line.lowercased()
            for word in banned {
                XCTAssertFalse(lower.contains(word), "Banned word \(word) in \(line)")
            }
            XCTAssertNil(lower.range(of: #"\b(repo|head|land)\b"#, options: .regularExpression), "Banned term in \(line)")
        }
    }

    // MARK: - Paired phone terminal permission and project extras

    func testPairedPhoneDecodesAllowTerminalAndGuardsOlderHelpers() throws {
        func decodePhone(_ json: [String: Any]) throws -> PairedPhone {
            var payload: [String: Any] = [
                "id": "p1",
                "name": "iPhone",
                "model": "iPhone17,1",
                "app": "3.0",
                "paired_at": "2026-12-25T10:00:00Z",
                "last_seen": "2026-12-26T04:00:00Z",
                "connected": true,
            ]
            for (key, value) in json { payload[key] = value }
            let data = try JSONSerialization.data(withJSONObject: payload)
            return try JSONDecoder().decode(PairedPhone.self, from: data)
        }

        // Older helper without allow_terminal defaults to false and marks terminal unsupported.
        let older = try decodePhone(["rights": "all"])
        XCTAssertFalse(older.allowTerminal)
        XCTAssertFalse(older.supportsTerminal)
        XCTAssertTrue(older.hasFullRights)
        XCTAssertFalse(older.canToggleTerminal)
        XCTAssertEqual(older.terminalNote, Copy.Terminal.updateMac)
        XCTAssertThrowsError(try APIClient.validatedPhoneTerminalReply(older)) { error in
            XCTAssertEqual((error as? APIError)?.statusCode, 501)
        }

        let olderNoRights = try decodePhone([:])
        XCTAssertFalse(olderNoRights.supportsTerminal)
        XCTAssertFalse(olderNoRights.hasFullRights)
        XCTAssertEqual(olderNoRights.terminalNote, Copy.Terminal.updateMac)

        let nullFlag = try decodePhone(["allow_terminal": NSNull()])
        XCTAssertFalse(nullFlag.allowTerminal)
        XCTAssertFalse(nullFlag.supportsTerminal)

        let wrongType = try decodePhone(["allow_terminal": "yes"])
        XCTAssertFalse(wrongType.allowTerminal)
        XCTAssertFalse(wrongType.supportsTerminal)

        let disabled = try decodePhone(["rights": "all", "allow_terminal": false])
        XCTAssertFalse(disabled.allowTerminal)
        XCTAssertTrue(disabled.supportsTerminal)
        XCTAssertTrue(disabled.canToggleTerminal)
        XCTAssertEqual(disabled.terminalNote, Copy.Terminal.allowPhoneNote)
        XCTAssertEqual(try APIClient.validatedPhoneTerminalReply(disabled).allowTerminal, false)

        let enabled = try decodePhone(["rights": "all", "allow_terminal": true])
        XCTAssertTrue(enabled.allowTerminal)
        XCTAssertTrue(enabled.supportsTerminal)
        XCTAssertTrue(enabled.canToggleTerminal)
        XCTAssertEqual(try APIClient.validatedPhoneTerminalReply(enabled).allowTerminal, true)

        // Turning on requires rights == "all" (null, invalid, and missing fail closed),
        // while an already-enabled toggle can always be turned off.
        let nullRights = try decodePhone(["rights": NSNull(), "allow_terminal": false])
        XCTAssertFalse(nullRights.hasFullRights)
        XCTAssertFalse(nullRights.canToggleTerminal)
        XCTAssertEqual(nullRights.terminalNote, Copy.Terminal.phoneNeedsFullAccess)

        let missingRights = try decodePhone(["allow_terminal": false])
        XCTAssertFalse(missingRights.hasFullRights)
        XCTAssertFalse(missingRights.canToggleTerminal)
        XCTAssertEqual(missingRights.terminalNote, Copy.Terminal.phoneNeedsFullAccess)

        let invalidRights = try decodePhone(["rights": "invalid", "allow_terminal": false])
        XCTAssertFalse(invalidRights.hasFullRights)
        XCTAssertFalse(invalidRights.canToggleTerminal)
        XCTAssertEqual(invalidRights.terminalNote, Copy.Terminal.phoneNeedsFullAccess)

        let lookOnly = try decodePhone(["rights": "look", "allow_terminal": false])
        XCTAssertFalse(lookOnly.hasFullRights)
        XCTAssertFalse(lookOnly.canToggleTerminal)
        XCTAssertEqual(lookOnly.terminalNote, Copy.Terminal.phoneNeedsFullAccess)

        let lookOnlyEnabled = try decodePhone(["rights": "look", "allow_terminal": true])
        XCTAssertTrue(lookOnlyEnabled.canToggleTerminal)

        let missingRightsEnabled = try decodePhone(["allow_terminal": true])
        XCTAssertTrue(missingRightsEnabled.canToggleTerminal)

        let changeData = try JSONEncoder().encode(PhoneTerminalChange(allowTerminal: true))
        let changeJSON = try JSONSerialization.jsonObject(with: changeData) as? [String: Any]
        XCTAssertEqual(changeJSON?["allow_terminal"] as? Bool, true)
        XCTAssertNil(changeJSON?["rights"])
    }

    func testAppModelGuardsPhoneTerminalBeforeLiveRouteExists() async throws {
        let app = try makeApp()

        let oldPhone = PairedPhone(id: "p1", name: "iPhone", rights: "all", allowTerminal: false, supportsTerminal: false)
        let lookPhone = PairedPhone(id: "p2", name: "iPad", rights: "look", allowTerminal: false, supportsTerminal: true)
        let nullRightsPhone = PairedPhone(id: "p4", name: "iPhone", rights: nil, allowTerminal: false, supportsTerminal: true)
        let readyPhone = PairedPhone(id: "p3", name: "iPhone", rights: "all", allowTerminal: false, supportsTerminal: true)

        app.setPhonesForTesting([oldPhone])
        await app.setPhoneTerminal(id: "p1", allowed: true)
        XCTAssertEqual(app.phoneTerminalProblem, Copy.Actions.notConnected)
        XCTAssertFalse(app.phones[0].allowTerminal)

        XCTAssertEqual(
            AppModel.phoneTerminalGuardError(existing: oldPhone, isOldHelper: false, hasClient: false, allowed: true),
            Copy.Actions.notConnected
        )
        XCTAssertEqual(
            AppModel.phoneTerminalGuardError(existing: readyPhone, isOldHelper: true, hasClient: true, allowed: true),
            Copy.Terminal.updateMac
        )
        XCTAssertEqual(
            AppModel.phoneTerminalGuardError(existing: nil, isOldHelper: false, hasClient: true, allowed: true),
            Copy.Terminal.phoneNotPaired
        )
        XCTAssertEqual(
            AppModel.phoneTerminalGuardError(existing: oldPhone, isOldHelper: false, hasClient: true, allowed: true),
            Copy.Terminal.updateMac
        )
        XCTAssertEqual(
            AppModel.phoneTerminalGuardError(existing: lookPhone, isOldHelper: false, hasClient: true, allowed: true),
            Copy.Terminal.phoneNeedsFullAccess
        )
        XCTAssertEqual(
            AppModel.phoneTerminalGuardError(existing: nullRightsPhone, isOldHelper: false, hasClient: true, allowed: true),
            Copy.Terminal.phoneNeedsFullAccess
        )
        XCTAssertNil(
            AppModel.phoneTerminalGuardError(existing: lookPhone, isOldHelper: false, hasClient: true, allowed: false)
        )
        XCTAssertNil(
            AppModel.phoneTerminalGuardError(existing: readyPhone, isOldHelper: false, hasClient: true, allowed: true)
        )

        // Applying updates requires matching generation and existing phone (never resurrects removed phones).
        app.setPhonesForTesting([oldPhone, lookPhone])
        let currentGen = app.connectionGeneration
        let fetchBeforeMutation = app.currentPhonesFetchSeqForTesting()
        let updatedP2 = PairedPhone(id: "p2", name: "iPad", rights: "all", allowTerminal: true, supportsTerminal: true)
        app.applyPhoneTerminalUpdate(updatedP2, requested: true, generation: currentGen - 1)
        XCTAssertFalse(app.phones[1].allowTerminal)

        app.applyPhoneTerminalUpdate(
            PairedPhone(id: "removed", name: "Old", rights: "all", allowTerminal: true, supportsTerminal: true),
            requested: true,
            generation: currentGen
        )
        XCTAssertEqual(app.phones.map(\.id), ["p1", "p2"])

        app.applyPhoneTerminalUpdate(updatedP2, requested: true, generation: currentGen)
        XCTAssertEqual(app.phones.map(\.id), ["p1", "p2"])
        XCTAssertTrue(app.phones[1].allowTerminal)
        XCTAssertNil(app.phoneTerminalProblem)

        // A stale fetch started before the mutation must not revert the saved toggle.
        let staleFetch = try JSONDecoder().decode(
            PairedPhones.self,
            from: JSONSerialization.data(withJSONObject: [
                "devices": [
                    [
                        "id": "p1", "name": "iPhone", "model": "", "app": "",
                        "paired_at": "", "last_seen": "", "connected": false,
                        "rights": "all",
                    ],
                    [
                        "id": "p2", "name": "iPad", "model": "", "app": "",
                        "paired_at": "", "last_seen": "", "connected": false,
                        "rights": "all", "allow_terminal": false,
                    ],
                ],
                "paired_before": false,
                "old_phone_here": false,
            ])
        )
        app.take(staleFetch, startedAt: fetchBeforeMutation, generation: currentGen)
        XCTAssertTrue(app.phones[1].allowTerminal)

        // A fetch started after the mutation accepts newer server state and drops removed phones.
        let freshFetchSeq = app.currentPhonesFetchSeqForTesting()
        let freshFetch = try JSONDecoder().decode(
            PairedPhones.self,
            from: JSONSerialization.data(withJSONObject: [
                "devices": [
                    [
                        "id": "p2", "name": "iPad", "model": "", "app": "",
                        "paired_at": "", "last_seen": "", "connected": false,
                        "rights": "all", "allow_terminal": false,
                    ],
                ],
                "paired_before": false,
                "old_phone_here": false,
            ])
        )
        app.take(freshFetch, startedAt: freshFetchSeq, generation: currentGen)
        XCTAssertEqual(app.phones.map(\.id), ["p2"])
        XCTAssertFalse(app.phones[0].allowTerminal)

        // A failed disable reports couldNotTurnOff rather than updateMac or phoneNeedsFullAccess.
        app.applyPhoneTerminalUpdate(
            PairedPhone(id: "p2", name: "iPad", rights: "all", allowTerminal: true, supportsTerminal: true),
            requested: false,
            generation: currentGen
        )
        XCTAssertEqual(app.phoneTerminalProblem, Copy.Terminal.couldNotTurnOff)

        // A stale generation poll is ignored completely.
        app.dismissPhoneTerminalProblem()
        app.take(staleFetch, startedAt: freshFetchSeq, generation: currentGen - 1)
        XCTAssertEqual(app.phones.map(\.id), ["p2"])

        XCTAssertEqual(
            AppModel.phoneTerminalError(for: APIError.serverError(statusCode: 404, message: "Not Found")),
            Copy.Terminal.updateMac
        )
        XCTAssertEqual(
            AppModel.phoneTerminalError(for: APIError.serverError(statusCode: 422, message: "")),
            Copy.Terminal.updateMac
        )
        XCTAssertEqual(
            AppModel.phoneTerminalError(for: APIError.serverError(statusCode: 501, message: Copy.Terminal.updateMac)),
            Copy.Terminal.updateMac
        )
        XCTAssertEqual(
            AppModel.phoneTerminalError(for: APIError.forbidden("Not allowed")),
            "Not allowed"
        )
    }

    func testProjectActionDraftValidatesFieldsAndOmitsTrust() throws {
        var draft = ProjectActionDraft()
        if case .failure(.nameRequired) = draft.makeRequest(path: "/work/app") {} else {
            XCTFail("Expected nameRequired")
        }

        draft.name = "  Dev  "
        if case .failure(.commandRequired) = draft.makeRequest(path: "/work/app") {} else {
            XCTFail("Expected commandRequired")
        }

        draft.command = "  pnpm dev  "
        draft.previewURL = "javascript:alert(1)"
        if case .failure(.invalidPreviewURL) = draft.makeRequest(path: "/work/app") {} else {
            XCTFail("Expected invalidPreviewURL")
        }

        draft.previewURL = "http://localhost:5173"
        draft.isAsync = true
        draft.stopOnSettle = true
        guard case let .success(request) = draft.makeRequest(path: "/work/app") else {
            return XCTFail("Expected valid request")
        }
        let encoded = try JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any]
        XCTAssertEqual(encoded?["path"] as? String, "/work/app")
        XCTAssertEqual(encoded?["name"] as? String, "Dev")
        XCTAssertEqual(encoded?["command"] as? String, "pnpm dev")
        XCTAssertEqual(encoded?["preview_url"] as? String, "http://localhost:5173")
        XCTAssertEqual(encoded?["async"] as? Bool, true)
        XCTAssertEqual(encoded?["stop_on_settle"] as? Bool, true)
        XCTAssertNil(encoded?["trusted"])
        XCTAssertNil(encoded?["trust_hash"])
    }

    func testProjectExtrasWorkShowsMeasuringThenHidesMissingRoutesWithoutError() async {
        let terminal = FakeProjectTerminalHelper()
        let project = FakeProjectStopHelper()
        await terminal.setActionsError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await terminal.setSpaceError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await terminal.setHoldSpace(true)

        let extras = ProjectExtrasWork(path: "/work/app", terminal: terminal, project: project)
        let loadTask = Task { await extras.load() }
        for _ in 0..<50 {
            if await terminal.spaceFetchCount > 0 { break }
            await Task.yield()
        }
        XCTAssertTrue(extras.isLoadingSpace)
        XCTAssertTrue(extras.showsSpaceSection)
        XCTAssertTrue(extras.spaceSectionState.showsMeasuring)

        await terminal.releaseSpace()
        await loadTask.value

        XCTAssertFalse(extras.actionsSupported)
        XCTAssertFalse(extras.spaceSupported)
        XCTAssertFalse(extras.showsActionsSection)
        XCTAssertFalse(extras.showsSpaceSection)
        XCTAssertFalse(extras.hasVisibleContent)
        XCTAssertNil(extras.actionsProblem)
        XCTAssertNil(extras.spaceProblem)
        XCTAssertFalse(extras.needsReloadOnReconnect)
    }

    func testProjectExtrasWorkAddTrustRunStopAndClearConfirmation() async {
        let terminal = FakeProjectTerminalHelper()
        let project = FakeProjectStopHelper()
        let untrusted = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev",
            source: .t3JSON,
            trusted: false,
            trustHash: "hash-1",
            previewURL: "http://localhost:5173"
        )
        let running = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev",
            source: .t3JSON,
            trusted: true,
            trustHash: "hash-1",
            previewURL: "http://localhost:5173",
            running: ProjectAction.Running(pid: 42, startedAt: "2026-12-26T01:40:12Z", ports: [5173], seconds: 120)
        )
        let restarted = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev",
            source: .t3JSON,
            trusted: true,
            trustHash: "hash-1",
            previewURL: "http://localhost:5173",
            running: ProjectAction.Running(pid: 99, startedAt: "2026-12-26T02:00:00Z", ports: [5173], seconds: 5)
        )
        let space = ProjectSpace(
            copyCount: 2,
            totalBytes: 4_000_000_000,
            clearableBytes: 2_000_000_000,
            folders: [
                ProjectSpaceFolder(copy: "copy-1", path: "node_modules", bytes: 1_500_000_000, safe: true),
                ProjectSpaceFolder(copy: "copy-2", path: "dist", bytes: 500_000_000, safe: false),
            ]
        )
        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [untrusted]))
        await terminal.setSpace(space)

        var programRefreshCount = 0
        let extras = ProjectExtrasWork(path: "/work/app", terminal: terminal, project: project)
        extras.onProgramsChanged = { programRefreshCount += 1 }
        await extras.load()
        XCTAssertTrue(extras.showsActionsSection)
        XCTAssertTrue(extras.showsSpaceSection)

        // 409 on malformed t3.json keeps form open and preserves draft.
        extras.openAddForm()
        extras.actionDraft.name = "Test"
        extras.actionDraft.command = "pytest"
        await terminal.setAddError(APIError.serverError(statusCode: 409, message: ""))
        let failedSave = await extras.saveAction()
        XCTAssertFalse(failedSave)
        XCTAssertTrue(extras.isAddFormOpen)
        XCTAssertEqual(extras.actionDraft.name, "Test")
        XCTAssertEqual(extras.actionDraft.command, "pytest")
        XCTAssertEqual(extras.addActionProblem, Copy.Actions.badT3JSON)

        await terminal.setAddError(nil)
        let okSave = await extras.saveAction()
        XCTAssertTrue(okSave)
        XCTAssertFalse(extras.isAddFormOpen)
        XCTAssertEqual(extras.actionDraft, ProjectActionDraft())

        // Untrusted action captures pending trust synchronously so sheet dismissal cannot drop the run.
        extras.requestRun(untrusted)
        XCTAssertEqual(extras.pendingTrust?.trustHash, "hash-1")
        let runsBeforeConfirm = await terminal.recordedRuns
        XCTAssertTrue(runsBeforeConfirm.isEmpty)

        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [running]))
        await terminal.setRunResponse(ProjectActionRunResponse(action: running, running: running.running, line: "Started"))
        let confirmRunTask = extras.triggerTrustAndRun()
        extras.cancelTrust()
        await confirmRunTask?.value
        let runsAfterConfirm = await terminal.recordedRuns
        XCTAssertEqual(runsAfterConfirm.count, 1)
        XCTAssertEqual(runsAfterConfirm[0].trustHash, "hash-1")
        XCTAssertEqual(programRefreshCount, 1)

        // 403 refusal during run refreshes actions while keeping the error message visible.
        let refreshedUntrusted = ProjectAction(
            id: "dev",
            name: "Dev",
            command: "pnpm dev --strict",
            source: .t3JSON,
            trusted: false,
            trustHash: "hash-2"
        )
        await terminal.setRunError(APIError.forbidden("Trust hash expired."))
        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [refreshedUntrusted]))
        extras.requestRun(untrusted)
        await extras.confirmTrustAndRun()
        XCTAssertEqual(extras.actionsProblem, "Trust hash expired.")
        XCTAssertEqual(extras.actionsResponse?.actions.first?.trustHash, "hash-2")
        await terminal.setRunError(nil)

        // Double-clicking Run on a trusted action sends only one request.
        await terminal.setHoldRun(true)
        await terminal.setRunResponse(ProjectActionRunResponse(action: running, running: running.running, line: "Started"))
        let firstRun = extras.triggerRun(running)
        let secondRun = extras.triggerRun(running)
        XCTAssertNotNil(firstRun)
        XCTAssertNil(secondRun)
        for _ in 0..<50 {
            if await terminal.recordedRuns.count == 3 { break }
            await Task.yield()
        }
        await terminal.releaseRun()
        await firstRun?.value
        let runsAfterDoubleClick = await terminal.recordedRuns
        XCTAssertEqual(runsAfterDoubleClick.count, 3)

        // Force stop and notice stay tied to running.id; restarting as a new PID resets both.
        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [running]))
        await extras.loadActions()
        await project.setStopAnswers([
            StoppedProgram(hasEnded: false, line: "Still running"),
            StoppedProgram(hasEnded: true, line: "Stopped"),
        ])
        await project.setHoldStop(true)
        let firstStop = extras.triggerStop(running, force: false)
        let secondStop = extras.triggerStop(running, force: false)
        XCTAssertNotNil(firstStop)
        XCTAssertNil(secondStop)
        for _ in 0..<50 {
            if await project.stopCallCount == 1 { break }
            await Task.yield()
        }
        await project.releaseStop()
        await firstStop?.value
        let stopCallsAfterDoubleClick = await project.stopCallCount
        XCTAssertEqual(stopCallsAfterDoubleClick, 1)
        XCTAssertTrue(extras.forceStopActionIDs.contains("dev"))
        XCTAssertEqual(extras.actionNotices["dev"], "Still running")

        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [restarted]))
        await extras.loadActions()
        XCTAssertFalse(extras.forceStopActionIDs.contains("dev"))
        XCTAssertNil(extras.actionNotices["dev"])

        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [untrusted]))
        await extras.stopAction(restarted, force: false)
        XCTAssertFalse(extras.forceStopActionIDs.contains("dev"))
        XCTAssertEqual(extras.actionNotices["dev"], "Stopped")
        XCTAssertEqual(programRefreshCount, 3)

        await terminal.setActions(ProjectActionsResponse(source: .t3JSON, actions: [restarted]))
        await extras.loadActions()
        XCTAssertNil(extras.actionNotices["dev"])

        // Clear caches captures pending space synchronously so sheet dismissal cannot drop the clear.
        extras.requestClearCaches()
        XCTAssertEqual(extras.pendingClearSpace?.copyCount, 2)
        let clearsBeforeConfirm = await terminal.recordedClears
        XCTAssertTrue(clearsBeforeConfirm.isEmpty)

        let confirmClearTask = extras.triggerClearCaches()
        extras.cancelClearCaches()
        await confirmClearTask?.value
        let clearsAfterConfirm = await terminal.recordedClears
        XCTAssertEqual(clearsAfterConfirm.count, 1)
        XCTAssertEqual(clearsAfterConfirm[0].confirm, true)
        XCTAssertEqual(clearsAfterConfirm[0].folders, ["copy-1/node_modules"])
    }

    // MARK: - Limits, hand-over, guards, races, and split plans

    func testAgreedShortcutIsUnboundAndDoesNotCollide() throws {
        let app = try makeApp()
        let built = MainMenu(desk: Desk(app: app)).buildMenu()
        XCTAssertEqual(AppCommand.agreedKeys, "⌥⌘6")
        XCTAssertEqual(AppCommand.agreed.keys, "⌥⌘6")
        XCTAssertTrue(AppCommand.allCases.contains(.agreed))
        XCTAssertTrue(AppCommand.allCases.contains(.agents))
        XCTAssertTrue(AppCommand.allCases.contains(.request))
        XCTAssertTrue(AppCommand.allCases.contains(.copyLastAnswer))

        var menuKeys: [String: String] = [:]
        func walk(_ menu: NSMenu) {
            for item in menu.items {
                if let key = MainMenu.shortcutText(for: item) {
                    XCTAssertNil(menuKeys[key], "Shortcut \(key) collided between \(menuKeys[key] ?? "") and \(item.title)")
                    menuKeys[key] = item.title
                }
                if let submenu = item.submenu { walk(submenu) }
            }
        }
        walk(built.bar)
        XCTAssertEqual(menuKeys[AppCommand.agreedKeys], AppCommand.agreed.title)
        XCTAssertEqual(menuKeys[AppCommand.agents.keys], AppCommand.agents.title)
        XCTAssertEqual(menuKeys[AppCommand.request.keys], AppCommand.request.title)
        XCTAssertEqual(menuKeys[AppCommand.copyLastAnswer.keys], AppCommand.copyLastAnswer.title)
    }

    func testWindowModelRaceTabAndAgreedToggle() {
        XCTAssertEqual(
            WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false, hasRace: false),
            [.changes, .files, .env]
        )
        XCTAssertEqual(
            WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false, hasRace: true),
            [.changes, .files, .env, .race]
        )
        XCTAssertEqual(
            WindowModel.Side.tabs(open: .race, hasPlan: false, hasChecks: false, hasRace: false),
            [.changes, .files, .env, .race]
        )

        let window = WindowModel()
        window.show("a")
        window.open(.race)
        XCTAssertEqual(window.side, .race)
        window.show("b")
        XCTAssertNil(window.side)

        let before = window.agreedToggleRequest
        window.toggleAgreed()
        XCTAssertEqual(window.agreedToggleRequest, before + 1)
    }

    func testGuardSettingsDraftValidatesBoundsAndReorders() {
        let settings = WorkerSettings(
            handOverAuto: false,
            suggestLocalWhenLow: true,
            fallbackOrder: ["codex", "antigravity", "local"],
            guards: GuardSettings(minFreeDiskGB: 2.5)
        )
        var draft = GuardSettingsDraft(settings: settings, availableAgentIDs: ["claude", "codex", "local"])
        XCTAssertTrue(draft.isValid)
        XCTAssertEqual(draft.fallbackOrder, ["codex", "antigravity", "local"])
        XCTAssertEqual(draft.unrankedAgentIDs, ["claude"])
        XCTAssertEqual(draft.minFreeDiskGB, "2.5")
        XCTAssertFalse(draft.hasChanges(from: settings))
        XCTAssertNil(draft.makeUpdate(from: settings))

        draft.addFallback("claude")
        XCTAssertEqual(draft.fallbackOrder, ["codex", "antigravity", "local", "claude"])
        XCTAssertTrue(draft.unrankedAgentIDs.isEmpty)
        XCTAssertTrue(draft.hasChanges(from: settings))
        XCTAssertEqual(draft.makeUpdate(from: settings)?.fallbackOrder, ["codex", "antigravity", "local", "claude"])

        draft.removeFallback(at: 3)
        XCTAssertEqual(draft.fallbackOrder, ["codex", "antigravity", "local"])
        XCTAssertEqual(draft.unrankedAgentIDs, ["claude"])
        XCTAssertFalse(draft.hasChanges(from: settings))

        draft.sameErrorLimit = "1"
        draft.minFreeDiskGB = "51"
        XCTAssertFalse(draft.isValid)
        XCTAssertNotNil(draft.fieldErrors()["same_error_limit"])
        XCTAssertNotNil(draft.fieldErrors()["min_free_disk_gb"])
        XCTAssertNil(draft.makeUpdate(from: settings))

        draft.sameErrorLimit = "5"
        draft.minFreeDiskGB = "3.5"
        draft.moveFallback(from: 2, by: -1)
        XCTAssertEqual(draft.fallbackOrder, ["codex", "local", "antigravity"])
        XCTAssertTrue(draft.isValid)
        XCTAssertTrue(draft.hasChanges(from: settings))

        let update = draft.makeUpdate(from: settings)
        XCTAssertEqual(update?.guards?.sameErrorLimit, 5)
        XCTAssertEqual(update?.guards?.minFreeDiskGB, 3.5)
        XCTAssertEqual(update?.fallbackOrder, ["codex", "local", "antigravity"])
    }

    func testSplitPlanPolicyDetectsCyclesAndGatesLanding() {
        let cyclic = GroupSummary(id: "g1", title: "Split", state: "draft", parts: [
            .init(id: "p1", title: "One", agentID: "codex", after: ["p2"]),
            .init(id: "p2", title: "Two", agentID: "claude", after: ["p1"]),
        ])
        XCTAssertTrue(SplitPlanPolicy.hasCycle(in: cyclic.parts))
        XCTAssertFalse(SplitPlanPolicy.canStart(group: cyclic, readyAgentIDs: ["codex", "claude"], hasReadyLocalModel: false))

        let valid = GroupSummary(id: "g2", title: "Split", state: "draft", parts: [
            .init(id: "p1", title: "Parse", agentID: "codex", after: []),
            .init(id: "p2", title: "Wire", agentID: Worker.local, after: ["p1"]),
        ])
        XCTAssertFalse(SplitPlanPolicy.hasCycle(in: valid.parts))
        XCTAssertFalse(SplitPlanPolicy.canStart(group: valid, readyAgentIDs: ["codex"], hasReadyLocalModel: false))
        XCTAssertTrue(SplitPlanPolicy.canStart(group: valid, readyAgentIDs: ["codex"], hasReadyLocalModel: true))
        XCTAssertFalse(SplitPlanPolicy.canLand(group: valid))

        var ready = valid
        ready.state = "ready"
        XCTAssertTrue(SplitPlanPolicy.canLand(group: ready))

        var landed = ready
        landed.state = "landed"
        XCTAssertFalse(SplitPlanPolicy.canLand(group: landed))

        XCTAssertEqual(SplitPlanPolicy.stateMark(for: .needsYou), .waiting)
        XCTAssertEqual(SplitPlanPolicy.partMark(for: "in_group"), .arrived)
    }

    func testSidebarArrowsFollowVisibleSessionsAndStopAtTheEnds() {
        let roof = SessionGroups.PlanRoof(
            id: "plan", title: "Plan", state: .working, summary: "",
            sessions: [session("a"), session("b")], totalParts: 2
        )
        let rows: [SessionGroups.Entry] = [.session(session("first")), .plan(roof), .session(session("last"))]
        XCTAssertNil(Sidebar.neighbor(of: "first", by: -1, in: rows, expanded: []))
        XCTAssertEqual(Sidebar.neighbor(of: "first", by: 1, in: rows, expanded: []), "last")
        XCTAssertEqual(Sidebar.neighbor(of: "first", by: 1, in: rows, expanded: ["plan"]), "a")
        XCTAssertEqual(Sidebar.neighbor(of: "last", by: -1, in: rows, expanded: ["plan"]), "b")
        XCTAssertNil(Sidebar.neighbor(of: "last", by: 1, in: rows, expanded: []))
    }

    func testFoldedPlanEntriesHandlesUnsupportedSingleAndMultiPartGroups() {
        let row = WorkRow(
            mark: .waiting,
            line: "Limit reached",
            next: .step(Work.Step(.switch, "Use Codex", agentID: "codex")),
            also: [
                .step(Work.Step(.wait, "Resume at 4:00 PM")),
                .step(Work.Step(.cleanSwitch, "Clean handover", agentID: "codex")),
            ]
        )
        let filtered = FoldedPlanEntries.filteredRow(row, workersSupported: false)
        XCTAssertEqual(filtered.also.compactMap(\.action), [.wait])
        XCTAssertEqual(FoldedPlanEntries.filteredRow(row, workersSupported: true).also.compactMap(\.action), [.wait, .cleanSwitch])

        var single = session("solo-part", active: true, state: .thinking)
        single.work = Work(
            state: .working,
            why: "writing",
            line: "Working",
            group: Work.Group(id: "g-one", title: "One part", part: 1, of: 1)
        )
        let singleSnapshot = SessionGroups([single])
        let workingGroup = singleSnapshot.groups.first { $0.kind == .state(.working) }!
        let resolvedSingle = FoldedPlanEntries.resolve(in: workingGroup, from: singleSnapshot, openID: nil, expanded: false)
        XCTAssertEqual(resolvedSingle, [.session(single)])

        var p1 = session("p1", active: true, state: .thinking)
        p1.work = Work(state: .working, why: "writing", line: "P1", group: Work.Group(id: "g-two", title: "Search rewrite", part: 1, of: 2))
        var p2 = session("p2", active: false, state: .idle)
        p2.work = Work(state: .needsYou, why: "guard", line: "Stopped", group: Work.Group(id: "g-two", title: "Search rewrite", part: 2, of: 2))
        let multiSnapshot = SessionGroups([p1, p2])
        let needsGroup = multiSnapshot.groups.first { $0.kind == .state(.needsYou) }!
        let emptyWorking = multiSnapshot.groups.first { $0.kind == .state(.working) }!
        let resolvedNeeds = FoldedPlanEntries.resolve(in: needsGroup, from: multiSnapshot, openID: nil, expanded: false)
        let resolvedWorking = FoldedPlanEntries.resolve(in: emptyWorking, from: multiSnapshot, openID: nil, expanded: false)
        XCTAssertEqual(resolvedNeeds.count, 1)
        if case let .plan(roof) = resolvedNeeds[0] {
            XCTAssertEqual(FoldedPlanEntries.headerTitle(for: roof), "Search rewrite (2 parts)")
        } else {
            XCTFail("Expected folded plan roof")
        }
        XCTAssertTrue(resolvedWorking.isEmpty)

        var donePart = session("dp1", updated: "2026-01-02T12:00:00Z", active: false, state: .idle)
        donePart.work = Work(state: .done, why: "finished", line: "Done", group: Work.Group(id: "g-active", title: "Active split", part: 1, of: 2))
        var needsPart = session("dp2", updated: "2026-01-02T12:01:00Z", active: false, state: .idle)
        needsPart.work = Work(state: .needsYou, why: "guard", line: "Stopped", group: Work.Group(id: "g-active", title: "Active split", part: 2, of: 2))
        let standaloneDone = (1...6).map { index -> SessionSummary in
            var item = session("done-\(index)", updated: "2026-01-02T10:0\(index):00Z", active: false, state: .idle)
            item.work = Work(state: .done, why: "finished", line: "Done")
            return item
        }
        let mixedSnapshot = SessionGroups([donePart, needsPart] + standaloneDone)
        let doneGroup = mixedSnapshot.groups.first { $0.kind == .state(.done) }!
        XCTAssertTrue(FoldedPlanEntries.hidesSome(in: doneGroup, from: mixedSnapshot, openID: nil))
        let collapsedDone = FoldedPlanEntries.resolve(in: doneGroup, from: mixedSnapshot, openID: nil, expanded: false)
        XCTAssertEqual(collapsedDone.count, SessionGroups.fewDone)
        let expandedDone = FoldedPlanEntries.resolve(in: doneGroup, from: mixedSnapshot, openID: nil, expanded: true)
        XCTAssertEqual(expandedDone.count, 6)
        XCTAssertFalse(expandedDone.contains { entry in
            if case let .plan(roof) = entry { return roof.id == "g-active" }
            return false
        })
    }

    func testFrozenPlansKeepRoofsVisibleAndPreserveKeptState() {
        var freeze = ListFreeze()
        var frozenPlans = FoldedPlanEntries.FrozenPlans()

        var p1 = session("p1", active: true, state: .thinking)
        p1.work = Work(state: .working, why: "writing", line: "P1", group: Work.Group(id: "g1", title: "Split", part: 1, of: 2))
        var p2 = session("p2", active: true, state: .thinking)
        p2.work = Work(state: .working, why: "writing", line: "P2", group: Work.Group(id: "g1", title: "Split", part: 2, of: 2))
        let liveInitial = SessionGroups([p1, p2])
        let initialDisplayed = freeze.display(liveInitial)
        frozenPlans.update(displayed: initialDisplayed, live: liveInitial, isFrozen: false)

        freeze.begin(.hover)
        p1.work = Work(state: .needsYou, why: "guard", line: "Stopped", group: Work.Group(id: "g1", title: "Split", part: 1, of: 2))
        let liveMoved = SessionGroups([p1, p2])
        let frozenDisplayed = freeze.display(liveMoved)
        frozenPlans.update(displayed: frozenDisplayed, live: liveMoved, isFrozen: frozenDisplayed != liveMoved.groups)
        let workingGroup = frozenDisplayed.first { $0.kind == .state(.working) }!
        XCTAssertNil(frozenDisplayed.first { $0.kind == .state(.needsYou) })
        let workingEntries = FoldedPlanEntries.resolve(in: workingGroup, from: frozenPlans, openID: nil, expanded: false)
        XCTAssertEqual(workingEntries.count, 1)
        if case let .plan(roof) = workingEntries[0] {
            XCTAssertEqual(roof.id, "g1")
            XCTAssertEqual(roof.state, .working)
        } else {
            XCTFail("Expected frozen plan roof to stay visible in Working")
        }

        // Verify `kept:` holds a `.ready` plan in Ready while frozen and diverging from live.
        var readyFreeze = ListFreeze()
        var readyPlans = FoldedPlanEntries.FrozenPlans()
        var r1 = session("r1", active: false, state: .idle)
        r1.work = Work(state: .done, why: "finished", line: "Done", group: Work.Group(id: "g-kept", title: "Kept split", part: 1, of: 2))
        var r2 = session("r2", active: false, state: .idle)
        r2.work = Work(state: .done, why: "finished", line: "Done", group: Work.Group(id: "g-kept", title: "Kept split", part: 2, of: 2))
        let kept: [String: Work] = ["r1": Work(state: .ready, why: "finished", line: "Ready")]
        let readyInitial = SessionGroups([r1, r2], kept: kept)
        readyPlans.update(displayed: readyFreeze.display(readyInitial), live: readyInitial, isFrozen: false)

        readyFreeze.begin(.hover)
        var extra = session("x1", active: false, state: .idle, approval: true)
        extra.work = Work(state: .needsYou, why: "approval", line: "Approve")
        let readyLive = SessionGroups([r1, r2, extra], kept: kept)
        let readyDisplayed = readyFreeze.display(readyLive)
        readyPlans.update(displayed: readyDisplayed, live: readyLive, isFrozen: readyDisplayed != readyLive.groups)
        let readyGroup = readyDisplayed.first { $0.kind == .state(.ready) }!
        let readyEntries = FoldedPlanEntries.resolve(in: readyGroup, from: readyPlans, openID: nil, expanded: false)
        XCTAssertEqual(readyEntries.count, 1)
        if case let .plan(roof) = readyEntries[0] {
            XCTAssertEqual(roof.id, "g-kept")
            XCTAssertEqual(roof.state, .ready)
        } else {
            XCTFail("Expected kept plan roof to stay in Ready while frozen")
        }
    }

    func testAutomaticHandOverExplainsTheSwitch() {
        let asked = Asked(step: Asked.handOver, auto: true)
        let handover = Work.Handover(fromAgent: "claude", toAgent: "codex", auto: true)
        XCTAssertEqual(
            HandOverTranscriptMeta.summaryLine(asked: asked, handover: handover, isLatest: true, agents: []),
            "Claude Code limit reached. Handed over to Codex, kept agreed goal"
        )
    }

    func testHandOverTranscriptMetaAppliesLatestMetadataOnly() {
        var older = ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "brief 1")
        older.asked = Asked(step: Asked.handOver)
        var latest = ChatMessage(id: "m2", sessionID: "s1", role: .user, content: "brief 2")
        latest.asked = Asked(step: Asked.handOver)
        let handover = Work.Handover(fromAgent: "claude", toAgent: "codex", step: "step 4 of 6", keptAttempts: 3)

        let latestID = HandOverTranscriptMeta.latestHandOverMessageID(in: [older, latest])
        XCTAssertEqual(latestID, "m2")
        XCTAssertEqual(
            HandOverTranscriptMeta.summaryLine(asked: older.wasAsked!, handover: handover, isLatest: false, agents: []),
            Copy.Asked.handOver
        )
        XCTAssertEqual(
            HandOverTranscriptMeta.summaryLine(asked: latest.wasAsked!, handover: handover, isLatest: true, agents: []),
            "Handed over to Codex at step 4 of 6, kept goal and 3 failed attempts"
        )
        XCTAssertEqual(
            HandOverTranscriptMeta.summaryLine(asked: Asked(step: Asked.handOver, clean: true), handover: handover, isLatest: true, agents: []),
            "Started clean with Codex, kept agreed goal"
        )
    }

    func testAppModelWorkersLifecycle404RollbackAndFilterPreservation() async throws {
        let app = try makeApp()
        let port404 = 19501
        let config404 = URLSessionConfiguration.ephemeral
        config404.protocolClasses = [StubWorkersURLProtocol.self]
        StubWorkersURLProtocol.register(port: port404) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        defer { StubWorkersURLProtocol.unregister(port: port404) }
        app.setClientForTesting(APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port404)", token: "t"), urlSessionConfiguration: config404))

        await app.loadWorkers(path: "/work/harbor-api", days: 7)
        XCTAssertEqual(app.workersSupport, .unsupported)
        XCTAssertFalse(app.workersSupported)
        XCTAssertNil(app.workers)
        XCTAssertNil(app.workersProblem)

        let portLive = 19502
        let configLive = URLSessionConfiguration.ephemeral
        configLive.protocolClasses = [StubWorkersURLProtocol.self]
        let failSwitch = WorkerTestFlag()
        let failFilter = WorkerTestFlag()
        StubWorkersURLProtocol.register(port: portLive) { request in
            let path = request.url?.path ?? ""
            if path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if path == "/api/workers" && (request.httpMethod ?? "GET") == "GET" {
                if failFilter.value {
                    return (500, Data(#"{"detail":"Temporary failure"}"#.utf8))
                }
                return (200, Data(#"{"agents":[{"id":"claude","name":"Claude Code","state":"ready"}],"settings":{"hand_over_auto":false,"suggest_local_when_low":true,"fallback_order":["codex"],"guards":{}}}"#.utf8))
            }
            if path == "/api/workers/settings" && request.httpMethod == "PATCH" {
                if failSwitch.value {
                    return (403, Data(#"{"detail":"Mac only"}"#.utf8))
                }
                return (200, Data(#"{"hand_over_auto":true,"suggest_local_when_low":true,"fallback_order":["codex"],"guards":{}}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        defer { StubWorkersURLProtocol.unregister(port: portLive) }
        app.setClientForTesting(APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(portLive)", token: "t"), urlSessionConfiguration: configLive))

        await app.loadWorkers(path: "/work/harbor-api", days: 7)
        XCTAssertTrue(app.workersSupported)
        XCTAssertEqual(app.workers?.settings.handOverAuto, false)
        XCTAssertEqual(app.workersPathFilter, "/work/harbor-api")

        failFilter.value = true
        await app.loadWorkers(path: nil, days: 7)
        XCTAssertEqual(app.workersPathFilter, "/work/harbor-api")
        XCTAssertNotNil(app.workersProblem)

        failSwitch.value = true
        await app.updateWorkerSwitch(handOverAuto: true)
        XCTAssertEqual(app.workers?.settings.handOverAuto, false)
        XCTAssertEqual(app.workerSettingsProblem, Copy.Workers.changeDefaultsOnMac)

        failSwitch.value = false
        await app.updateWorkerSwitch(handOverAuto: true)
        XCTAssertEqual(app.workers?.settings.handOverAuto, true)
        XCTAssertNil(app.workerSettingsProblem)

        let badGuardError = await app.saveWorkerSettings(WorkerSettingsUpdate(guards: GuardSettings(sameErrorLimit: 1)))
        XCTAssertNotNil(badGuardError)
    }

    func testCreateRaceCachesCreatedSessionsBeforeReturn() async throws {
        let app = try makeApp()
        let port = 19503
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubWorkersURLProtocol.self]
        func sessionDetailJSON(_ id: String) -> Data {
            let summary: [String: Any] = [
                "id": id,
                "title": id,
                "workspace_path": "/work/harbor-api",
                "agent_id": id == "rs1" ? "claude" : "codex",
                "model_id": "default",
                "reasoning_effort": "medium",
                "agent_mode": "agent",
                "sandbox_policy": "workspace",
                "context_length": 32768,
                "auto_approve": false,
                "plan_steps": [],
                "created_at": "2026-01-02T10:00:00Z",
                "updated_at": "2026-01-02T10:00:00Z",
                "message_count": 0,
                "has_pending_approval": false,
                "has_pending_question": false,
                "is_active": true,
                "active_state": "thinking",
            ]
            let payload: [String: Any] = [
                "session": summary,
                "messages": [],
                "pending_approvals": [],
                "pending_questions": [],
                "queued_steers": [],
                "is_active": true,
                "active_state": "thinking",
            ]
            return try! JSONSerialization.data(withJSONObject: payload)
        }
        let rs1Detail = sessionDetailJSON("rs1")
        let rs2Detail = sessionDetailJSON("rs2")
        StubWorkersURLProtocol.register(port: port) { request in
            let path = request.url?.path ?? ""
            if path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if path == "/api/workers" {
                return (200, Data(#"{"agents":[{"id":"claude","name":"Claude Code","state":"ready"},{"id":"codex","name":"Codex","state":"ready"}],"settings":{"hand_over_auto":false,"suggest_local_when_low":true,"fallback_order":[],"guards":{}}}"#.utf8))
            }
            if path == "/api/races" && request.httpMethod == "POST" {
                return (200, Data(#"{"id":"r1","project":"/work/harbor-api","entries":[{"session_id":"rs1","agent_id":"claude"},{"session_id":"rs2","agent_id":"codex"}]}"#.utf8))
            }
            if path == "/api/sessions/rs1" { return (200, rs1Detail) }
            if path == "/api/sessions/rs2" { return (200, rs2Detail) }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        defer { StubWorkersURLProtocol.unregister(port: port) }
        app.setClientForTesting(APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"), urlSessionConfiguration: config))

        await app.loadWorkers(path: nil, days: 7)
        let req = CreateRaceRequest(
            project: "/work/harbor-api",
            prompt: "Add retry",
            agents: [.init(agentID: "claude"), .init(agentID: "codex")]
        )
        let created = try await app.createRace(req)
        XCTAssertEqual(created.id, "r1")
        XCTAssertNotNil(app.session("rs1"))
        XCTAssertNotNil(app.session("rs2"))
        XCTAssertTrue(app.openableSessionIDs.contains("rs1"))
        XCTAssertTrue(app.openableSessionIDs.contains("rs2"))
    }

    func testBackgroundWorkersPollDoesNotDiscardFilterClick() async throws {
        let app = try makeApp()
        let port = 19504
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubWorkersURLProtocol.self]
        let holdHarbor = WorkerTestFlag()
        let harborEntered = WorkerTestFlag()
        let releaseHarbor = WorkerTestLatch()
        let workersRequests = WorkerTestCounter()
        StubWorkersURLProtocol.register(port: port) { request in
            let path = request.url?.path ?? ""
            if path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if path == "/api/workers" {
                workersRequests.increment()
                if holdHarbor.value, request.url?.query?.contains("harbor-api") == true {
                    harborEntered.value = true
                    releaseHarbor.wait(timeout: 5)
                }
                return (200, Data(#"{"agents":[{"id":"claude","name":"Claude Code","state":"ready"}],"settings":{"hand_over_auto":false,"suggest_local_when_low":true,"fallback_order":[],"guards":{}}}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        defer {
            releaseHarbor.signal()
            StubWorkersURLProtocol.unregister(port: port)
        }
        app.setClientForTesting(APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"), urlSessionConfiguration: config))

        await app.loadWorkers(path: nil, days: 7)
        XCTAssertNil(app.workersPathFilter)
        let beforeClick = workersRequests.value

        holdHarbor.value = true
        let filterTask = Task {
            await app.loadWorkers(path: "/work/harbor-api", days: 7)
        }
        for _ in 0..<200 where !harborEntered.value {
            try? await Task.sleep(for: .milliseconds(5))
        }
        XCTAssertTrue(harborEntered.value)
        XCTAssertTrue(app.isLoadingWorkers)

        // Simulate a background refresh firing while the user's filter request is still in flight.
        await app.loadWorkers(days: 7, useCurrentFilter: true, silent: true)
        XCTAssertEqual(workersRequests.value, beforeClick + 1)

        releaseHarbor.signal()
        await filterTask.value
        XCTAssertEqual(app.workersPathFilter, "/work/harbor-api")
        XCTAssertFalse(app.isLoadingWorkers)
    }

    func testPairingSeesAPhoneThatArrivedWhileHiddenOnlyOnce() {
        let work = PairingWork()
        let phone = PairedPhone(id: "p1", name: "iPhone", rights: "look", allowTerminal: false, supportsTerminal: false)
        work.resume(with: [])
        work.resume(with: [phone])
        XCTAssertEqual(work.arrived?.id, phone.id)
        work.pairAnother()
        work.resume(with: [phone])
        XCTAssertNil(work.arrived)
    }

    func testHiddenOverview() async throws {
        let app = try makeApp()
        let port = 19509
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubWorkersURLProtocol.self]
        let reads = WorkerTestCounter()
        let models = WorkerTestCounter()
        StubWorkersURLProtocol.register(port: port) { request in
            switch request.url?.path {
            case "/health": return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            case "/api/models":
                models.increment()
                return (200, Data(#"{"models":[]}"#.utf8))
            case "/api/agents":
                reads.increment()
                let state = reads.value == 1 ? "checking" : "ready"
                return (200, Data(#"{"agents":[{"id":"codex","name":"Example","state":"\#(state)"}]}"#.utf8))
            case "/api/projects":
                return (200, Data(#"{"projects":[{"path":"/made/Book","name":"Book"},{"path":"/made/Lost","missing":true}]}"#.utf8))
            default: return (404, Data())
            }
        }
        defer { StubWorkersURLProtocol.unregister(port: port) }
        let client = APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"), urlSessionConfiguration: config)
        app.setClientForTesting(client)
        app.setConnectedForTesting(true)
        await app.readOverview(client)
        XCTAssertEqual(app.agents.first?.state, .checking)
        await app.readOverview(client)
        XCTAssertEqual(app.suggestedWorker?.agentID, "codex")
        await app.readOverview(client)
        XCTAssertEqual(reads.value, 2)
        XCTAssertEqual(models.value, 1)
        var permissions = 0
        app.onRefreshNotificationPermission = { permissions += 1 }
        Presence(desk: Desk(app: app)).changed(NSWorkspace.didWakeNotification)
        XCTAssertEqual(permissions, 1)
        await app.readOverview(client)
        XCTAssertEqual(models.value, 2)
        app.setOverviewForTesting(models: [], agents: [])
        app.refresh(all: true)
        await app.prepareStart(client)
        XCTAssertEqual(app.suggestedWorker?.agentID, "codex")
        let folder = try await app.shortcutFolder("Book", client: client)
        XCTAssertEqual(folder, "/made/Book")
        let missing = try await app.shortcutFolder("Lost", client: client)
        XCTAssertNil(missing)
    }

    func testHiddenMacWaitsForSessionChangesOnlyAfterSubscription() {
        for working in [true, false] {
            XCTAssertNil(AppModel.nextRead(visible: false, working: working, watching: true, oldPhones: false))
            XCTAssertNotNil(AppModel.nextRead(visible: false, working: working, watching: true, oldPhones: false, checking: true))
            XCTAssertNotNil(AppModel.nextRead(visible: true, working: working, watching: true, oldPhones: false))
            XCTAssertNotNil(AppModel.nextRead(visible: false, working: working, watching: false, oldPhones: false))
            XCTAssertNotNil(AppModel.nextRead(visible: false, working: working, watching: true, oldPhones: true))
        }
    }

    func testEventsSocketDoesNotLoopAfter404() async throws {
        XCTAssertFalse(AppModel.shouldStartEventsSocket(isUnsupported: true, forceRetry: false))
        XCTAssertTrue(AppModel.shouldStartEventsSocket(isUnsupported: true, forceRetry: true))
        XCTAssertTrue(AppModel.shouldStartEventsSocket(isUnsupported: false, forceRetry: false))

        let app = try makeApp()
        let port = 19505
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubWorkersURLProtocol.self]
        let groupRequests = WorkerTestCounter()
        StubWorkersURLProtocol.register(port: port) { request in
            let path = request.url?.path ?? ""
            if path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if path == "/api/workers" {
                return (200, Data(#"{"agents":[{"id":"claude","name":"Claude Code","state":"ready"}],"settings":{"hand_over_auto":false,"suggest_local_when_low":true,"fallback_order":[],"guards":{}}}"#.utf8))
            }
            if path == "/api/groups" {
                groupRequests.increment()
                return (404, Data(#"{"detail":"Not found"}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        let client = APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"), urlSessionConfiguration: config)
        app.setClientForTesting(client)
        app.setConnectedForTesting(true)
        let socket = EventsSocket(client: client)
        await socket.pollOnce()
        XCTAssertTrue(socket.isUnsupported)
        XCTAssertEqual(groupRequests.value, 1)

        app.setEventsSocketForTesting(socket)
        defer {
            app.setEventsSocketForTesting(nil)
            app.setConnectedForTesting(false)
            StubWorkersURLProtocol.unregister(port: port)
        }

        await app.loadWorkers(path: nil, days: 7)
        XCTAssertTrue(app.eventsSocketIsUnsupportedForTesting())
        XCTAssertEqual(groupRequests.value, 1)

        // Explicit race watch is allowed to retry the socket.
        app.watchRace(id: "r1")
        XCTAssertFalse(app.eventsSocketIsUnsupportedForTesting())
        app.stopWatchingRace(id: "r1")
    }
}

private actor AsyncGate {
    private var entered = false
    private var released = false
    private var enterWaiter: CheckedContinuation<Void, Never>?
    private var releaseWaiter: CheckedContinuation<Void, Never>?

    func enter() async {
        entered = true
        enterWaiter?.resume()
        enterWaiter = nil
        if released { return }
        await withCheckedContinuation { continuation in
            releaseWaiter = continuation
        }
    }

    func waitUntilEntered() async {
        if entered { return }
        await withCheckedContinuation { continuation in
            enterWaiter = continuation
        }
    }

    func release() {
        released = true
        releaseWaiter?.resume()
        releaseWaiter = nil
    }
}

private actor FakeMultiRepoHelper: MultiRepoHelper {
    private var projectSnapshot = ProjectReposSnapshot(path: "/proj")
    private var projectError: Error?
    private var changesResponse = MultiRepoChangesResponse()
    private var changesError: Error?
    private var changesQueue: [(AsyncGate, MultiRepoChangesResponse)] = []
    private(set) var recordedIgnoreSpaceFlags: [Bool] = []
    private var checksResponse = MultiRepoChecksResponse()
    private var checksError: Error?
    private var checksQueue: [(AsyncGate, MultiRepoChecksResponse)] = []
    private var commitResponse = MultiRepoCommitResponse()
    private var pushResponse = PushAllResponse()
    private var pullRequestsResponse = MultiRepoPullRequestsResponse()
    private var undoResponse = UndoMergeResponse()
    private var landWork: Work?
    private(set) var updateProjectCallCount = 0
    private(set) var landCallCount = 0

    func setProjectSnapshot(_ value: ProjectReposSnapshot) { projectSnapshot = value }
    func setProjectError(_ error: Error?) { projectError = error }
    func setChangesResponse(_ value: MultiRepoChangesResponse) { changesResponse = value }
    func setChangesError(_ error: Error?) { changesError = error }
    func setChecksResponse(_ value: MultiRepoChecksResponse) { checksResponse = value }
    func setChecksError(_ error: Error?) { checksError = error }
    func setCommitResponse(_ value: MultiRepoCommitResponse) { commitResponse = value }
    func setPushResponse(_ value: PushAllResponse) { pushResponse = value }
    func setPullRequestsResponse(_ value: MultiRepoPullRequestsResponse) { pullRequestsResponse = value }
    func enqueueChanges(gate: AsyncGate, response: MultiRepoChangesResponse) { changesQueue.append((gate, response)) }
    func enqueueChecks(gate: AsyncGate, response: MultiRepoChecksResponse) { checksQueue.append((gate, response)) }

    func fetchProjectRepos(path: String) async throws -> ProjectReposSnapshot {
        if let projectError { throw projectError }
        return projectSnapshot
    }

    func updateProjectRepos(_ choices: [ProjectRepoChoice], path: String) async throws -> ProjectReposSnapshot {
        updateProjectCallCount += 1
        let all = projectSnapshot.repos + projectSnapshot.discoveredRepos
        var seen: Set<String> = []
        let unique = all.filter { seen.insert($0.id).inserted }
        var nextIncluded: [ProjectRepo] = []
        var nextDiscovered: [ProjectRepo] = []
        for repo in unique {
            guard let choice = choices.first(where: { $0.id == repo.id }) else {
                nextDiscovered.append(repo)
                continue
            }
            var copy = repo
            copy.readOnly = choice.readOnly
            copy.target = choice.target
            if choice.included {
                nextIncluded.append(copy)
            } else {
                nextDiscovered.append(copy)
            }
        }
        projectSnapshot.repos = nextIncluded
        projectSnapshot.discoveredRepos = nextDiscovered
        return projectSnapshot
    }

    func fetchMultiRepoChanges(sessionID: String, ignoreSpace: Bool) async throws -> MultiRepoChangesResponse {
        recordedIgnoreSpaceFlags.append(ignoreSpace)
        if !changesQueue.isEmpty {
            let (gate, next) = changesQueue.removeFirst()
            await gate.enter()
            return next
        }
        if let changesError { throw changesError }
        return changesResponse
    }

    func fetchMultiRepoChecks(sessionID: String) async throws -> MultiRepoChecksResponse {
        if !checksQueue.isEmpty {
            let (gate, next) = checksQueue.removeFirst()
            await gate.enter()
            return next
        }
        if let checksError { throw checksError }
        return checksResponse
    }

    func fetchClash(sessionID: String, repo: String?, with other: String?) async throws -> ClashDetail {
        ClashDetail(wholeFiles: [])
    }

    func commitRepos(sessionID: String, _ request: MultiRepoCommitRequest) async throws -> MultiRepoCommitResponse {
        commitResponse
    }

    func pushAll(sessionID: String, _ request: PushAllRequest) async throws -> PushAllResponse {
        pushResponse
    }

    func openPullRequests(sessionID: String, _ request: MultiRepoPullRequestsRequest) async throws -> MultiRepoPullRequestsResponse {
        pullRequestsResponse
    }

    func undoMerge(sessionID: String, _ request: UndoMergeRequest) async throws -> UndoMergeResponse {
        undoResponse
    }

    func landRepos(sessionID: String, _ request: MultiRepoLandRequest) async throws -> Work? {
        landCallCount += 1
        return landWork
    }
}

private actor FakeProjectMergeHelper: MergeQueueHelper, PullRequestHelper {
    private var snapshot = ProjectMergeSnapshot(path: "/repo")
    private var snapshotError: Error?
    private var requestsError: Error?
    private var requestsList = PullRequestListResponse()
    private var issuesError: Error?
    private var issuesList = IssueListResponse()
    private var openRequestError: Error?
    private var openRequestResponse = OpenRequestResponse(sessionID: "s-pr")
    private var mergeAllError: Error?
    private(set) var ruleCallCount = 0

    func setSnapshot(_ value: ProjectMergeSnapshot) { snapshot = value }
    func setSnapshotError(_ error: Error?) { snapshotError = error }
    func setRequestsError(_ error: Error?) { requestsError = error }
    func setRequestsList(_ value: PullRequestListResponse) { requestsList = value }
    func setIssuesError(_ error: Error?) { issuesError = error }
    func setIssuesList(_ value: IssueListResponse) { issuesList = value }
    func setOpenRequestError(_ error: Error?) { openRequestError = error }
    func setOpenRequestResponse(_ value: OpenRequestResponse) { openRequestResponse = value }
    func setMergeAllError(_ error: Error?) { mergeAllError = error }

    func fetchProjectMerge(path: String) async throws -> ProjectMergeSnapshot {
        if let snapshotError { throw snapshotError }
        return snapshot
    }

    func changeProjectMergeRules(_ change: ProjectMergeRulesChange, path: String) async throws -> ProjectMergeSnapshot {
        ruleCallCount += 1
        return snapshot
    }

    func startMergeAll(_ request: MergeAllRequest) async throws -> MergeAllResponse {
        if let mergeAllError { throw mergeAllError }
        return MergeAllResponse(batchID: "b1", queued: request.sessions.map(\.id))
    }

    func cancelMergeAll(path: String, batchID: String) async throws -> CancelMergeResponse {
        CancelMergeResponse(cancelled: [], finishing: [])
    }

    func publishProject(_ request: PublishProjectRequest) async throws -> PublishProjectResponse {
        PublishProjectResponse(url: "https://github.com/sam/\(request.name)", remote: "origin", host: .github, name: request.name, visibility: request.visibility.rawValue)
    }

    func draftGitText(sessionID: String, kind: TextDraft.Kind) async throws -> TextDraft {
        TextDraft(title: "Draft", body: "", source: .local)
    }

    func fetchPullRequest(sessionID: String) async throws -> PullRequestDetail { PullRequestDetail() }

    func performPullRequestAction(sessionID: String, action: PullRequestAction, body: PullRequestActionBody) async throws -> PullRequestDetail {
        PullRequestDetail()
    }

    func fetchProjectRequests(path: String, view: RequestView, page: Int) async throws -> PullRequestListResponse {
        if let requestsError { throw requestsError }
        return requestsList
    }

    func openPullRequestSession(path: String, number: Int, ownCopy: Bool) async throws -> OpenRequestResponse {
        if let openRequestError { throw openRequestError }
        return openRequestResponse
    }

    func fetchProjectIssues(path: String, query: String, state: String, page: Int) async throws -> IssueListResponse {
        if let issuesError { throw issuesError }
        return issuesList
    }

    func createProjectIssue(_ draft: IssueDraft) async throws -> ProjectIssue {
        ProjectIssue(number: 1, title: draft.title)
    }

    func updateProjectIssue(number: Int, _ change: IssueChange) async throws -> ProjectIssue {
        ProjectIssue(number: number, state: change.state ?? "open")
    }
}

private actor FakeWhyLineHelper: WhyLineHelper {
    private var result = WhyLine(file: "", line: 1)
    private var error: Error?

    func setResult(_ value: WhyLine) { result = value }
    func setError(_ value: Error?) { error = value }

    func fetchWhyLine(path: String, file: String, line: Int, sessionID: String?) async throws -> WhyLine {
        if let error { throw error }
        return result
    }
}

private actor FakeToolsHelper: ToolsHelper {
    var snapshot = ToolsSnapshot()
    var serverDetailOverride: ToolServer?
    var skillDetailOverride: ToolSkill?
    var fetchCalls = 0
    var detailCalls = 0
    var detailDelay: Duration = .zero
    var skillDetailDelay: Duration = .zero
    var updateDelay: Duration = .zero
    var fetchError: Error?
    var serverDetailError: Error?
    var webError: Error?
    var webDelay: Duration = .zero
    var secretError: Error?
    var updateServerError: Error?
    var deleteError: Error?
    var updateSkillError: Error?
    var signInResponseOverride: ToolServerSignInResponse?
    var resetCareError: Error?
    var resetCareWork: Work?

    func setSnapshot(_ value: ToolsSnapshot) { snapshot = value }
    func setServerDetail(_ value: ToolServer?) { serverDetailOverride = value }
    func setSkillDetail(_ value: ToolSkill?) { skillDetailOverride = value }
    func setDetailDelay(_ delay: Duration) { detailDelay = delay }
    func setSkillDetailDelay(_ delay: Duration) { skillDetailDelay = delay }
    func setUpdateDelay(_ delay: Duration) { updateDelay = delay }
    func setFetchError(_ error: Error?) { fetchError = error }
    func setServerDetailError(_ error: Error?) { serverDetailError = error }
    func setWebError(_ error: Error?) { webError = error }
    func setWebDelay(_ delay: Duration) { webDelay = delay }
    func setSecretError(_ error: Error?) { secretError = error }
    func setUpdateServerError(_ error: Error?) { updateServerError = error }
    func setDeleteError(_ error: Error?) { deleteError = error }
    func setUpdateSkillError(_ error: Error?) { updateSkillError = error }
    func setSignInResponse(_ value: ToolServerSignInResponse?) { signInResponseOverride = value }
    func setResetCareError(_ error: Error?) { resetCareError = error }
    func setResetCareWork(_ work: Work?) { resetCareWork = work }

    func fetchTools(project: String?) async throws -> ToolsSnapshot {
        fetchCalls += 1
        if let fetchError { throw fetchError }
        return snapshot
    }

    func updateWeb(_ update: ToolsWebUpdate) async throws -> ToolsWeb {
        if webDelay > .zero { try await Task.sleep(for: webDelay) }
        if let webError { throw webError }
        if let enabled = update.enabled { snapshot.web.enabled = enabled }
        if let provider = update.provider { snapshot.web.provider = provider }
        if update.clearCustomURL {
            snapshot.web.customURL = nil
        } else if let url = update.customURL {
            snapshot.web.customURL = url
        }
        if let allowed = update.allowedDomains { snapshot.web.allowedDomains = allowed }
        if let blocked = update.blockedDomains { snapshot.web.blockedDomains = blocked }
        return snapshot.web
    }

    func updateWebSecret(_ request: WebSecretRequest) async throws -> WebSecretResponse {
        if let secretError { throw secretError }
        snapshot.web.hasSecret = request.clear != true && request.key?.isEmpty == false
        return WebSecretResponse(hasSecret: snapshot.web.hasSecret)
    }

    func fetchToolServer(id: String) async throws -> ToolServer {
        detailCalls += 1
        if detailDelay > .zero { try await Task.sleep(for: detailDelay) }
        if let serverDetailError { throw serverDetailError }
        if let serverDetailOverride, serverDetailOverride.id == id { return serverDetailOverride }
        guard let match = snapshot.servers.first(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        return match
    }

    func createToolServer(_ server: ToolServerCreate) async throws -> ToolServer {
        let created = ToolServer(
            id: "srv_new",
            name: server.name,
            transport: server.transport,
            url: server.url,
            command: server.command,
            args: server.args ?? [],
            envKeys: server.envKeys ?? [],
            headerName: server.headerName,
            authKind: server.authKind ?? .none,
            scope: server.scope ?? .global,
            projects: server.projects ?? [],
            timeoutSeconds: server.timeoutSeconds ?? 30
        )
        snapshot.servers.append(created)
        return created
    }

    func updateToolServer(id: String, _ update: ToolServerUpdate) async throws -> ToolServer {
        if updateDelay > .zero { try await Task.sleep(for: updateDelay) }
        if let updateServerError { throw updateServerError }
        guard let index = snapshot.servers.firstIndex(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        if let enabled = update.enabled { snapshot.servers[index].enabled = enabled }
        if let policies = update.toolPolicies {
            for idx in snapshot.servers[index].tools.indices {
                if let policy = policies[snapshot.servers[index].tools[idx].name] {
                    snapshot.servers[index].tools[idx].mode = policy.mode
                }
            }
        }
        return snapshot.servers[index]
    }

    func deleteToolServer(id: String) async throws -> DeleteToolServerResponse {
        if let deleteError { throw deleteError }
        snapshot.servers.removeAll { $0.id == id }
        return DeleteToolServerResponse(deleted: true)
    }

    func stopToolServer(id: String) async throws -> ToolServer {
        guard let index = snapshot.servers.firstIndex(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        snapshot.servers[index].enabled = false
        snapshot.servers[index].state = .stopped
        return snapshot.servers[index]
    }

    func retryToolServer(id: String) async throws -> ToolServer {
        guard let index = snapshot.servers.firstIndex(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        snapshot.servers[index].state = .ready
        snapshot.servers[index].lastError = nil
        return snapshot.servers[index]
    }

    func saveToolServerSecret(id: String, _ request: ToolServerSecretRequest) async throws -> ToolServerSecretResponse {
        if let secretError { throw secretError }
        guard let index = snapshot.servers.firstIndex(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        if let env = request.env {
            for key in env.keys.sorted() where !key.isEmpty && !snapshot.servers[index].envKeys.contains(key) {
                snapshot.servers[index].envKeys.append(key)
            }
            if snapshot.servers[index].authKind == .none {
                snapshot.servers[index].authKind = .env
            }
        } else if let header = request.header?.trimmingCharacters(in: .whitespacesAndNewlines), !header.isEmpty {
            if snapshot.servers[index].headerName == nil {
                snapshot.servers[index].headerName = header
            }
            if snapshot.servers[index].authKind == .none {
                snapshot.servers[index].authKind = .header
            }
        }
        snapshot.servers[index].hasSecret = true
        if snapshot.servers[index].state == .ready || snapshot.servers[index].state == .tooManyTools {
            snapshot.servers[index].state = snapshot.servers[index].enabled ? .stopped : .off
        }
        return ToolServerSecretResponse(
            hasSecret: true,
            secretNames: request.env.map { $0.keys.sorted() } ?? (request.header.map { [$0] } ?? [])
        )
    }

    func signInToolServer(id: String) async throws -> ToolServerSignInResponse {
        if let signInResponseOverride { return signInResponseOverride }
        guard let match = snapshot.servers.first(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        return ToolServerSignInResponse(server: match, signIn: nil)
    }

    func cancelToolServerSignIn(id: String) async throws -> ToolServer {
        guard let match = snapshot.servers.first(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown server")
        }
        return match
    }

    func fetchToolSkill(id: String) async throws -> ToolSkill {
        if skillDetailDelay > .zero { try await Task.sleep(for: skillDetailDelay) }
        if let skillDetailOverride, skillDetailOverride.id == id { return skillDetailOverride }
        guard let match = snapshot.skills.first(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown skill")
        }
        return match
    }

    func updateToolSkill(id: String, _ update: ToolSkillUpdate) async throws -> ToolSkill {
        if let updateSkillError { throw updateSkillError }
        guard let index = snapshot.skills.firstIndex(where: { $0.id == id }) else {
            throw APIError.serverError(statusCode: 404, message: "Unknown skill")
        }
        if let enabled = update.enabled { snapshot.skills[index].enabled = enabled }
        if let hidden = update.isHidden { snapshot.skills[index].isHidden = hidden }
        if let scope = update.scope { snapshot.skills[index].scope = scope }
        if let projects = update.projects { snapshot.skills[index].projects = projects }
        return snapshot.skills[index]
    }

    func addSkillFolder(path: String) async throws -> SkillFolderResponse {
        snapshot.skillFolders.append(SkillFolder(path: path, kind: .added))
        return SkillFolderResponse(looking: false)
    }

    func removeSkillFolder(path: String) async throws -> SkillFolderResponse {
        snapshot.skillFolders.removeAll { $0.path == path }
        return SkillFolderResponse(looking: false)
    }

    func revealToolSkill(id: String) async throws {}

    func resetCare(sessionID: String) async throws -> Work? {
        if let resetCareError { throw resetCareError }
        return resetCareWork
    }
}

private actor FakeProjectTerminalHelper: TerminalHelper {
    private var actionsResponse = ProjectActionsResponse(source: .suggested, actions: [])
    private var actionsError: Error?
    private var spaceResponse = ProjectSpace()
    private var spaceError: Error?
    private var addError: Error?
    private var runError: Error?
    private var runResponse = ProjectActionRunResponse()
    private var holdSpace = false
    private var spaceWaiter: CheckedContinuation<Void, Never>?
    private var holdRun = false
    private var runWaiter: CheckedContinuation<Void, Never>?
    private(set) var spaceFetchCount = 0
    private(set) var recordedRuns: [ProjectActionRunRequest] = []
    private(set) var recordedClears: [ProjectSpaceClearRequest] = []

    func setActions(_ response: ProjectActionsResponse) { actionsResponse = response }
    func setActionsError(_ error: Error?) { actionsError = error }
    func setSpace(_ response: ProjectSpace) { spaceResponse = response }
    func setSpaceError(_ error: Error?) { spaceError = error }
    func setAddError(_ error: Error?) { addError = error }
    func setRunError(_ error: Error?) { runError = error }
    func setRunResponse(_ response: ProjectActionRunResponse) { runResponse = response }
    func setHoldSpace(_ hold: Bool) { holdSpace = hold }
    func setHoldRun(_ hold: Bool) { holdRun = hold }

    func releaseSpace() {
        holdSpace = false
        spaceWaiter?.resume()
        spaceWaiter = nil
    }

    func releaseRun() {
        holdRun = false
        runWaiter?.resume()
        runWaiter = nil
    }

    func fetchTerminals(sessionID: String) async throws -> [TerminalTab] { [] }
    func createTerminal(_ request: TerminalCreateRequest) async throws -> TerminalTab { TerminalTab(id: "t1") }
    func fetchTerminalLog(id: String, tailBytes: Int) async throws -> TerminalLogResponse { TerminalLogResponse() }
    func makeTerminalExcerpt(id: String, request: TerminalExcerptRequest) async throws -> String { "" }
    func closeTerminal(id: String, keepLog: Bool) async throws {}
    func fetchProjectEnvDefaults(path: String) async throws -> ProjectEnvDefaults { ProjectEnvDefaults() }
    func fetchSessionSetup(sessionID: String) async throws -> SetupStatus { SetupStatus() }
    func retrySessionSetup(sessionID: String, trustHashes: [String]?) async throws -> SetupStatus { SetupStatus() }

    func fetchProjectActions(path: String) async throws -> ProjectActionsResponse {
        if let actionsError { throw actionsError }
        return actionsResponse
    }

    func addProjectAction(_ request: ProjectActionCreateRequest) async throws -> ProjectAction {
        if let addError { throw addError }
        return ProjectAction(id: request.name.lowercased(), name: request.name, command: request.command, trusted: false)
    }

    func runProjectAction(id: String, _ request: ProjectActionRunRequest) async throws -> ProjectActionRunResponse {
        recordedRuns.append(request)
        if holdRun {
            await withCheckedContinuation { continuation in
                runWaiter = continuation
            }
        }
        if let runError { throw runError }
        return runResponse
    }

    func fetchProjectSpace(path: String) async throws -> ProjectSpace {
        spaceFetchCount += 1
        if holdSpace {
            await withCheckedContinuation { continuation in
                spaceWaiter = continuation
            }
        }
        if let spaceError { throw spaceError }
        return spaceResponse
    }

    func clearProjectSpace(_ request: ProjectSpaceClearRequest) async throws -> ProjectSpaceClearResponse {
        recordedClears.append(request)
        return ProjectSpaceClearResponse(freedBytes: 1_500_000_000, cleared: request.folders, skipped: [], line: "Cleared 1.5 GB")
    }
}

private actor FakeProjectStopHelper: ProjectHelper {
    private var stopAnswers: [StoppedProgram] = []
    private var holdStop = false
    private var stopWaiter: CheckedContinuation<Void, Never>?
    private(set) var stopCallCount = 0

    func setStopAnswers(_ answers: [StoppedProgram]) {
        stopAnswers = answers
    }

    func setHoldStop(_ hold: Bool) { holdStop = hold }

    func releaseStop() {
        holdStop = false
        stopWaiter?.resume()
        stopWaiter = nil
    }

    func fetchProjects() async throws -> [ProjectRow] { [] }
    func fetchProject(path: String) async throws -> ProjectPicture { ProjectPicture(path: path) }
    func changeProject(_ change: ProjectChange, path: String) async throws -> ProjectPicture { ProjectPicture(path: path) }
    func fetchPiece(_ id: String, project path: String) async throws -> WorkPiece { fatalError("unused") }
    func setChecksByItself(_ isOn: Bool, project path: String) async throws {}
    func initProjectGit(path: String) async throws -> ProjectPicture { ProjectPicture(path: path) }
    func fetchRunning() async throws -> [ProjectProgram] { [] }
    func stopProgram(pid: Int, startedAt: String, force: Bool) async throws -> StoppedProgram {
        stopCallCount += 1
        if holdStop {
            await withCheckedContinuation { continuation in
                stopWaiter = continuation
            }
        }
        return stopAnswers.isEmpty ? StoppedProgram(hasEnded: true, line: "Stopped") : stopAnswers.removeFirst()
    }
    func fetchCheckpoints(path: String) async throws -> [ProjectCheckpoint] { [] }
    func saveCheckpoint(label: String?, path: String) async throws -> ProjectCheckpoint { fatalError("unused") }
    func previewCheckpoint(id: String, files: [String]?, path: String) async throws -> ProjectCheckpointPreview { ProjectCheckpointPreview() }
    func restoreCheckpoint(id: String, files: [String]?, isUndo: Bool, path: String) async throws -> ProjectCheckpointRestore { ProjectCheckpointRestore() }
    func carryOut(_ step: Work.Action, sessionID: String, shown work: Work?, message: String?) async throws -> Work? { nil }
    func cleanUpSession(id: String) async throws -> Work? { nil }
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

private final class WorkerTestFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var raw = false

    var value: Bool {
        get { lock.withLock { raw } }
        set { lock.withLock { raw = newValue } }
    }
}

private final class WorkerTestCounter: @unchecked Sendable {
    private let lock = NSLock()
    private var raw = 0

    var value: Int { lock.withLock { raw } }

    func increment() {
        lock.withLock { raw += 1 }
    }
}

private final class WorkerTestLatch: @unchecked Sendable {
    private let semaphore = DispatchSemaphore(value: 0)

    func signal() {
        semaphore.signal()
    }

    func wait(timeout: TimeInterval) {
        _ = semaphore.wait(timeout: .now() + timeout)
    }
}

private final class StubWorkersURLProtocol: URLProtocol {
    typealias Handler = @Sendable (URLRequest) -> (Int, Data)

    private static let lock = NSLock()
    private static var handlers: [Int: Handler] = [:]

    static func register(port: Int, handler: @escaping Handler) {
        lock.withLock { handlers[port] = handler }
    }

    static func unregister(port: Int) {
        lock.withLock { handlers.removeValue(forKey: port) }
    }

    override class func canInit(with request: URLRequest) -> Bool {
        guard let port = request.url?.port else { return false }
        return lock.withLock { handlers[port] != nil }
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let port = request.url?.port,
              let handler = Self.lock.withLock({ Self.handlers[port] }) else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        let (status, data) = handler(request)
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: status,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
