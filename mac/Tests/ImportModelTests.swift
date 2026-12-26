import Foundation
import XCTest
@testable import HypergravityTests

private actor FakeImportClient: ImportClient {
    private(set) var fetchCalls: [(query: String, source: ImportSource?, offset: Int, limit: Int)] = []
    private(set) var continueCalls: [(id: String, ownCopy: Bool, useSummary: Bool)] = []
    private(set) var clearCalls = 0
    private(set) var scanCalls = 0

    private var importQueue: [ImportsSnapshotResult] = []
    private var importErrorQueue: [Error] = []
    private var fetchHandler: (@Sendable (String, ImportSource?, Int, Int) async throws -> ImportsSnapshotResult)?
    private var scanHandler: (@Sendable () async throws -> ImportsSnapshot)?
    private var continueHandler: (@Sendable (String, Bool, Bool) async throws -> ImportContinueResult)?
    private var continueResult = ImportContinueResult(response: nil, isSupported: true, fileMissing: false)
    private var clearResult = ImportClearResponse(cleared: true, deletedCount: 0)
    private var clearError: Error?
    private var sessionResult: SessionSummary?
    private var sessionError: Error?

    func setFetchHandler(_ handler: @escaping @Sendable (String, ImportSource?, Int, Int) async throws -> ImportsSnapshotResult) {
        fetchHandler = handler
    }

    func setImports(_ result: ImportsSnapshotResult) {
        importQueue = [result]
        importErrorQueue = []
        fetchHandler = nil
    }

    func enqueueImports(_ results: [ImportsSnapshotResult]) {
        importQueue = results
        importErrorQueue = []
        fetchHandler = nil
    }

    func setImportError(_ error: Error) {
        importErrorQueue = [error]
        fetchHandler = nil
    }

    func setScanHandler(_ handler: @escaping @Sendable () async throws -> ImportsSnapshot) {
        scanHandler = handler
    }

    func setContinueResult(_ result: ImportContinueResult) {
        continueResult = result
        continueHandler = nil
    }

    func setContinueHandler(_ handler: @escaping @Sendable (String, Bool, Bool) async throws -> ImportContinueResult) {
        continueHandler = handler
    }

    func setClearResult(_ result: ImportClearResponse) {
        clearResult = result
        clearError = nil
    }

    func setClearError(_ error: Error) {
        clearError = error
    }

    func setSession(_ session: SessionSummary?) {
        sessionResult = session
        sessionError = nil
    }

    func setSessionError(_ error: Error) {
        sessionError = error
        sessionResult = nil
    }

    func fetchImportsStatus(
        query: String,
        source: ImportSource?,
        offset: Int,
        limit: Int
    ) async throws -> ImportsSnapshotResult {
        fetchCalls.append((query, source, offset, limit))
        if let fetchHandler {
            return try await fetchHandler(query, source, offset, limit)
        }
        if !importErrorQueue.isEmpty {
            throw importErrorQueue.removeFirst()
        }
        if !importQueue.isEmpty {
            return importQueue.count == 1 ? importQueue[0] : importQueue.removeFirst()
        }
        return ImportsSnapshotResult(snapshot: ImportsSnapshot(), isSupported: true)
    }

    func scanImports() async throws -> ImportsSnapshot {
        scanCalls += 1
        if let scanHandler {
            return try await scanHandler()
        }
        return ImportsSnapshot()
    }

    func continueImportStatus(
        id: String,
        ownCopy: Bool,
        useSummary: Bool
    ) async throws -> ImportContinueResult {
        continueCalls.append((id, ownCopy, useSummary))
        if let continueHandler {
            return try await continueHandler(id, ownCopy, useSummary)
        }
        return continueResult
    }

    func clearImportIndex() async throws -> ImportClearResponse {
        clearCalls += 1
        if let clearError { throw clearError }
        return clearResult
    }

    func fetchImportedSession(id: String) async throws -> SessionSummary {
        if let sessionError { throw sessionError }
        if let sessionResult { return sessionResult }
        throw APIError.serverError(statusCode: 404, message: "Not found")
    }
}

