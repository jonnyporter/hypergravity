import AppKit
import SwiftUI
import XCTest

/// Tests for `SearchPanel` routing, return/IME guards, reconnect recovery, and `WindowModel.targetMessageID`.
@MainActor
final class SearchWindowTests: XCTestCase {
    private actor MutableSearchHelper: SessionSearchHelper {
        private var handler: @Sendable (String) throws -> SessionSearchResponse

        init(handler: @escaping @Sendable (String) throws -> SessionSearchResponse) {
            self.handler = handler
        }

        func setHandler(_ handler: @escaping @Sendable (String) throws -> SessionSearchResponse) {
            self.handler = handler
        }

        func searchSessions(
            query: String,
            project: String?,
            includeArchived: Bool,
            limit: Int
        ) async throws -> SessionSearchResponse {
            try handler(query)
        }
    }

    @MainActor
    private final class FakeSearchRouter: SearchWindowRouter {
        let main: WindowModel
        var separateWindows: [String: WindowModel] = [:]
        var showed: [String] = []
        var openedAlone: [String] = []

        init(main: WindowModel) {
            self.main = main
        }

        func show(_ id: String) {
            showed.append(id)
            if separateWindows[id] == nil {
                main.show(id)
            }
        }

        func openAlone(_ id: String) {
            openedAlone.append(id)
            if separateWindows[id] == nil {
                separateWindows[id] = WindowModel(session: id)
            }
            if main.sessionID == id {
                main.startNew()
            }
        }

        func model(_ kind: Desk.Kind) -> WindowModel? {
            switch kind {
            case .main:
                return main
            case let .session(id):
                return separateWindows[id]
            default:
                return nil
            }
        }
    }

    private func makeDesk() throws -> (Desk, AppModel, UserDefaults, String) {
        let name = "hypergravity.search.tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper: keeper))
        let desk = Desk(app: app)
        return (desk, app, defaults, name)
    }

    private func session(
        _ id: String,
        title: String? = nil,
        updated: String = "2026-12-25T12:00:00Z",
        archivedAt: String? = nil,
        laterUntil: String? = nil,
        workState: String? = nil
    ) -> SessionSummary {
        var json: [String: Any] = [
            "id": id,
            "title": title ?? id,
            "workspace_path": "/Users/someone/work/harbor-api",
            "model_id": "coder-30b",
            "reasoning_effort": "medium",
            "agent_mode": "agent",
            "sandbox_policy": "workspace",
            "context_length": 32768,
            "auto_approve": false,
            "plan_steps": [],
            "created_at": updated,
            "updated_at": updated,
            "message_count": 1,
            "has_pending_approval": false,
            "has_pending_question": false,
            "is_active": false,
            "active_state": "idle",
        ]
        if let archivedAt { json["archived_at"] = archivedAt }
        if let laterUntil { json["later_until"] = laterUntil }
        if let workState {
            json["work"] = ["state": workState, "why": "checked", "line": "Status line"]
        }
        let data = try! JSONSerialization.data(withJSONObject: json)
        return try! JSONDecoder().decode(SessionSummary.self, from: data)
    }

    // MARK: - targetMessageID across same and separate windows

    func testWindowModelSetsAndClearsTargetMessageInSameWindow() {
        let window = WindowModel()
        window.isSearching = true
        window.show("s1", messageID: "m-10")
        XCTAssertEqual(window.sessionID, "s1")
        XCTAssertEqual(window.targetMessageID, "m-10")
        XCTAssertFalse(window.isSearching)
        let firstNonce = window.targetMessageNonce

        window.show("s1", messageID: "m-20")
        XCTAssertEqual(window.targetMessageID, "m-20")
        XCTAssertGreaterThan(window.targetMessageNonce, firstNonce)
        let secondNonce = window.targetMessageNonce

        window.show("s1", messageID: "m-20")
        XCTAssertEqual(window.targetMessageID, "m-20")
        XCTAssertGreaterThan(window.targetMessageNonce, secondNonce)
        let thirdNonce = window.targetMessageNonce

        window.clearTargetMessage(ifMatching: "m-20", nonce: secondNonce)
        XCTAssertEqual(window.targetMessageID, "m-20")
        window.clearTargetMessage(ifMatching: "m-99", nonce: thirdNonce)
        XCTAssertEqual(window.targetMessageID, "m-20")
        window.clearTargetMessage(ifMatching: "m-20", nonce: thirdNonce)
        XCTAssertNil(window.targetMessageID)

        window.setTargetMessage("m-30")
        window.show("s2")
        XCTAssertNil(window.targetMessageID)

        window.setTargetMessage("m-31")
        window.showProject("/Users/someone/work/harbor-api")
        XCTAssertNil(window.targetMessageID)

        window.setTargetMessage("m-32")
        window.startNew()
        XCTAssertNil(window.targetMessageID)

        window.setTargetMessage("m-33")
        window.showMac()
        XCTAssertNil(window.targetMessageID)

        window.setTargetMessage("  ")
        XCTAssertNil(window.targetMessageID)
    }

