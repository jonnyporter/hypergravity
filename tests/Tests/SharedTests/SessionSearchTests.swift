import Foundation
import Testing
@testable import Shared

struct SessionSearchTests {
    private actor FakeSearchHelper: SessionSearchHelper {
        struct Call: Equatable, Sendable {
            let query: String
            let project: String?
            let includeArchived: Bool
            let limit: Int
        }

        enum Behavior {
            case reply(SessionSearchResponse)
            case fail(Error)
            case suspend
            case suspendIgnoringCancellation
        }

        var calls: [Call] = []
        var cancelledQueries: [String] = []
        private var handler: @Sendable (Call) -> Behavior
        private var waiters: [String: CheckedContinuation<SessionSearchResponse, Error>] = [:]
        private var arrivalWaiters: [String: [CheckedContinuation<Void, Never>]] = [:]

        init(handler: @escaping @Sendable (Call) -> Behavior = { _ in .reply(SessionSearchResponse()) }) {
            self.handler = handler
        }

        func setHandler(_ handler: @escaping @Sendable (Call) -> Behavior) {
            self.handler = handler
        }

        func searchSessions(
            query: String,
            project: String?,
            includeArchived: Bool,
            limit: Int
        ) async throws -> SessionSearchResponse {
            let call = Call(query: query, project: project, includeArchived: includeArchived, limit: limit)
            calls.append(call)
            if let listeners = arrivalWaiters.removeValue(forKey: query) {
                for listener in listeners { listener.resume() }
            }
            switch handler(call) {
            case let .reply(response):
                return response
            case let .fail(error):
                throw error
            case .suspend:
                return try await withTaskCancellationHandler {
                    try await withCheckedThrowingContinuation { continuation in
                        waiters[query] = continuation
                    }
                } onCancel: {
                    Task { await self.cancelWaiter(for: query) }
                }
            case .suspendIgnoringCancellation:
                return try await withCheckedThrowingContinuation { continuation in
                    waiters[query] = continuation
                }
            }
        }

        func waitUntilCalled(query: String) async {
            if calls.contains(where: { $0.query == query }) { return }
            await withCheckedContinuation { continuation in
                arrivalWaiters[query, default: []].append(continuation)
            }
        }

        @discardableResult
        func resume(query: String, with response: SessionSearchResponse) -> Bool {
            guard let waiter = waiters.removeValue(forKey: query) else { return false }
            waiter.resume(returning: response)
            return true
        }

        @discardableResult
        func resume(query: String, throwing error: Error) -> Bool {
            guard let waiter = waiters.removeValue(forKey: query) else { return false }
            waiter.resume(throwing: error)
            return true
        }

        private func cancelWaiter(for query: String) {
            guard let waiter = waiters.removeValue(forKey: query) else { return }
            cancelledQueries.append(query)
            waiter.resume(throwing: CancellationError())
        }
    }

    private func session(
        _ id: String,
        title: String,
        workspace: String = "/Users/sam/Developer/harbor-api",
        focus: String? = nil,
        archivedAt: String? = nil,
        projectPath: String? = nil,
        branch: String? = nil
    ) throws -> SessionSummary {
        var extra: [String: Any] = ["title": title, "workspace_path": workspace]
        if let focus { extra["current_focus"] = focus }
        if let archivedAt { extra["archived_at"] = archivedAt }
        if let projectPath { extra["project_path"] = projectPath }
        if let branch { extra["branch"] = branch }
        return try Made.session(id, with: extra)
    }

    @MainActor private func waitUntil(_ condition: @MainActor () -> Bool) async -> Bool {
        let deadline = ContinuousClock.now + .seconds(60)
        while ContinuousClock.now < deadline {
            if condition() { return true }
            try? await Task.sleep(for: .milliseconds(5))
        }
        return condition()
    }

    // MARK: - Local matching