private actor StubEntryHelper: MovingInHelper {
    private var nextSnapshot: ImportsSnapshot?
    private var nextError: Error?

    func setSnapshot(_ snapshot: ImportsSnapshot) {
        nextSnapshot = snapshot
        nextError = nil
    }

    func setError(_ error: Error) {
        nextError = error
    }

    func fetchImports(query: String, source: ImportSource?, offset: Int, limit: Int) async throws -> ImportsSnapshot {
        if let nextError { throw nextError }
        return nextSnapshot ?? ImportsSnapshot()
    }

    func scanImports() async throws -> ImportsSnapshot { throw APIError.networkError("unused") }
    func continueImport(id: String) async throws -> ImportContinueResponse { throw APIError.networkError("unused") }
    func clearImportIndex() async throws -> ImportClearResponse { throw APIError.networkError("unused") }
    func fetchHosts() async throws -> HostsSnapshot { throw APIError.networkError("unused") }
    func signInHost(id: String) async throws -> TrackerSignInResponse { throw APIError.networkError("unused") }
    func cancelHostSignIn(id: String) async throws -> TrackerAdapter { throw APIError.networkError("unused") }
    func saveHostToken(id: String, _ request: TrackerTokenRequest) async throws -> TrackerTokenResponse { throw APIError.networkError("unused") }
    func updateTrackerBinding(_ update: TrackerBindingUpdate, path: String) async throws -> TrackerBinding { throw APIError.networkError("unused") }
    func fetchTrackerIssues(path: String, tracker: String?, query: String, state: String, page: Int) async throws -> TrackerIssueListResponse { throw APIError.networkError("unused") }
    func createTrackerIssue(_ draft: TrackerIssueDraft) async throws -> TrackerIssue { throw APIError.networkError("unused") }
    func updateTrackerIssue(number: String, _ change: TrackerIssueChange) async throws -> TrackerIssue { throw APIError.networkError("unused") }
    func linkPullRequest(issueNumber: String, _ request: LinkPullRequestRequest) async throws -> LinkPullRequestResponse { throw APIError.networkError("unused") }
}

private final class GateBox: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Void, Never>?
    private var resumed = false

    func wait() async {
        await withCheckedContinuation { cont in
            lock.lock()
            if resumed {
                lock.unlock()
                cont.resume()
            } else {
                continuation = cont
                lock.unlock()
            }
        }
    }

    func open() {
        lock.lock()
        guard !resumed else {
            lock.unlock()
            return
        }
        resumed = true
        let cont = continuation
        continuation = nil
        lock.unlock()
        cont?.resume()
    }
}

private final class FlagBox: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false

    func set(_ newValue: Bool) {
        lock.lock()
        value = newValue
        lock.unlock()
    }

    func get() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return value
    }
}

private func makeItem(
    id: String,
    source: ImportSource = .claude,
    sourceID: String = "uuid-1",
    title: String = "Fix retry backoff on 429",
    project: String = "/Users/sam/Developer/harbor-api",
    updatedAt: String = "2026-12-24T19:02:00Z",
    messages: Int = 48,
    resumeKind: ImportResumeKind = .native,
    summary: String = "Debugged 429 retry loop.",
    existingSessionID: String? = nil
) -> ImportedConversation {
    ImportedConversation(
        id: id,
        source: source,
        sourceID: sourceID,
        title: title,
        project: project,
        updatedAt: updatedAt,
        messageCount: messages,
        resumeKind: resumeKind,
        summary: summary,
        existingSessionID: existingSessionID
    )
}

private func makeSession(id: String, title: String = "Imported session") -> SessionSummary {
    let data = try! JSONSerialization.data(withJSONObject: [
        "id": id,
        "title": title,
        "model_id": "m",
        "workspace_path": "/Users/sam/Developer/harbor-api",
        "mode": "agent",
        "reasoning_effort": "medium",
        "context_length": 32768,
        "auto_approve": false,
        "status": "idle",
        "created_at": "2026-12-25T12:00:00Z",
        "updated_at": "2026-12-25T12:00:00Z",
        "message_count": 2,
    ])
    return try! JSONDecoder().decode(SessionSummary.self, from: data)
}

@MainActor
final class ImportModelTests: XCTestCase {
    func testImportEntryModelProbesAndHidesOnOlderHelper() async {
        let helper = StubEntryHelper()
        let entry = ImportEntryModel()
        XCTAssertFalse(entry.showsLink)
        XCTAssertNil(entry.countText)

        await helper.setError(APIError.serverError(statusCode: 404, message: "Not Found"))
        await entry.probe(helper: helper, isConnected: true, isOldHelper: false)
        XCTAssertFalse(entry.showsLink)

        await helper.setSnapshot(ImportsSnapshot(total: 1482, scannedAt: "2026-12-26T02:10:00Z"))
        await entry.probe(helper: helper, isConnected: true, isOldHelper: false, connectionGeneration: 1)
        XCTAssertTrue(entry.showsLink)
        XCTAssertEqual(entry.countText, "1,482")

        await helper.setError(APIError.networkError("timeout"))
        await entry.probe(helper: helper, isConnected: true, isOldHelper: false, connectionGeneration: 1)
        XCTAssertTrue(entry.showsLink)
        XCTAssertEqual(entry.countText, "1,482")

        await entry.probe(helper: helper, isConnected: true, isOldHelper: false, connectionGeneration: 2)
        XCTAssertFalse(entry.showsLink)
        XCTAssertNil(entry.countText)

        await helper.setSnapshot(ImportsSnapshot(total: 42, scannedAt: "2026-12-26T02:11:00Z"))
        await entry.probe(helper: helper, isConnected: true, isOldHelper: false, connectionGeneration: 2)
        XCTAssertTrue(entry.showsLink)
        XCTAssertEqual(entry.countText, "42")

        await entry.probe(helper: helper, isConnected: true, isOldHelper: true, connectionGeneration: 2)
        XCTAssertFalse(entry.showsLink)
        XCTAssertNil(entry.countText)
    }