    func testWindowModelSetsAndClearsTargetMessageAcrossSeparateWindows() throws {
        let (_, app, defaults, name) = try makeDesk()
        defer { defaults.removePersistentDomain(forName: name) }

        let active = session("s1", title: "Rate limits", workState: "ready")
        let archived = session("s2", title: "Old limits", archivedAt: "2026-12-20T12:00:00Z", workState: "done")
        app.take([active], PendingWork(), archivedCount: 1)

        let main = WindowModel()
        let router = FakeSearchRouter(main: main)
        main.show("s1", messageID: "m-main")

        // Single-session window ignores targets for a different session.
        let single = WindowModel(session: "s1")
        single.show("s1", messageID: "m-alone")
        single.show("s2", messageID: "m-wrong")
        XCTAssertEqual(single.sessionID, "s1")
        XCTAssertEqual(single.targetMessageID, "m-alone")
        single.clearTargetMessage()
        XCTAssertNil(single.targetMessageID)
        XCTAssertEqual(main.targetMessageID, "m-main")

        // Plain Return routes through SearchPanel.openSession's default main lookup and caches archived hits.
        SearchPanel.openSession(archived, messageID: "m-42", isAlone: false, from: main, app: app, router: router)
        XCTAssertEqual(router.showed, ["s2"])
        XCTAssertTrue(router.openedAlone.isEmpty)
        XCTAssertEqual(main.sessionID, "s2")
        XCTAssertEqual(main.targetMessageID, "m-42")
        XCTAssertEqual(app.session("s2")?.id, "s2")
        XCTAssertTrue(app.openableSessionIDs.contains("s2"))

        // Opening the same session alone sets targetMessageID on the separate window and clears main.
        main.show("s1", messageID: "m-stale")
        SearchPanel.openSession(active, messageID: "m-77", isAlone: true, from: main, app: app, router: router)
        XCTAssertEqual(router.openedAlone, ["s1"])
        XCTAssertEqual(router.separateWindows["s1"]?.targetMessageID, "m-77")
        XCTAssertNil(main.targetMessageID)

        // Plain Return for a session already open in a separate window targets that window, not main.
        main.show("s2", messageID: "m-keep-main")
        SearchPanel.openSession(active, messageID: "m-88", isAlone: false, from: main, app: app, router: router)
        XCTAssertEqual(router.separateWindows["s1"]?.targetMessageID, "m-88")
        XCTAssertEqual(main.targetMessageID, "m-keep-main")
    }

    // MARK: - Command-Return, Shift/Option/Control-Return, and IME guards