    @Test func sessionWordsMatchesIgnoresCaseAndDiacritics() throws {
        let cafe = try session("s1", title: "Café menu importer", workspace: "/work/naïve-app", focus: "ÜBER parser")
        #expect(SessionWords.matches(cafe, "cafe"))
        #expect(SessionWords.matches(cafe, "CAFE IMPORT"))
        #expect(SessionWords.matches(cafe, "naive"))
        #expect(SessionWords.matches(cafe, "uber"))
        #expect(SessionWords.matches(cafe, "cafe naive uber"))
        #expect(SessionWords.matches(cafe, ""))
        #expect(SessionWords.matches(cafe, "   "))
        #expect(!SessionWords.matches(cafe, "cafe harbor"))
    }

    // MARK: - Decoding

    @Test func decodesSearchResponseKindlyAndLabelsArchivedHits() throws {
        let json: [String: Any] = [
            "results": [
                [
                    "session": [
                        "id": "s1",
                        "title": "Rate limits",
                        "workspace_path": "/work/harbor-api",
                        "model_id": "m",
                        "archived_at": "2026-12-20T10:00:00Z",
                        "branch": "hyg/rate-limits",
                        "work": ["state": "needs_you", "why": "approval", "line": "Waiting to run `npm test`"],
                    ],
                    "match": [
                        "in": "message",
                        "text": "Clamped backoff in router.ts to 30 seconds",
                        "at": [19, 9],
                        "message_id": "m-42",
                    ],
                ],
                [
                    "session": ["id": "s2", "title": "Branch hit", "workspace_path": "/work/a"],
                    "match": ["in": "branch", "text": "hyg/auth", "at": [4, 4], "message_id": NSNull()],
                ],
                [
                    "session": ["id": "s3", "title": "PR hit", "workspace_path": "/work/a"],
                    "match": ["in": "pr", "text": "#214", "at": [0, 4]],
                ],
                [
                    "session": ["id": "s4", "title": "Future field", "workspace_path": "/work/a"],
                    "match": ["in": "note", "text": "custom", "at": ["bad", 0, 3]],
                ],
                ["bad": "entry"],
            ],
            "has_more": true,
            "is_indexing": true,
        ]

        let decoded = try Made.decode(SessionSearchResponse.self, json)
        #expect(decoded.hasMore)
        #expect(decoded.isIndexing)
        #expect(decoded.results.count == 4)

        let first = decoded.results[0]
        #expect(first.session.id == "s1")
        #expect(first.session.branch == "hyg/rate-limits")
        #expect(first.isRemote)
        #expect(first.isArchived)
        #expect(first.archivedLabel == Copy.List.archived)
        #expect(first.messageID == "m-42")
        #expect(first.match?.field == .message)
        #expect(first.match?.clampedRange == SessionSearchMatch.UTF16Range(location: 19, length: 9))
        #expect(first.match?.clampedNSRange == NSRange(location: 19, length: 9))

        let branch = decoded.results[1]
        #expect(!branch.isArchived)
        #expect(branch.archivedLabel == nil)
        #expect(branch.messageID == nil)
        #expect(branch.match?.field == .branch)

        #expect(decoded.results[2].match?.field == .pr)
        #expect(decoded.results[3].match?.field == .other("note"))
        #expect(decoded.results[3].match?.at.isEmpty == true)
        #expect(decoded.results[3].match?.clampedRange == nil)

        let minimal = try Made.decode(SessionSearchResponse.self, ["results": []])
        #expect(minimal.results.isEmpty)
        #expect(!minimal.hasMore)
        #expect(!minimal.isIndexing)
    }

    // MARK: - UTF-16 clamping