    func testInitialLoadEmptyAndOlderHelperUnsupported() async {
        let client = FakeImportClient()
        await client.setImports(ImportsSnapshotResult(snapshot: ImportsSnapshot(), isSupported: true))
        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))

        await model.loadInitial()
        XCTAssertTrue(model.hasLoaded)
        XCTAssertTrue(model.isSupported)
        XCTAssertEqual(model.displayState, .empty)
        XCTAssertFalse(model.hasBeenScanned)
        XCTAssertFalse(model.canClearIndex)

        await client.setImports(ImportsSnapshotResult(snapshot: nil, isSupported: false))
        await model.loadInitial()
        XCTAssertFalse(model.isSupported)
        XCTAssertFalse(model.canClearIndex)
    }

    func testUnreachableStateRecoversOnRetry() async {
        let client = FakeImportClient()
        await client.setImportError(APIError.networkError("offline"))
        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))

        await model.loadInitial()
        XCTAssertTrue(model.isUnreachable)
        XCTAssertEqual(model.displayState, .unreachable)

        let item = makeItem(id: "imp_1")
        let snapshot = ImportsSnapshot(
            total: 1,
            scannedAt: "2026-12-26T02:10:00Z",
            groups: [ImportedProjectGroup(project: item.project, items: [item])]
        )
        await client.setImports(ImportsSnapshotResult(snapshot: snapshot, isSupported: true))
        await model.loadInitial()
        XCTAssertFalse(model.isUnreachable)
        XCTAssertEqual(model.displayState, .ready)
        XCTAssertEqual(model.selectedItem?.id, "imp_1")
    }

    func testProgressiveScanUpdatesRowsAndShowsDismissibleSourceError() async {
        let client = FakeImportClient()
        let first = makeItem(id: "imp_1", title: "First chat")
        let second = makeItem(id: "imp_2", source: .codex, sourceID: "t2", title: "Second chat")
        let t3Error = ImportSourceStatus(id: "t3code", count: 0, error: "Couldn’t read T3 Code’s local store on this Mac.")
        let gate = GateBox()
        let sawMidPoll = GateBox()
        let scanDone = FlagBox()

        await client.setScanHandler {
            await gate.wait()
            scanDone.set(true)
            return ImportsSnapshot(
                total: 2,
                scannedAt: "2026-12-26T02:12:00Z",
                isScanning: false,
                sources: [ImportSourceStatus(id: "claude", count: 1), t3Error],
                groups: []
            )
        }

        await client.setFetchHandler { _, _, _, _ in
            if !scanDone.get() {
                sawMidPoll.open()
                return ImportsSnapshotResult(
                    snapshot: ImportsSnapshot(
                        total: 1,
                        scannedAt: nil,
                        isScanning: true,
                        sources: [ImportSourceStatus(id: "claude", count: 1)],
                        groups: [ImportedProjectGroup(project: first.project, items: [first])]
                    ),
                    isSupported: true
                )
            }
            return ImportsSnapshotResult(
                snapshot: ImportsSnapshot(
                    total: 2,
                    scannedAt: "2026-12-26T02:12:00Z",
                    isScanning: false,
                    sources: [ImportSourceStatus(id: "claude", count: 1), ImportSourceStatus(id: "codex", count: 1), t3Error],
                    groups: [ImportedProjectGroup(project: first.project, items: [first, second])]
                ),
                isSupported: true
            )
        }

        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))
        let scanTask = Task { await model.scan() }

        await sawMidPoll.wait()
        for _ in 0..<20 where model.displayTotal < 1 {
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(2))
        }
        XCTAssertTrue(model.isScanning)
        XCTAssertEqual(model.displayTotal, 1)
        XCTAssertEqual(model.list.items.map(\.id), ["imp_1"])

        gate.open()
        await scanTask.value

        XCTAssertFalse(model.isScanning)
        XCTAssertEqual(model.displayTotal, 2)
        XCTAssertEqual(model.list.items.count, 2)
        XCTAssertEqual(model.visibleSourceErrors.map(\.id), ["t3code"])
        XCTAssertEqual(ImportModel.sourceErrorText(t3Error), "Couldn’t read T3 Code’s local store on this Mac.")

        model.dismissSourceError(id: "t3code")
        XCTAssertTrue(model.visibleSourceErrors.isEmpty)
    }

    func testScan409PollsExistingScanWithoutError() async {
        let client = FakeImportClient()
        let item1 = makeItem(id: "imp_1")
        let item2 = makeItem(id: "imp_2", title: "Second")
        await client.setScanHandler {
            throw APIError.serverError(statusCode: 409, message: "A scan is already running.")
        }
        await client.enqueueImports([
            ImportsSnapshotResult(
                snapshot: ImportsSnapshot(total: 1, isScanning: true, groups: [ImportedProjectGroup(project: item1.project, items: [item1])]),
                isSupported: true
            ),
            ImportsSnapshotResult(
                snapshot: ImportsSnapshot(total: 2, scannedAt: "2026-12-26T02:15:00Z", isScanning: false, groups: [ImportedProjectGroup(project: item1.project, items: [item1, item2])]),
                isSupported: true
            ),
        ])

        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))
        await model.scan()

        XCTAssertFalse(model.isScanning)
        XCTAssertNil(model.problem)
        XCTAssertEqual(model.list.items.count, 2)
    }

    func testCancelScanStopsWaitingAndPreservesItems() async {
        let client = FakeImportClient()
        let item = makeItem(id: "imp_keep")
        let gate = GateBox()
        let enteredScan = GateBox()
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T01:00:00Z", groups: [ImportedProjectGroup(project: item.project, items: [item])]),
            isSupported: true
        ))
        await client.setScanHandler {
            enteredScan.open()
            await gate.wait()
            return ImportsSnapshot(total: 99, scannedAt: "2026-12-26T02:00:00Z")
        }

        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(50))
        await model.loadInitial()
        model.startScan()
        await enteredScan.wait()
        XCTAssertTrue(model.isScanning)

        model.cancelScan()
        XCTAssertFalse(model.isScanning)
        XCTAssertEqual(model.list.items.map(\.id), ["imp_keep"])
        gate.open()
    }

    func testSearchKeepsServerExcerptHitsFiltersSourceAndDropsStaleReplies() async {
        let client = FakeImportClient()
        let excerptHit = makeItem(
            id: "imp_excerpt",
            source: .codex,
            sourceID: "codex-1",
            title: "Generic title",
            project: "/Users/sam/Developer/app",
            summary: "Short note"
        )
        let firstGate = GateBox()
        let firstStarted = GateBox()
        await client.setFetchHandler { query, source, _, _ in
            if query == "slow-old" {
                firstStarted.open()
                await firstGate.wait()
                return ImportsSnapshotResult(
                    snapshot: ImportsSnapshot(
                        total: 1,
                        scannedAt: "2026-12-26T02:00:00Z",
                        groups: [ImportedProjectGroup(project: "/stale", items: [makeItem(id: "imp_stale", title: "Stale")])]
                    ),
                    isSupported: true
                )
            }
            if query == "needle" && source == .codex {
                return ImportsSnapshotResult(
                    snapshot: ImportsSnapshot(
                        total: 1,
                        scannedAt: "2026-12-26T02:00:00Z",
                        groups: [ImportedProjectGroup(project: excerptHit.project, items: [excerptHit])]
                    ),
                    isSupported: true
                )
            }
            return ImportsSnapshotResult(
                snapshot: ImportsSnapshot(total: 0, scannedAt: "2026-12-26T02:00:00Z", groups: []),
                isSupported: true
            )
        }

        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))
        let slowSearch = Task {
            model.searchText = "slow-old"
            await model.reloadNow()
        }
        await firstStarted.wait()

        model.searchText = "needle"
        model.setSourceFilter(.codex)
        await model.reloadNow()
        firstGate.open()
        await slowSearch.value

        XCTAssertEqual(model.list.filteredItems.map(\.id), ["imp_excerpt"])
        XCTAssertEqual(model.displayState, .ready)

        model.searchText = "nothing"
        await model.reloadNow()
        XCTAssertEqual(model.displayState, .noMatch)
    }

    func testDebouncedSearchAndSourceFilterCompleteWithoutSelfCancel() async {
        let client = FakeImportClient()
        let hit = makeItem(id: "imp_codex_hit", source: .codex, title: "Token refresh", updatedAt: "2026-12-24T12:00:00Z")
        let searchDone = GateBox()
        let filterDone = GateBox()
        await client.setFetchHandler { query, source, _, _ in
            if query == "refresh" && source == nil {
                searchDone.open()
                return ImportsSnapshotResult(
                    snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: hit.project, items: [hit])]),
                    isSupported: true
                )
            }
            if query == "refresh" && source == .codex {
                filterDone.open()
                return ImportsSnapshotResult(
                    snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: hit.project, items: [hit])]),
                    isSupported: true
                )
            }
            return ImportsSnapshotResult(snapshot: ImportsSnapshot(), isSupported: true)
        }

        let model = ImportModel(client: client, searchDelay: .milliseconds(5), pollInterval: .milliseconds(5))
        model.updateSearch("refresh")
        await searchDone.wait()
        for _ in 0..<100 where model.isSearching || model.list.items.isEmpty {
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(2))
        }
        XCTAssertFalse(model.isSearching)
        XCTAssertEqual(model.list.items.map(\.id), ["imp_codex_hit"])

        model.setSourceFilter(.codex)
        await filterDone.wait()
        for _ in 0..<100 where model.serverSource != .codex || model.isSearching {
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(2))
        }
        XCTAssertFalse(model.isSearching)
        XCTAssertEqual(model.serverSource, .codex)
        XCTAssertEqual(model.list.items.map(\.id), ["imp_codex_hit"])
    }

    func testPaginationAppendsAndStopsOnShortPage() async {
        let client = FakeImportClient()
        let i1 = makeItem(id: "imp_1", updatedAt: "2026-12-24T12:00:00Z")
        let i2 = makeItem(id: "imp_2", updatedAt: "2026-12-23T12:00:00Z")
        let i3 = makeItem(id: "imp_3", updatedAt: "2026-12-22T12:00:00Z")
        await client.enqueueImports([
            ImportsSnapshotResult(
                snapshot: ImportsSnapshot(total: 10, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: i1.project, items: [i1, i2])]),
                isSupported: true
            ),
            ImportsSnapshotResult(
                snapshot: ImportsSnapshot(total: 10, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: i1.project, items: [i3])]),
                isSupported: true
            ),
        ])

        let model = ImportModel(client: client, pageSize: 2, searchDelay: .zero, pollInterval: .milliseconds(5))
        await model.loadInitial()
        XCTAssertEqual(model.list.visibleItems.count, 2)
        XCTAssertTrue(model.hasMore)

        await model.loadMore()
        XCTAssertEqual(model.list.visibleItems.count, 3)
        XCTAssertFalse(model.hasMore)
    }

    func testResumeExplanationCopyFallbackAndSelectionReset() async {
        let client = FakeImportClient()
        let claude = makeItem(id: "imp_claude", source: .claude, sourceID: "9a1c-uuid", updatedAt: "2026-12-24T19:02:00Z", resumeKind: .native)
        let codex = makeItem(id: "imp_codex", source: .codex, sourceID: "thread-9", title: "Cursor paging", updatedAt: "2026-12-21T19:02:00Z", resumeKind: .native)
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 2, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: claude.project, items: [claude, codex])]),
            isSupported: true
        ))
        let created = makeSession(id: "sess-copy", title: claude.title)
        await client.setContinueResult(ImportContinueResult(
            response: ImportContinueResponse(session: created, sessionID: created.id, alreadyExisted: false, resumeKind: .summary),
            isSupported: true,
            fileMissing: false
        ))

        var opened: (String, SessionSummary?)?
        let model = ImportModel(
            client: client,
            onOpenSession: { id, session in opened = (id, session) },
            searchDelay: .zero,
            pollInterval: .milliseconds(5)
        )
        await model.loadInitial()

        XCTAssertTrue(model.showsCopyToggle)
        XCTAssertEqual(
            model.selectedItem?.footerNote(inCopy: model.useCopyForRequest),
            "Opens in ~/Developer/harbor-api using claude --resume 9a1c-uuid."
        )

        model.openInCopy = true
        XCTAssertTrue(model.useCopyForRequest)
        XCTAssertEqual(model.selectedItem?.footerNote(inCopy: model.useCopyForRequest), Copy.MovingIn.importFooterCopy)

        await model.continueSelected()
        let calls = await client.continueCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].id, "imp_claude")
        XCTAssertTrue(calls[0].ownCopy)
        XCTAssertFalse(calls[0].useSummary)
        XCTAssertEqual(opened?.0, "sess-copy")
        XCTAssertEqual(model.list.items.first { $0.id == "imp_claude" }?.existingSessionID, "sess-copy")

        model.select("imp_codex")
        XCTAssertFalse(model.openInCopy)
        XCTAssertFalse(model.showsCopyToggle)
        XCTAssertEqual(
            model.selectedItem?.footerNote(inCopy: model.useCopyForRequest),
            "Opens in ~/Developer/harbor-api using thread/resume. Earlier turns stay in Codex until your next reply."
        )
    }

    func testFileMissingFallbackOffersAndStartsWithSummary() async {
        let client = FakeImportClient()
        let withSummary = makeItem(id: "imp_sum", summary: "Cached summary.")
        let noSummary = makeItem(id: "imp_empty_sum", title: "No summary", summary: "")
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 2, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: withSummary.project, items: [withSummary, noSummary])]),
            isSupported: true
        ))
        await client.setContinueResult(ImportContinueResult(response: nil, isSupported: true, fileMissing: true))

        var openedID: String?
        let model = ImportModel(
            client: client,
            onOpenSession: { id, _ in openedID = id },
            searchDelay: .zero,
            pollInterval: .milliseconds(5)
        )
        await model.loadInitial()
        await model.continueSelected()

        XCTAssertEqual(model.fileMissingForID, "imp_sum")
        XCTAssertEqual(model.problem, Copy.MovingIn.importFileMissing)
        XCTAssertEqual(model.primaryActionTitle(), Copy.MovingIn.importStartWithSummary)
        XCTAssertFalse(model.showsCopyToggle)
        XCTAssertEqual(model.footerNoteText(), Copy.MovingIn.importFooterSummary)

        let session = makeSession(id: "sess-sum")
        await client.setContinueResult(ImportContinueResult(
            response: ImportContinueResponse(session: session, sessionID: session.id, resumeKind: .summary),
            isSupported: true,
            fileMissing: false
        ))
        await model.continueSelected(useSummary: true)
        let calls = await client.continueCalls
        XCTAssertEqual(calls.last?.useSummary, true)
        XCTAssertNil(model.fileMissingForID)
        XCTAssertEqual(openedID, "sess-sum")

        model.select("imp_empty_sum")
        await client.setContinueResult(ImportContinueResult(response: nil, isSupported: true, fileMissing: true))
        await model.continueSelected()
        XCTAssertFalse(model.canStartWithSummary(model.selectedItem))
        XCTAssertFalse(model.showsCopyToggle)
        XCTAssertEqual(model.footerNoteText(), ImportModel.missingFileNoSummary)
        XCTAssertEqual(model.problem, ImportModel.missingFileNoSummary)
        XCTAssertEqual(model.primaryActionTitle(), Copy.MovingIn.importContinue)
    }

    func testContinueWithoutSessionRequiresFetchSuccess() async {
        let client = FakeImportClient()
        let item = makeItem(id: "imp_nofetch")
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: item.project, items: [item])]),
            isSupported: true
        ))
        await client.setContinueResult(ImportContinueResult(
            response: ImportContinueResponse(session: nil, sessionID: "sess-missing", alreadyExisted: false, resumeKind: .summary),
            isSupported: true,
            fileMissing: false
        ))
        await client.setSessionError(APIError.serverError(statusCode: 500, message: "Database busy."))

        var opened: [(String, SessionSummary?)] = []
        let model = ImportModel(
            client: client,
            onOpenSession: { id, session in opened.append((id, session)) },
            searchDelay: .zero,
            pollInterval: .milliseconds(5)
        )
        await model.loadInitial()
        await model.continueSelected()

        XCTAssertTrue(opened.isEmpty)
        XCTAssertEqual(model.problem, "Database busy.")
        XCTAssertNil(model.list.items.first?.existingSessionID)

        let fetched = makeSession(id: "sess-missing")
        await client.setSession(fetched)
        await model.continueSelected()

        XCTAssertEqual(opened.count, 1)
        XCTAssertEqual(opened[0].0, "sess-missing")
        XCTAssertEqual(opened[0].1?.id, "sess-missing")
        XCTAssertEqual(model.list.items.first?.existingSessionID, "sess-missing")
    }

    func testContinueWithCopyRefusesUnexpectedNativeResume() async {
        let client = FakeImportClient()
        let claude = makeItem(id: "imp_copy_guard", source: .claude, sourceID: "uuid-copy", resumeKind: .native)
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: claude.project, items: [claude])]),
            isSupported: true
        ))
        let created = makeSession(id: "sess-bad-native")
        await client.setContinueResult(ImportContinueResult(
            response: ImportContinueResponse(session: created, sessionID: created.id, alreadyExisted: false, resumeKind: .native),
            isSupported: true,
            fileMissing: false
        ))

        var openedID: String?
        let model = ImportModel(
            client: client,
            onOpenSession: { id, _ in openedID = id },
            searchDelay: .zero,
            pollInterval: .milliseconds(5)
        )
        await model.loadInitial()
        model.openInCopy = true
        await model.continueSelected()

        XCTAssertNil(openedID)
        XCTAssertEqual(model.problem, ImportModel.copyModeUnavailableMessage)
        XCTAssertNil(model.list.items.first?.existingSessionID)
    }

    func testStopTasksInvalidatesInFlightContinue() async {
        let client = FakeImportClient()
        let item = makeItem(id: "imp_slow")
        let started = GateBox()
        let gate = GateBox()
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: item.project, items: [item])]),
            isSupported: true
        ))
        let created = makeSession(id: "sess-late")
        await client.setContinueHandler { _, _, _ in
            started.open()
            await gate.wait()
            return ImportContinueResult(
                response: ImportContinueResponse(session: created, sessionID: created.id, alreadyExisted: false, resumeKind: .summary),
                isSupported: true,
                fileMissing: false
            )
        }

        var openedID: String?
        let model = ImportModel(
            client: client,
            onOpenSession: { id, _ in openedID = id },
            searchDelay: .zero,
            pollInterval: .milliseconds(5)
        )
        await model.loadInitial()
        let task = Task { await model.continueSelected() }
        await started.wait()

        model.stopTasks()
        XCTAssertFalse(model.isContinuing)
        gate.open()
        await task.value

        XCTAssertNil(openedID)
        XCTAssertNil(model.list.items.first?.existingSessionID)
    }

    func testClearingSearchDropsInFlightFilteredReload() async {
        let client = FakeImportClient()
        let first = makeItem(id: "imp_1", title: "Alpha", updatedAt: "2026-12-24T12:00:00Z")
        let second = makeItem(id: "imp_2", title: "Beta", updatedAt: "2026-12-23T12:00:00Z")
        let filteredStarted = GateBox()
        let filteredGate = GateBox()
        await client.setFetchHandler { query, _, _, _ in
            if query == "foo" {
                filteredStarted.open()
                await filteredGate.wait()
                return ImportsSnapshotResult(
                    snapshot: ImportsSnapshot(
                        total: 1,
                        scannedAt: "2026-12-26T02:00:00Z",
                        groups: [ImportedProjectGroup(project: first.project, items: [first])]
                    ),
                    isSupported: true
                )
            }
            return ImportsSnapshotResult(
                snapshot: ImportsSnapshot(
                    total: 2,
                    scannedAt: "2026-12-26T02:00:00Z",
                    groups: [ImportedProjectGroup(project: first.project, items: [first, second])]
                ),
                isSupported: true
            )
        }

        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))
        await model.loadInitial()
        XCTAssertEqual(model.list.items.map(\.id), ["imp_1", "imp_2"])

        let filteredTask = Task {
            model.searchText = "foo"
            await model.reloadNow()
        }
        await filteredStarted.wait()

        model.updateSearch("")
        XCTAssertFalse(model.isSearching)
        filteredGate.open()
        await filteredTask.value

        XCTAssertEqual(model.searchText, "")
        XCTAssertEqual(model.serverQuery, "")
        XCTAssertEqual(model.list.items.map(\.id), ["imp_1", "imp_2"])
        XCTAssertNil(model.problem)
    }

    func testPollScanStopsOnTerminalAndBoundedTransientErrors() async {
        let terminalClient = FakeImportClient()
        await terminalClient.setScanHandler {
            throw APIError.serverError(statusCode: 409, message: "Already running.")
        }
        await terminalClient.setFetchHandler { _, _, _, _ in
            throw APIError.forbidden("Mac only")
        }
        let terminalModel = ImportModel(client: terminalClient, searchDelay: .zero, pollInterval: .milliseconds(5))
        await terminalModel.scan()
        let terminalFetchCount = await terminalClient.fetchCalls.count
        XCTAssertFalse(terminalModel.isScanning)
        XCTAssertEqual(terminalModel.problem, Copy.MovingIn.macOnly)
        XCTAssertEqual(terminalFetchCount, 1)

        let transientClient = FakeImportClient()
        await transientClient.setScanHandler {
            throw APIError.serverError(statusCode: 409, message: "Already running.")
        }
        await transientClient.setFetchHandler { _, _, _, _ in
            throw APIError.networkError("offline")
        }
        let transientModel = ImportModel(client: transientClient, searchDelay: .zero, pollInterval: .milliseconds(5))
        await transientModel.scan()
        let transientFetchCount = await transientClient.fetchCalls.count
        XCTAssertFalse(transientModel.isScanning)
        XCTAssertTrue(transientModel.isUnreachable)
        XCTAssertEqual(transientModel.problem, ImportModel.unreachableMessage)
        XCTAssertEqual(transientFetchCount, ImportModel.maxPollFailures)
    }

    func testPollDoesNotUnlockClearWhileForegroundScanStillRuns() async {
        let client = FakeImportClient()
        let item = makeItem(id: "imp_scan")
        let scanGate = GateBox()
        let sawFalsePoll = GateBox()
        await client.setScanHandler {
            await scanGate.wait()
            return ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:10:00Z", isScanning: false)
        }
        await client.setFetchHandler { _, _, _, _ in
            let calls = await client.fetchCalls.count
            if calls == 2 {
                sawFalsePoll.open()
            }
            return ImportsSnapshotResult(
                snapshot: ImportsSnapshot(
                    total: 1,
                    scannedAt: calls >= 2 ? "2026-12-26T02:10:00Z" : nil,
                    isScanning: calls == 1,
                    groups: [ImportedProjectGroup(project: item.project, items: [item])]
                ),
                isSupported: true
            )
        }

        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))
        let task = Task { await model.scan() }
        await sawFalsePoll.wait()
        for _ in 0..<100 where model.list.scannedAt == nil {
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(2))
        }

        XCTAssertNotNil(model.list.scannedAt)
        XCTAssertTrue(model.isScanning)
        XCTAssertFalse(model.canClearIndex)

        scanGate.open()
        await task.value
        XCTAssertFalse(model.isScanning)
        XCTAssertTrue(model.canClearIndex)
    }

    func testNonNetworkInitialLoadFailureShowsFailedStateAndPreservesErrorText() async {
        let client = FakeImportClient()
        await client.setImportError(APIError.unauthorized)
        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))

        await model.loadInitial()
        XCTAssertFalse(model.hasLoaded)
        XCTAssertEqual(model.displayState, .failed)
        XCTAssertEqual(model.problem, APIError.unauthorized.errorDescription)

        await client.setImportError(APIError.decodingError("bad json"))
        await model.loadInitial()
        XCTAssertEqual(model.displayState, .failed)
        XCTAssertEqual(model.problem, APIError.decodingError("bad json").errorDescription)

        await client.setImportError(APIError.serverError(statusCode: 500, message: "Server blew up."))
        await model.loadInitial()
        XCTAssertEqual(model.displayState, .failed)
        XCTAssertEqual(model.problem, "Server blew up.")

        model.dismissProblem()
        XCTAssertEqual(model.displayState, .failed)

        await client.setImports(ImportsSnapshotResult(snapshot: ImportsSnapshot(), isSupported: true))
        await model.loadInitial()
        XCTAssertTrue(model.hasLoaded)
        XCTAssertEqual(model.displayState, .empty)
    }

    func testAlreadyImportedOpensLoadedSessionOrHydratesUnloaded() async {
        let client = FakeImportClient()
        let loaded = makeItem(id: "imp_loaded", updatedAt: "2026-12-24T19:02:00Z", existingSessionID: "sess-open")
        let unloaded = makeItem(id: "imp_archived", updatedAt: "2026-12-23T19:02:00Z", existingSessionID: "sess-arch")
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 2, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: loaded.project, items: [loaded, unloaded])]),
            isSupported: true
        ))

        var opened: [(String, SessionSummary?)] = []
        let model = ImportModel(
            client: client,
            hasLoadedSession: { $0 == "sess-open" },
            onOpenSession: { id, session in opened.append((id, session)) },
            searchDelay: .zero,
            pollInterval: .milliseconds(5)
        )
        await model.loadInitial()
        await model.continueSelected()
        let callsAfterLoaded = await client.continueCalls.count
        XCTAssertEqual(callsAfterLoaded, 0)
        XCTAssertEqual(opened.first?.0, "sess-open")

        let hydrated = makeSession(id: "sess-arch")
        await client.setContinueResult(ImportContinueResult(
            response: ImportContinueResponse(session: hydrated, sessionID: hydrated.id, alreadyExisted: true),
            isSupported: true,
            fileMissing: false
        ))
        model.select("imp_archived")
        await model.continueSelected()
        let callsAfterArchived = await client.continueCalls.count
        XCTAssertEqual(callsAfterArchived, 1)
        XCTAssertEqual(opened.last?.0, "sess-arch")
        XCTAssertEqual(opened.last?.1?.id, "sess-arch")
    }

    func testClearIndexConfirmationFailureAndSuccess() async {
        let client = FakeImportClient()
        let item = makeItem(id: "imp_1")
        await client.setImports(ImportsSnapshotResult(
            snapshot: ImportsSnapshot(total: 1, scannedAt: "2026-12-26T02:00:00Z", groups: [ImportedProjectGroup(project: item.project, items: [item])]),
            isSupported: true
        ))
        let model = ImportModel(client: client, searchDelay: .zero, pollInterval: .milliseconds(5))
        await model.loadInitial()

        model.requestClearIndex()
        XCTAssertTrue(model.showsClearConfirm)
        XCTAssertEqual(model.list.items.count, 1)

        await client.setClearError(APIError.forbidden("Mac only"))
        await model.clearIndex()
        XCTAssertFalse(model.showsClearConfirm)
        XCTAssertEqual(model.list.items.count, 1)
        XCTAssertEqual(model.problem, Copy.MovingIn.macOnly)

        await client.setClearResult(ImportClearResponse(cleared: true, deletedCount: 1))
        await model.clearIndex()
        XCTAssertTrue(model.list.items.isEmpty)
        XCTAssertEqual(model.displayState, .empty)
        XCTAssertEqual(model.displayTotal, 0)
        XCTAssertFalse(model.hasMore)
        XCTAssertFalse(model.openInCopy)
        XCTAssertNil(model.selectedItem)
    }

    func testWindowModelOpensAndClosesImportsAndPrefillsSummaryDraft() {
        let window = WindowModel()
        XCTAssertFalse(window.isImporting)

        window.openImports()
        XCTAssertTrue(window.isImporting)
        window.show("sess-1")
        XCTAssertFalse(window.isImporting)

        window.openImports()
        window.showProject("/Users/sam/Developer/harbor-api")
        XCTAssertFalse(window.isImporting)

        window.openImports()
        window.showMac()
        XCTAssertFalse(window.isImporting)

        window.openImports()
        window.startNew()
        XCTAssertFalse(window.isImporting)

        let item = makeItem(id: "imp_gone", title: "Fix retry", summary: "Cached summary.")
        window.openImports()
        window.startImportSummaryDraft(for: item)
        XCTAssertFalse(window.isImporting)
        XCTAssertEqual(window.place, .start)
        XCTAssertEqual(window.new.folder, item.project)
        XCTAssertEqual(window.new.text, "Fix retry\n\nCached summary.")
    }
}