    func testCommandReturnOpensAloneWithoutSendingDraftsAndIgnoresOtherChords() throws {
        XCTAssertEqual(SearchPanel.returnAction(modifiers: [.command]), .alone)
        XCTAssertEqual(SearchPanel.returnAction(modifiers: []), .main)
        XCTAssertEqual(SearchPanel.returnAction(modifiers: [], hasMarkedText: true), .ignore)
        XCTAssertEqual(SearchPanel.returnAction(modifiers: [.command], hasMarkedText: true), .alone)
        XCTAssertEqual(SearchPanel.returnAction(modifiers: [.shift]), .ignore)
        XCTAssertEqual(SearchPanel.returnAction(modifiers: [.option]), .ignore)
        XCTAssertEqual(SearchPanel.returnAction(modifiers: [.control]), .ignore)
        XCTAssertTrue(SearchPanel.shouldHandleSubmit(eventModifiers: []))
        XCTAssertFalse(SearchPanel.shouldHandleSubmit(eventModifiers: [.shift]))
        XCTAssertFalse(SearchPanel.shouldHandleSubmit(eventModifiers: [.option]))
        XCTAssertFalse(SearchPanel.shouldHandleSubmit(eventModifiers: [.control]))

        let (desk, app, defaults, name) = try makeDesk()
        defer { defaults.removePersistentDomain(forName: name) }

        app.setClientForTesting(APIClient(config: ConnectionConfig(
            macName: "Test",
            lanURL: "http://127.0.0.1:8765",
            token: "test-token"
        )))
        let active = session("s1", title: "Rate limits", workState: "working")
        app.take([active], PendingWork(), archivedCount: 0)

        let main = WindowModel()
        let router = FakeSearchRouter(main: main)
        main.show("s1")
        main.new.text = "Unsent new session draft"
        let conversation = try XCTUnwrap(app.conversation("s1"))
        conversation.draft = "Do not send this draft"
        main.isSearching = true
        desk.setCurrentForTesting(main)

        XCTAssertFalse(desk.can(.steerNow))
        XCTAssertFalse(desk.can(.send))

        // IME confirmation and modified non-Command returns leave search open and open nothing.
        XCTAssertEqual(
            SearchPanel.handleSessionReturn(
                modifiers: [],
                hasMarkedText: true,
                session: active,
                messageID: "m-5",
                from: main,
                app: app,
                router: router
            ),
            .ignored
        )
        XCTAssertEqual(
            SearchPanel.handleSessionReturn(
                modifiers: [.shift],
                hasMarkedText: false,
                session: active,
                messageID: "m-5",
                from: main,
                app: app,
                router: router
            ),
            .ignored
        )
        XCTAssertTrue(main.isSearching)
        XCTAssertTrue(router.openedAlone.isEmpty)
        XCTAssertTrue(router.showed.isEmpty)

        // Command-Return opens alone without sending drafts.
        let result = SearchPanel.handleSessionReturn(
            modifiers: [.command],
            hasMarkedText: false,
            session: active,
            messageID: "m-5",
            from: main,
            app: app,
            router: router
        )
        XCTAssertEqual(result, .handled)
        XCTAssertTrue(router.showed.isEmpty)
        XCTAssertEqual(router.openedAlone, ["s1"])
        XCTAssertFalse(main.isSearching)
        XCTAssertEqual(router.separateWindows["s1"]?.targetMessageID, "m-5")
        XCTAssertEqual(conversation.draft, "Do not send this draft")
        XCTAssertTrue(conversation.socket.messages.isEmpty)
        XCTAssertEqual(main.new.text, "Unsent new session draft")
    }

    // MARK: - Snippets, Archived labels, 404 fallback, and reconnect recovery