    @Test func clampsUTF16RangesWithoutOverflowOrSplittingSurrogates() {
        let emoji = "a😀b"
        // UTF-16 layout: [0]='a', [1]=lead(😀), [2]=trail(😀), [3]='b'
        #expect(SessionSearchMatch.clamp([1, 2], in: emoji) == .init(location: 1, length: 2))
        #expect(SessionSearchMatch.clamp([2, 1], in: emoji) == .init(location: 1, length: 2))
        #expect(SessionSearchMatch.clamp([1, 1], in: emoji) == .init(location: 1, length: 2))
        #expect(SessionSearchMatch.clamp([-3, 5], in: emoji) == .init(location: 0, length: 3))
        #expect(SessionSearchMatch.clamp([3, 99], in: emoji) == .init(location: 3, length: 1))
        #expect(SessionSearchMatch.clamp([4, 2], in: emoji) == nil)
        #expect(SessionSearchMatch.clamp([-10, 4], in: emoji) == nil)
        #expect(SessionSearchMatch.clamp([1, 0], in: emoji) == nil)
        #expect(SessionSearchMatch.clamp([1, -2], in: emoji) == nil)
        #expect(SessionSearchMatch.clamp([1], in: emoji) == nil)
        #expect(SessionSearchMatch.clamp([], in: emoji) == nil)
        #expect(SessionSearchMatch.clamp([0, 1], in: "") == nil)
        #expect(SessionSearchMatch.clamp([2, Int.max], in: emoji) == .init(location: 1, length: 3))
        #expect(SessionSearchMatch.clamp([3, Int.max], in: emoji) == .init(location: 3, length: 1))
        #expect(SessionSearchMatch.clamp([Int.min, Int.max], in: emoji) == nil)

        let match = SessionSearchMatch(field: .message, text: emoji, at: [2, 1], messageID: "m1")
        let range = match.stringRange
        #expect(range.map { String(emoji[$0]) } == "😀")

        // Ranges inside multi-scalar grapheme clusters snap outward to cluster bounds.
        let flag = "🇺🇸 foo"
        let flagHit = SessionSearchMatch(field: .message, text: flag, at: [-1, 3])
        #expect(flagHit.clampedRange == .init(location: 0, length: 2))
        #expect(flagHit.stringRange.map { String(flag[$0]) } == "🇺🇸")

        let decomposed = "e\u{0301}x"
        let markHit = SessionSearchMatch(field: .message, text: decomposed, at: [0, 1])
        #expect(markHit.stringRange.map { String(decomposed[$0]) } == "e\u{0301}")

        let crlf = "a\r\nb"
        let crHit = SessionSearchMatch(field: .message, text: crlf, at: [1, 1])
        #expect(crHit.stringRange.map { String(crlf[$0]) } == "\r\n")

        let flagTail = "a🇺🇸b"
        let tailHit = SessionSearchMatch(field: .message, text: flagTail, at: [3, 3])
        #expect(tailHit.stringRange.map { String(flagTail[$0]) } == "🇺🇸b")
    }

    @Test func clampsQueryByUnicodeScalarsWithoutSplittingClusters() {
        let decomposed = String(repeating: "e\u{0301}", count: 300)
        let clampedDecomposed = SessionSearch.clampedQuery(decomposed)
        #expect(clampedDecomposed.count == 250)
        #expect(clampedDecomposed.unicodeScalars.count == 500)

        let families = String(repeating: "👨‍👩‍👧‍👦", count: 100)
        let clampedFamilies = SessionSearch.clampedQuery(families)
        #expect(clampedFamilies.count == 71)
        #expect(clampedFamilies.unicodeScalars.count == 497)

        let singleGiant = "e" + String(repeating: "\u{0301}", count: 600)
        #expect(SessionSearch.clampedQuery(singleGiant).unicodeScalars.count == 500)

        #expect(SessionSearch.clampedQuery("") == "")
        #expect(SessionSearch.clampedQuery("rate limits") == "rate limits")
    }

    // MARK: - Merge