    func testSnippetFormattingArchivedLabelAndSourceSessions() {
        let active = session("s1", title: "Rate limits")
        let staleCached = session("s1", title: "Stale rate limits")
        let later = session("s2", title: "Snoozed work", laterUntil: "needs_you")
        let archived = session("s3", title: "Old draft", archivedAt: "2026-12-20T12:00:00Z")
        let cachedArchived = session("s4", title: "Cached draft", archivedAt: "2026-12-21T12:00:00Z")

        let combined = SearchPanel.sourceSessions(
            active: [active],
            later: [later, active],
            archived: [archived, later],
            cached: [staleCached, cachedArchived]
        )
        XCTAssertEqual(combined.map(\.id), ["s1", "s2", "s3", "s4"])
        XCTAssertEqual(combined.first?.title, "Rate limits")

        let localHit = SessionSearchHit(session: active, match: nil, isRemote: false)
        XCTAssertNil(SearchPanel.snippet(for: localHit))
        XCTAssertNil(SearchPanel.archivedLabel(for: localHit))

        let verbatimTitle = SessionSearchHit(
            session: active,
            match: SessionSearchMatch(field: .title, text: "Rate limits", at: [0, 4]),
            isRemote: true
        )
        XCTAssertNil(SearchPanel.snippet(for: verbatimTitle))

        let blankMatch = SessionSearchHit(
            session: active,
            match: SessionSearchMatch(field: .message, text: "   ", at: [0, 1], messageID: "m-1"),
            isRemote: true
        )
        XCTAssertNil(SearchPanel.snippet(for: blankMatch))

        let branchHit = SessionSearchHit(
            session: active,
            match: SessionSearchMatch(field: .branch, text: "hyg/rate-limits", at: [4, 4]),
            isRemote: true
        )
        let branchSnippet = SearchPanel.snippet(for: branchHit)
        XCTAssertEqual(branchSnippet?.label, "Branch")
        XCTAssertEqual(branchSnippet?.isMono, true)
        XCTAssertEqual(branchSnippet?.text, "hyg/rate-limits")

        let emojiHit = SessionSearchHit(
            session: archived,
            match: SessionSearchMatch(field: .message, text: "a😀b", at: [2, 99], messageID: "m-9"),
            isRemote: true
        )
        XCTAssertEqual(SearchPanel.archivedLabel(for: emojiHit), Copy.List.archived)
        let emojiSnippet = SearchPanel.snippet(for: emojiHit)
        XCTAssertNotNil(emojiSnippet)
        if let emojiSnippet {
            let highlighted = SearchPanel.highlightedSnippet(emojiSnippet)
            XCTAssertEqual(String(highlighted.characters), "a😀b")
        }
    }

    func testMissingSearchRouteFallsBackAndRecoversOnReconnectWithReusedHelper() async {
        let active = session("s1", title: "Rate limits")
        let later = session("s2", title: "Rate snooze", laterUntil: "needs_you")
        let archived = session("s3", title: "Rate archived", archivedAt: "2026-12-20T12:00:00Z")
        let other = session("s4", title: "Importer")
        let sources = SearchPanel.sourceSessions(active: [active, other], later: [later], archived: [archived])

        let helper = MutableSearchHelper { _ in
            throw APIError.serverError(statusCode: 404, message: "Session not found")
        }
        let search = SessionSearch(helper: helper, debounceDelay: .zero)
        search.search("rate", in: sources, immediate: true)

        let deadline = ContinuousClock.now + .seconds(2)
        while ContinuousClock.now < deadline && (search.isSearching || !search.isLocalOnly) {
            try? await Task.sleep(for: .milliseconds(5))
        }

        XCTAssertTrue(search.isLocalOnly)
        XCTAssertNil(search.error)
        XCTAssertEqual(search.notice, Copy.List.searchLocalOnly)
        XCTAssertEqual(search.results.map(\.id), ["s1", "s2", "s3"])
        XCTAssertTrue(search.results.allSatisfy { !$0.isRemote && $0.match == nil })
        XCTAssertEqual(SearchPanel.placeholder(isLocalOnly: true, supportsProjects: true), Copy.Project.searchPlaceholder)
        XCTAssertEqual(SearchPanel.placeholder(isLocalOnly: true, supportsProjects: false), "Search sessions")
        XCTAssertEqual(SearchPanel.placeholder(isLocalOnly: false, supportsProjects: true), Copy.List.searchPlaceholder)
        XCTAssertNil(SearchPanel.emptyText(hasQuery: false, hasNoItemsAtAll: false, isSearching: false, hasError: false, hasUnloadedArchived: true))
        XCTAssertEqual(SearchPanel.emptyText(hasQuery: true, hasNoItemsAtAll: false, isSearching: false, hasError: false, hasUnloadedArchived: true), Copy.List.searchNoMatch)
        XCTAssertNil(SearchPanel.emptyText(hasNoItemsAtAll: false, isSearching: true, hasError: false))
        XCTAssertNil(SearchPanel.emptyText(hasNoItemsAtAll: false, isSearching: false, hasError: true))
        XCTAssertEqual(SearchPanel.emptyText(hasNoItemsAtAll: true, isSearching: false, hasError: false), Copy.List.searchEmpty)

        // Reconnecting with the exact same helper instance clears local-only fallback and retries live search.
        let remoteHit = SessionSearchHit(
            session: other,
            match: SessionSearchMatch(field: .message, text: "adjusted rate limit", at: [9, 4], messageID: "m-12"),
            isRemote: true
        )
        await helper.setHandler { _ in
            SessionSearchResponse(results: [remoteHit], hasMore: false, isIndexing: false)
        }
        SearchPanel.handleReconnect(search: search, client: helper, query: "rate", sessions: sources)

        let reconnectDeadline = ContinuousClock.now + .seconds(2)
        while ContinuousClock.now < reconnectDeadline && (search.isSearching || search.isLocalOnly) {
            try? await Task.sleep(for: .milliseconds(5))
        }

        XCTAssertFalse(search.isLocalOnly)
        XCTAssertNil(search.notice)
        XCTAssertEqual(search.results.first?.id, "s4")
        XCTAssertEqual(search.results.first?.isRemote, true)
        XCTAssertEqual(search.results.first?.messageID, "m-12")
    }

    // MARK: - Transcript jump rules and real Transcript.items fixtures

    func testTranscriptItemIndexUsesRealTranscriptItemsIncludingStepsThoughtsAndRemarks() {
        let user = ChatMessage(id: "u1", sessionID: "s1", role: .user, content: "Check router")
        let firstTool = ToolCallItem(id: "t1", name: "run_command", argumentsJSON: "{}", status: .completed)
        let first = ChatMessage(id: "a_first", sessionID: "s1", role: .assistant, content: "", toolCalls: [firstTool])
        let secondTool = ToolCallItem(id: "t2", name: "run_command", argumentsJSON: "{}", status: .completed)
        let stepMsg = ChatMessage(id: "a_step", sessionID: "s1", role: .assistant, content: "", toolCalls: [secondTool])
        let thoughtMsg = ChatMessage(
            id: "a_thought",
            sessionID: "s1",
            role: .assistant,
            content: "",
            reasoningContent: "Looking closely at retry bounds."
        )
        let pendingTool = ToolCallItem(id: "t_pending", name: "run_command", argumentsJSON: "{}", status: .pendingApproval, approvalID: "ap1")
        let remarkMsg = ChatMessage(
            id: "a_remark",
            sessionID: "s1",
            role: .assistant,
            content: "Checking one more detail.",
            toolCalls: [pendingTool]
        )
        let prose = ChatMessage(id: "a_prose", sessionID: "s1", role: .assistant, content: "Done checking.")
        let messages = [user, first, stepMsg, thoughtMsg, remarkMsg, prose]

        let items = Transcript.items(
            from: messages,
            state: .idle,
            isPending: { tool, _ in tool.id == "t_pending" }
        )
        // [0] u1, [1] ACTIVITY_a_first (holds a_first, STEP_a_step_t2, THOUGHT_a_thought, folded a_remark), [2] a_prose
        XCTAssertEqual(items.count, 3)
        XCTAssertEqual(items[1].id, "ACTIVITY_a_first")

        XCTAssertEqual(ConversationView.transcriptItemIndex(for: "u1", in: items, messages: messages), 0)
        XCTAssertEqual(ConversationView.transcriptItemIndex(for: "a_first", in: items, messages: messages), 1)
        XCTAssertEqual(ConversationView.transcriptItemIndex(for: "a_step", in: items, messages: messages), 1)
        XCTAssertEqual(ConversationView.transcriptItemIndex(for: "a_thought", in: items, messages: messages), 1)
        XCTAssertEqual(ConversationView.transcriptItemIndex(for: "a_remark", in: items, messages: messages), 1)
        XCTAssertEqual(ConversationView.transcriptItemIndex(for: "a_prose", in: items, messages: messages), 2)
        XCTAssertNil(ConversationView.transcriptItemIndex(for: "missing", in: items, messages: messages))

        // Older activities beyond the default 7 visible steps expand when targeted.
        let manySteps = (0..<10).map { TranscriptStep(id: "STEP_m\($0)_t\($0)") }
        let longActivity = TranscriptActivity(id: "ACTIVITY_long", steps: manySteps)
        XCTAssertEqual(ConversationView.visibleStepCount(for: longActivity, expandedActivityIDs: []), 7)
        XCTAssertEqual(ConversationView.visibleStepCount(for: longActivity, expandedActivityIDs: ["ACTIVITY_long"]), 10)

        var transcriptWindow = TranscriptWindow()
        let end = PageEnd()
        transcriptWindow.changed(count: 120, isAtEnd: true)
        XCTAssertEqual(transcriptWindow.hidden(of: 120), 60)
        end.pauseFollowing()
        transcriptWindow.reveal(index: 5, of: 120)
        XCTAssertFalse(end.isFollowing)
        XCTAssertEqual(transcriptWindow.hidden(of: 120), 5)
    }