    @Test func mergesRemoteAndLocalHitsWithoutDuplicates() throws {
        let s1 = try session("s1", title: "Alpha")
        let s2 = try session("s2", title: "Beta")
        let s3 = try session("s3", title: "Gamma", archivedAt: "2026-12-20T12:00:00Z")

        let local = [
            SessionSearchHit(session: s1, match: nil, isRemote: false),
            SessionSearchHit(session: s2, match: nil, isRemote: false),
        ]
        let remoteMatch = SessionSearchMatch(field: .message, text: "found alpha", at: [6, 5], messageID: "m9")
        let remote = [
            SessionSearchHit(session: s3, match: SessionSearchMatch(field: .title, text: "Gamma", at: [0, 5]), isRemote: true),
            SessionSearchHit(session: s1, match: remoteMatch, isRemote: true),
            SessionSearchHit(session: s1, match: nil, isRemote: true),
        ]

        let merged = SessionSearch.merge(local: local, remote: remote)
        #expect(merged.map(\.session.id) == ["s3", "s1", "s2"])
        #expect(merged[0].isArchived && merged[0].archivedLabel == Copy.List.archived)
        #expect(merged[1].isRemote && merged[1].match == remoteMatch && merged[1].messageID == "m9")
        #expect(!merged[2].isRemote && merged[2].match == nil && merged[2].archivedLabel == nil)
    }

    // MARK: - Debounce, cancellation, and searching state

    @Test @MainActor func debouncesRapidTypingAndDropsStaleInFlightReplies() async throws {
        let s1 = try session("s1", title: "Rate limits")
        let s2 = try session("s2", title: "Retry backoff")
        let helper = FakeSearchHelper { call in
            .reply(SessionSearchResponse(results: [
                SessionSearchHit(session: call.query == "abc" ? s2 : s1, match: nil, isRemote: true),
            ]))
        }

        let search = SessionSearch(helper: helper, debounceDelay: .milliseconds(80))
        search.search("a", in: [s1, s2])
        search.search("ab", in: [s1, s2])
        search.search("abc", in: [s1, s2])

        let finished = await waitUntil { !search.isSearching }
        #expect(finished)
        let calls = await helper.calls
        #expect(calls.map(\.query) == ["abc"])
        #expect(search.results.first?.session.id == "s2")
        #expect(search.results.first?.isRemote == true)

        // Late reply for "old" ignoring cancellation must not overwrite "new".
        let controlled = FakeSearchHelper { _ in .suspendIgnoringCancellation }
        let live = SessionSearch(helper: controlled, debounceDelay: .zero)
        live.search("old", in: [])
        await controlled.waitUntilCalled(query: "old")
        live.search("new", in: [])
        await controlled.waitUntilCalled(query: "new")

        let resumedNew = await controlled.resume(query: "new", with: SessionSearchResponse(results: [
            SessionSearchHit(session: s2, match: nil, isRemote: true),
        ]))
        #expect(resumedNew)
        let newArrived = await waitUntil { live.results.map(\.session.id) == ["s2"] && !live.isSearching }
        #expect(newArrived)

        let resumedOld = await controlled.resume(query: "old", with: SessionSearchResponse(
            results: [SessionSearchHit(session: s1, match: nil, isRemote: true)],
            hasMore: true,
            isIndexing: true
        ))
        #expect(resumedOld)
        try? await Task.sleep(for: .milliseconds(20))
        #expect(live.results.map(\.session.id) == ["s2"])
        #expect(!live.hasMore)
        #expect(!live.isIndexing)

        // Direct cancel() stops waiting and drops late replies.
        live.search("abort", in: [])
        await controlled.waitUntilCalled(query: "abort")
        #expect(live.isSearching)
        live.cancel()
        #expect(!live.isSearching && !live.showsSearching)
        let resumedAbort = await controlled.resume(query: "abort", with: SessionSearchResponse(
            results: [SessionSearchHit(session: s1, match: nil, isRemote: true)],
            hasMore: true,
            isIndexing: true
        ))
        #expect(resumedAbort)
        try? await Task.sleep(for: .milliseconds(20))
        #expect(live.results.isEmpty)
        #expect(!live.hasMore && !live.isIndexing)
    }

    @Test @MainActor func deinitCancelsSuspendedSearchRequest() async throws {
        final class WeakRef<T: AnyObject> {
            weak var value: T?
            init(_ value: T?) { self.value = value }
        }
        let hanging = FakeSearchHelper { _ in .suspend }
        var search: SessionSearch? = SessionSearch(helper: hanging, debounceDelay: .zero)
        let weakSearch = WeakRef(search)
        search?.search("hang", in: [])
        await hanging.waitUntilCalled(query: "hang")

        search = nil
        #expect(weakSearch.value == nil)
        let deadline = ContinuousClock.now + .seconds(60)
        while ContinuousClock.now < deadline {
            if await hanging.cancelledQueries.contains("hang") { break }
            try? await Task.sleep(for: .milliseconds(5))
        }
        let cancelled = await hanging.cancelledQueries
        #expect(cancelled.contains("hang"))
    }

    @Test @MainActor func showsSearchingOnlyAfterDelay() async throws {
        let s1 = try session("s1", title: "Slow search")
        let helper = FakeSearchHelper { _ in .suspend }
        let search = SessionSearch(helper: helper, debounceDelay: .zero, searchingDelay: .milliseconds(30))
        search.search("slow", in: [])
        await helper.waitUntilCalled(query: "slow")
        let shown = await waitUntil { search.showsSearching }
        #expect(shown)
        #expect(search.isSearching)
        await helper.resume(query: "slow", with: SessionSearchResponse(results: [
            SessionSearchHit(session: s1, match: nil, isRemote: true),
        ]))
        let cleared = await waitUntil { !search.isSearching && !search.showsSearching }
        #expect(cleared)

        let fast = FakeSearchHelper { _ in .suspend }
        let quick = SessionSearch(helper: fast, debounceDelay: .zero, searchingDelay: .seconds(10))
        quick.search("fast", in: [], immediate: true)
        await fast.waitUntilCalled(query: "fast")
        #expect(quick.isSearching && !quick.showsSearching)
        await fast.resume(query: "fast", with: SessionSearchResponse())
        let fastDone = await waitUntil { !quick.isSearching }
        #expect(fastDone)
        #expect(!quick.showsSearching)
    }

    // MARK: - 404 fallback, indexing notice, errors, and filters