    func testJumpGuardRulesForMissingTargetsSteersAndTailItems() {
        // Only pause following when jumping above the newest item.
        XCTAssertTrue(ConversationView.shouldPauseFollowing(forTargetIndex: 0, itemCount: 10))
        XCTAssertTrue(ConversationView.shouldPauseFollowing(forTargetIndex: 8, itemCount: 10))
        XCTAssertFalse(ConversationView.shouldPauseFollowing(forTargetIndex: 9, itemCount: 10))
        XCTAssertFalse(ConversationView.shouldPauseFollowing(forTargetIndex: 0, itemCount: 0))

        // Guard initial history loads while a jump is pending or following is paused.
        XCTAssertFalse(ConversationView.shouldJumpToEndOnMessagesChange(
            targetMessageID: "m-5",
            isFollowing: true,
            oldCount: 0,
            newCount: 10,
            lastRole: .user
        ))
        XCTAssertFalse(ConversationView.shouldJumpToEndOnMessagesChange(
            targetMessageID: nil,
            isFollowing: false,
            oldCount: 0,
            newCount: 10,
            lastRole: .user
        ))
        XCTAssertTrue(ConversationView.shouldJumpToEndOnMessagesChange(
            targetMessageID: nil,
            isFollowing: true,
            oldCount: 0,
            newCount: 1,
            lastRole: .user
        ))
        XCTAssertFalse(ConversationView.shouldJumpToEndOnQueuedSteersChange(
            targetMessageID: "m-5",
            isFollowing: true,
            oldCount: 0,
            newCount: 1
        ))
        XCTAssertFalse(ConversationView.shouldJumpToEndOnQueuedSteersChange(
            targetMessageID: nil,
            isFollowing: false,
            oldCount: 0,
            newCount: 1
        ))
        XCTAssertFalse(ConversationView.shouldJumpToEndOnQueuedSteersChange(
            targetMessageID: "m-5",
            isFollowing: false,
            oldCount: 1,
            newCount: 2
        ))
        XCTAssertTrue(ConversationView.shouldJumpToEndOnQueuedSteersChange(
            targetMessageID: nil,
            isFollowing: false,
            oldCount: 1,
            newCount: 2
        ))

        // Stale hasHistory triggers one fresh refresh before clearing a missing target.
        XCTAssertEqual(
            ConversationView.missingTargetAction(
                connectionState: .disconnected,
                needsManualRetry: false,
                isLoadingHistory: false,
                hasHistory: true,
                hasAttemptedRefresh: false,
                hasConnectionError: false
            ),
            .wait
        )
        XCTAssertEqual(
            ConversationView.missingTargetAction(
                connectionState: .connecting,
                needsManualRetry: false,
                isLoadingHistory: false,
                hasHistory: true,
                hasAttemptedRefresh: false,
                hasConnectionError: false
            ),
            .refresh
        )
        XCTAssertEqual(
            ConversationView.missingTargetAction(
                connectionState: .connected,
                needsManualRetry: false,
                isLoadingHistory: true,
                hasHistory: true,
                hasAttemptedRefresh: false,
                hasConnectionError: false
            ),
            .wait
        )
        XCTAssertEqual(
            ConversationView.missingTargetAction(
                connectionState: .connected,
                needsManualRetry: false,
                isLoadingHistory: false,
                hasHistory: true,
                hasAttemptedRefresh: true,
                hasConnectionError: true
            ),
            .wait
        )
        XCTAssertEqual(
            ConversationView.missingTargetAction(
                connectionState: .connected,
                needsManualRetry: false,
                isLoadingHistory: false,
                hasHistory: true,
                hasAttemptedRefresh: true,
                hasConnectionError: false
            ),
            .clear
        )
    }
}