    @Test @MainActor func fallsBackToLocalNoticeOn404AndKeepsOtherErrorsSeparate() async throws {
        let localSession = try session("s1", title: "Rate limits")
        let olderHelper = FakeSearchHelper { _ in
            .fail(APIError.serverError(statusCode: 404, message: "Session not found"))
        }
        let search = SessionSearch(helper: olderHelper, debounceDelay: .zero)
        search.search("rate", in: [localSession], immediate: true)

        let fellBack = await waitUntil { !search.isSearching && search.isLocalOnly }
        #expect(fellBack)
        #expect(search.notice == Copy.List.searchLocalOnly)
        #expect(search.error == nil)
        #expect(search.results.map(\.session.id) == ["s1"])
        #expect(search.results.first?.isRemote == false)

        // Subsequent queries on the same 404 helper skip remote calls.
        search.search("limits", in: [localSession], immediate: true)
        let olderCallCount = await olderHelper.calls.count
        #expect(olderCallCount == 1)

        // resetFallback allows retrying the same helper instance after an upgrade or reconnect.
        await olderHelper.setHandler { _ in
            .reply(SessionSearchResponse(results: [
                SessionSearchHit(session: localSession, match: nil, isRemote: true),
            ]))
        }
        search.resetFallback()
        #expect(!search.isLocalOnly && search.notice == nil)
        search.search("rate", in: [localSession], immediate: true)
        let recovered = await waitUntil { !search.isSearching && search.results.first?.isRemote == true }
        #expect(recovered)
        #expect(!search.isLocalOnly && search.notice == nil)
        let recoveredCallCount = await olderHelper.calls.count
        #expect(recoveredCallCount == 2)

        // A bare FastAPI "Not Found" 404 also triggers the local-only fallback notice.
        let bareNotFound = FakeSearchHelper { _ in
            .fail(APIError.serverError(statusCode: 404, message: "Not Found"))
        }
        search.setHelper(bareNotFound)
        search.search("rate", in: [localSession], immediate: true)
        let bareFellBack = await waitUntil { !search.isSearching && search.isLocalOnly }
        #expect(bareFellBack)
        #expect(search.notice == Copy.List.searchLocalOnly)
        #expect(search.error == nil)

        // A new helper clears the 404 fallback and can report is_indexing.
        let indexingHelper = FakeSearchHelper { _ in
            .reply(SessionSearchResponse(results: [], hasMore: false, isIndexing: true))
        }
        search.setHelper(indexingHelper)
        #expect(!search.isLocalOnly && !search.isIndexing && search.notice == nil)
        search.search("rate", in: [localSession], immediate: true)
        let indexed = await waitUntil { !search.isSearching && search.isIndexing }
        #expect(indexed)
        #expect(search.notice == Copy.List.searchIndexing)
        #expect(search.error == nil)

        // A non-404 error on the same helper clears isIndexing so notice does not mask error.
        await indexingHelper.setHandler { _ in
            .fail(APIError.serverError(statusCode: 500, message: "Search failed."))
        }
        search.search("rate", in: [localSession], immediate: true)
        let errored = await waitUntil { !search.isSearching && search.error != nil }
        #expect(errored)
        #expect(!search.isLocalOnly)
        #expect(!search.isIndexing)
        #expect(search.notice == nil)
        #expect(search.error == "Search failed.")
        #expect(search.results.map(\.session.id) == ["s1"])

        // setHelper(nil) clears indexing, error, and remote state.
        await indexingHelper.setHandler { _ in
            .reply(SessionSearchResponse(results: [], hasMore: false, isIndexing: true))
        }
        search.search("rate", in: [localSession], immediate: true)
        let reindexed = await waitUntil { !search.isSearching && search.isIndexing }
        #expect(reindexed)
        search.setHelper(nil)
        #expect(!search.isIndexing && search.error == nil && search.notice == nil)

        // Cancellation never sets an error or 404 fallback.
        let cancelled = FakeSearchHelper { _ in .fail(CancellationError()) }
        search.setHelper(cancelled)
        search.search("rate", in: [localSession], immediate: true)
        let cancelDone = await waitUntil { !search.isSearching }
        #expect(cancelDone)
        #expect(search.error == nil)
        #expect(!search.isLocalOnly)
    }

    @Test @MainActor func setHelperPreventsOldInFlightResponseFromPoisoningNewHelper() async throws {
        let localSession = try session("s1", title: "Rate limits")
        let staleSession = try session("stale", title: "Stale")
        let oldHelper = FakeSearchHelper { _ in .suspendIgnoringCancellation }
        let newHelper = FakeSearchHelper { _ in
            .reply(SessionSearchResponse(results: [
                SessionSearchHit(session: localSession, match: nil, isRemote: true),
            ]))
        }

        let search = SessionSearch(helper: oldHelper, debounceDelay: .zero)
        search.search("rate", in: [localSession], immediate: true)
        await oldHelper.waitUntilCalled(query: "rate")

        search.setHelper(newHelper)
        #expect(!search.isSearching && !search.isLocalOnly && !search.isIndexing)

        let resumed404 = await oldHelper.resume(query: "rate", throwing: APIError.serverError(statusCode: 404, message: "Not Found"))
        #expect(resumed404)
        try? await Task.sleep(for: .milliseconds(20))
        #expect(!search.isLocalOnly && search.notice == nil && search.error == nil)

        // Also guard against a late reply carrying stale results and isIndexing: true.
        let anotherOld = FakeSearchHelper { _ in .suspendIgnoringCancellation }
        search.setHelper(anotherOld)
        search.search("late", in: [localSession], immediate: true)
        await anotherOld.waitUntilCalled(query: "late")
        search.setHelper(newHelper)
        let resumedLate = await anotherOld.resume(query: "late", with: SessionSearchResponse(
            results: [SessionSearchHit(session: staleSession, match: nil, isRemote: true)],
            hasMore: true,
            isIndexing: true
        ))
        #expect(resumedLate)
        try? await Task.sleep(for: .milliseconds(20))
        #expect(!search.isIndexing && !search.hasMore && search.results.isEmpty)

        // New helper is actually called afterward.
        search.search("rate", in: [localSession], immediate: true)
        let usedNew = await waitUntil { !search.isSearching && search.results.first?.isRemote == true }
        #expect(usedNew)
        let newCalls = await newHelper.calls
        #expect(newCalls.count == 1)
    }

    @Test @MainActor func filtersLocalHitsByArchiveAndProjectAndReMergesSessionUpdates() async throws {
        let active = try session("s1", title: "Rate alpha", projectPath: "/work/alpha/")
        let archivedRemote = try session("s2", title: "Rate archived", archivedAt: "2026-12-20T12:00:00Z", projectPath: "/work/alpha")
        let other = try session("s3", title: "Rate beta", projectPath: "/work/beta")

        let match = SessionSearchMatch(field: .message, text: "rate", at: [0, 4], messageID: "m1")
        let helper = FakeSearchHelper { _ in
            .reply(SessionSearchResponse(results: [
                SessionSearchHit(session: active, match: match, isRemote: true),
                SessionSearchHit(session: archivedRemote, match: nil, isRemote: true),
            ]))
        }
        let search = SessionSearch(helper: helper, debounceDelay: .zero)
        search.search("rate", in: [active, other], project: "/work/alpha", includeArchived: false, immediate: true)
        let done = await waitUntil { !search.isSearching }
        #expect(done)
        let firstCalls = await helper.calls
        #expect(firstCalls == [
            FakeSearchHelper.Call(query: "rate", project: "/work/alpha", includeArchived: false, limit: SessionSearch.defaultLimit),
        ])
        #expect(search.results.map(\.session.id) == ["s1", "s2"])

        // Refreshing sessions updates matching remote hits while preserving match metadata and absent remote hits.
        let renamed = try session("s1", title: "Rate alpha renamed", projectPath: "/work/alpha")
        let added = try session("s4", title: "Rate added", projectPath: "/work/alpha")
        search.updateSessions([renamed, other, added])
        #expect(search.results.map(\.session.id) == ["s1", "s2", "s4"])
        #expect(search.results[0].session.title == "Rate alpha renamed")
        #expect(search.results[0].match == match && search.results[0].isRemote)

        // Archiving s1 drops it from remoteResults when includeArchived is false.
        let archivedActive = try session("s1", title: "Rate alpha renamed", archivedAt: "2026-12-26T00:00:00Z", projectPath: "/work/alpha")
        search.updateSessions([archivedActive, other, added])
        #expect(search.results.map(\.session.id) == ["s2", "s4"])

        // Moving s4 out of /work/alpha removes it too.
        let moved = try session("s4", title: "Rate added", projectPath: "/work/beta")
        search.updateSessions([archivedActive, other, moved])
        #expect(search.results.map(\.session.id) == ["s2"])

        // Moving a remote hit out of the active project filter drops it as well.
        let restoredActive = try session("s1", title: "Rate alpha", projectPath: "/work/alpha")
        search.search("rate", in: [restoredActive, other], project: "/work/alpha", includeArchived: false, immediate: true)
        let redone = await waitUntil { !search.isSearching }
        #expect(redone)
        let relocated = try session("s1", title: "Rate alpha", projectPath: "/work/beta")
        search.updateSessions([relocated, other])
        #expect(search.results.map(\.session.id) == ["s2"])

        // Empty query clears remote state without hitting the helper.
        search.search("  ", in: [restoredActive, archivedRemote, other], includeArchived: false)
        let totalCalls = await helper.calls.count
        #expect(totalCalls == 2)
        #expect(search.results.map(\.session.id) == ["s1", "s3"])
        #expect(!search.isIndexing)
        #expect(!search.hasMore)
    }
}
