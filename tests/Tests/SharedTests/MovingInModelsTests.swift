import Foundation
import Testing
@testable import Shared

private struct RecordedMovingInCall: Equatable, Sendable {
    let method: String
    let path: String
    let query: [String: String]
    let body: String?
}

/// Offline sender double recording requests and replaying scripted JSON or errors.
private actor FakeMovingInSender: ToolsSender, MovingInHelper {
    private(set) var calls: [RecordedMovingInCall] = []
    private var nextJSON: Data = Data("{}".utf8)
    private var nextError: Error?

    func reply(json: [String: Any]) throws {
        nextError = nil
        nextJSON = try JSONSerialization.data(withJSONObject: json)
    }

    func reply(error: Error) {
        nextError = error
    }

    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response {
        calls.append(RecordedMovingInCall(
            method: method,
            path: path,
            query: Dictionary(uniqueKeysWithValues: queryItems.map { ($0.name, $0.value ?? "") }),
            body: nil
        ))
        if let nextError { throw nextError }
        return try JSONDecoder().decode(Response.self, from: nextJSON)
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        let encoded = try JSONEncoder().encode(body)
        calls.append(RecordedMovingInCall(
            method: method,
            path: path,
            query: Dictionary(uniqueKeysWithValues: queryItems.map { ($0.name, $0.value ?? "") }),
            body: String(decoding: encoded, as: UTF8.self)
        ))
        if let nextError { throw nextError }
        return try JSONDecoder().decode(Response.self, from: nextJSON)
    }
}

struct ImportedWorkTests {
    @Test func decodesContractExampleAndRoundTrips() throws {
        let snapshot = try Made.decode(ImportsSnapshot.self, [
            "total": 1482,
            "scanned_at": "2026-12-26T02:10:00Z",
            "is_scanning": false,
            "sources": [
                ["id": "claude", "count": 910, "error": NSNull()],
                ["id": "t3code", "count": 0, "error": "Couldn’t read T3 Code data on this Mac."],
            ],
            "groups": [[
                "project": "/Users/sam/Developer/harbor-api",
                "name": "harbor-api",
                "items": [[
                    "id": "imp_7f3a1c",
                    "source": "claude",
                    "source_id": "9a1c-uuid",
                    "title": "Fix retry backoff on 429",
                    "updated_at": "2026-12-24T19:02:00Z",
                    "message_count": 48,
                    "resume_kind": "native",
                    "summary": "Debugged 429 retry loop in client.py.",
                    "existing_session_id": NSNull(),
                    "source_path": "/Users/sam/.claude/projects/-Users-sam-Developer-harbor-api/9a1c.jsonl",
                ]],
            ]],
        ])

        #expect(snapshot.total == 1482)
        #expect(snapshot.hasBeenScanned)
        #expect(!snapshot.isScanning)
        #expect(snapshot.canLoadMore())
        #expect(snapshot.sourceErrors.count == 1)
        #expect(snapshot.sourceErrors[0].displayName == "T3 Code")
        #expect(snapshot.groups.count == 1)

        let item = snapshot.items[0]
        #expect(item.id == "imp_7f3a1c")
        #expect(item.source == .claude)
        #expect(item.project == "/Users/sam/Developer/harbor-api")
        #expect(item.projectName == "harbor-api")
        #expect(item.canNativeResume)
        #expect(item.resumeLabel == Copy.MovingIn.importNativeResume)
        #expect(item.actionTitle == Copy.MovingIn.importContinue)
        #expect(item.selectedLine() == "Selected: Fix retry backoff on 429, 48 messages, Claude Code")
        #expect(item.footerNote() == "Opens in ~/Developer/harbor-api using claude --resume 9a1c-uuid.")
        #expect(item.footerNote(inCopy: true) == Copy.MovingIn.importFooterCopy)
        #expect(item.safeSourceFileURL?.isFileURL == true)

        let encoded = try JSONEncoder().encode(snapshot)
        let roundTripped = try JSONDecoder().decode(ImportsSnapshot.self, from: encoded)
        #expect(roundTripped == snapshot)
    }

    @Test func handlesMissingMalformedAndUnknownImportFieldsKindly() throws {
        let empty = try Made.decode(ImportsSnapshot.self, [:])
        #expect(empty.total == 0)
        #expect(!empty.hasBeenScanned)
        #expect(empty.groups.isEmpty)
        #expect(!empty.canLoadMore())

        let noisy = try Made.decode(ImportsSnapshot.self, [
            "total": -5,
            "sources": [
                ["id": "", "count": 4],
                ["id": "future_tool", "count": -2, "error": "  "],
                42,
            ],
            "groups": [[
                "project": "/Users/sam/Developer/app",
                "items": [
                    ["title": "Missing ID is dropped"],
                    [
                        "id": "imp_1",
                        "source": "future_tool",
                        "source_id": "abc",
                        "title": "  ",
                        "message_count": -10,
                        "resume_kind": "teleport",
                        "existing_session_id": "  ",
                        "source_path": "relative/path.jsonl",
                    ],
                ],
            ]],
        ])

        #expect(noisy.total == 0)
        #expect(noisy.sources.count == 1)
        #expect(noisy.sources[0].kind == .unknown)
        #expect(noisy.sources[0].displayName == "future_tool")
        #expect(noisy.sources[0].count == 0)
        #expect(noisy.sources[0].error == nil)

        let item = noisy.items[0]
        #expect(item.source == .unknown)
        #expect(item.sourceKey == "future_tool")
        #expect(item.title == "abc")
        #expect(item.messageCount == 0)
        #expect(item.resumeKind == .unknown)
        #expect(!item.canNativeResume)
        #expect(item.resumeLabel == Copy.MovingIn.importSummaryResume)
        #expect(item.footerNote() == Copy.MovingIn.importFooterSummary)
        #expect(item.safeSourceFileURL == nil)

        let reencoded = try JSONDecoder().decode(ImportedConversation.self, from: JSONEncoder().encode(item))
        #expect(reencoded.sourceKey == "future_tool")
        #expect(reencoded.source == .unknown)
    }

    @Test func codexNativeAndAlreadyImportedCopyExplainBehaviorHonestly() {
        let codex = ImportedConversation(
            id: "imp_codex",
            source: .codex,
            sourceID: "thread-9",
            title: "Add cursor pagination",
            project: "/Users/sam/Developer/harbor-api",
            messageCount: 19,
            resumeKind: .native
        )
        #expect(codex.footerNote() == "Opens in ~/Developer/harbor-api using thread/resume. Earlier turns stay in Codex until your next reply.")

        let existing = ImportedConversation(
            id: "imp_done",
            source: .claude,
            sourceID: "old-uuid",
            title: "Clean up date parser",
            project: "/Users/sam/Developer/fieldnotes",
            messageCount: 14,
            resumeKind: .native,
            existingSessionID: "sess-1"
        )
        #expect(existing.isAlreadyImported)
        #expect(!existing.canNativeResume)
        #expect(existing.resumeLabel == Copy.MovingIn.importAlreadyImported)
        #expect(existing.actionTitle == Copy.MovingIn.importOpenSession)
    }

    @Test func decodesContinueAndClearResponsesKindly() throws {
        let wrapped = try Made.decode(ImportContinueResponse.self, [
            "session_id": "sess-42",
            "already_existed": true,
            "resume_kind": "summary",
            "fallback_note": "Original file moved.",
        ])
        #expect(wrapped.sessionID == "sess-42")
        #expect(wrapped.alreadyExisted)
        #expect(wrapped.resumeKind == .summary)
        #expect(wrapped.fallbackNote == "Original file moved.")

        let bareSession = try Made.decode(ImportContinueResponse.self, [
            "id": "sess-42",
            "title": "sess-42",
            "model_id": "m",
            "workspace_path": "/Users/sam/Developer/fieldnotes",
            "mode": "agent",
            "reasoning_effort": "medium",
            "context_length": 32768,
            "auto_approve": false,
            "status": "idle",
            "created_at": "2026-12-25T12:00:00Z",
            "updated_at": "2026-12-25T12:00:00Z",
            "message_count": 2,
        ])
        #expect(bareSession.sessionID == "sess-42")
        #expect(bareSession.session?.id == "sess-42")

        let flatWithMeta = try Made.decode(ImportContinueResponse.self, [
            "id": "sess-99",
            "title": "sess-99",
            "model_id": "m",
            "workspace_path": "/Users/sam/Developer/fieldnotes",
            "mode": "agent",
            "reasoning_effort": "medium",
            "context_length": 32768,
            "auto_approve": false,
            "status": "idle",
            "created_at": "2026-12-25T12:00:00Z",
            "updated_at": "2026-12-25T12:00:00Z",
            "message_count": 2,
            "already_existed": true,
            "resume_kind": "summary",
            "fallback_note": "Original file moved.",
        ])
        #expect(flatWithMeta.session?.id == "sess-99")
        #expect(flatWithMeta.sessionID == "sess-99")
        #expect(flatWithMeta.alreadyExisted)
        #expect(flatWithMeta.resumeKind == .summary)
        #expect(flatWithMeta.fallbackNote == "Original file moved.")

        let resumeOnly = try Made.decode(ImportContinueResponse.self, ["resume_kind": "summary"])
        #expect(resumeOnly.session == nil)
        #expect(resumeOnly.sessionID == nil)
        #expect(resumeOnly.resumeKind == .summary)

        let cleared = try Made.decode(ImportClearResponse.self, [:])
        #expect(!cleared.cleared)
        #expect(cleared.deletedCount == 0)

        let malformedClear = try Made.decode(ImportClearResponse.self, ["cleared": "no"])
        #expect(!malformedClear.cleared)
    }

    @Test func nativeResumeRequiresCommandAndFolder() {
        let piNative = ImportedConversation(
            id: "imp_pi",
            source: .pi,
            sourceID: "pi-1",
            title: "Notes",
            project: "/Users/sam/Developer/app",
            resumeKind: .native
        )
        #expect(!piNative.canNativeResume)
        #expect(piNative.resumeLabel == Copy.MovingIn.importSummaryResume)
        #expect(piNative.footerNote() == Copy.MovingIn.importFooterSummary)

        let t3Native = ImportedConversation(
            id: "imp_t3",
            source: .t3code,
            sourceID: "t3-1",
            title: "OAuth notes",
            project: "/Users/sam/Developer/app",
            resumeKind: .native
        )
        #expect(!t3Native.canNativeResume)
        #expect(t3Native.resumeLabel == Copy.MovingIn.importSummaryResume)
        #expect(t3Native.footerNote() == Copy.MovingIn.importFooterSummary)

        let noFolderClaude = ImportedConversation(
            id: "imp_nofolder",
            source: .claude,
            sourceID: "abc",
            title: "Fix",
            project: "",
            resumeKind: .native
        )
        #expect(!noFolderClaude.canNativeResume)
        #expect(noFolderClaude.resumeLabel == Copy.MovingIn.importSummaryResume)
        #expect(noFolderClaude.footerNote() == Copy.MovingIn.importFooterSummary)
    }

    @Test func paginationStopsAtEndAndKeepsServerFilteredPaging() throws {
        let page1Items = (0..<50).map { index in
            ImportedConversation(id: "p_\(index)", source: .claude, title: "Retry \(index)", project: "/work/app")
        }
        let page2Items = (50..<100).map { index in
            ImportedConversation(id: "p_\(index)", source: .claude, title: "Retry \(index)", project: "/work/app")
        }

        let page2 = try Made.decode(ImportsSnapshot.self, [
            "total": 100,
            "offset": 50,
            "limit": 50,
            "groups": [[
                "project": "/work/app",
                "name": "app",
                "items": page2Items.map { ["id": $0.id, "source": "claude", "title": $0.title] },
            ]],
        ])
        #expect(!page2.hasMore)
        #expect(!page2.canLoadMore(loadedCount: 100))

        var model = ImportListModel(items: page1Items, total: 100, pageSize: 50)
        #expect(model.hasMoreFromHelper)
        model.mergePage(page2, replacing: false)
        #expect(model.items.count == 100)
        #expect(!model.hasMoreFromHelper)

        // Empty page terminates paging even when total exceeds loaded items.
        let emptyFinal = try Made.decode(ImportsSnapshot.self, [
            "total": 100,
            "offset": 50,
            "limit": 50,
            "groups": [],
        ])
        #expect(!emptyFinal.hasMore)
        model.mergePage(emptyFinal, replacing: false)
        #expect(!model.hasMoreFromHelper)

        // Explicit has_more: false is not overridden when count < total.
        let explicitEnd = try Made.decode(ImportsSnapshot.self, [
            "total": 120,
            "offset": 0,
            "limit": 50,
            "has_more": false,
            "groups": [[
                "project": "/work/app",
                "items": page1Items.map { ["id": $0.id, "source": "claude", "title": $0.title] },
            ]],
        ])
        #expect(!explicitEnd.hasMore)
        #expect(!explicitEnd.canLoadMore(loadedCount: 50))
        model.mergePage(explicitEnd, replacing: true)
        #expect(!model.hasMoreFromHelper)

        // Server-filtered pages keep paging until the local query diverges.
        let filteredPage = try Made.decode(ImportsSnapshot.self, [
            "total": 120,
            "offset": 0,
            "limit": 50,
            "has_more": true,
            "groups": [[
                "project": "/work/app",
                "count": 342,
                "items": page1Items.map { ["id": $0.id, "source": "claude", "title": $0.title] },
            ]],
        ])
        model.setQuery("retry")
        model.mergePage(filteredPage, replacing: true)
        #expect(model.hasMoreFromHelper)
        model.setQuery("retry 49")
        #expect(!model.hasMoreFromHelper)
    }

    @Test func preservesGroupCountsClampsSelectionAndSeparatesEmptyProjectPaths() {
        let withCount = ImportedProjectGroup(
            project: "/Users/sam/Developer/harbor-api",
            name: "harbor-api",
            items: [
                ImportedConversation(id: "g1", source: .claude, title: "One", project: "/Users/sam/Developer/harbor-api"),
            ],
            totalCount: 342
        )
        let emptyPathItem = ImportedConversation(id: "e1", source: .pi, title: "Loose", project: "", projectName: "notes")
        let realNotesItem = ImportedConversation(id: "r1", source: .codex, title: "Real", project: "notes", projectName: "notes")
        let snapshot = ImportsSnapshot(
            total: 344,
            groups: [
                withCount,
                ImportedProjectGroup(project: "", name: "notes", items: [emptyPathItem]),
                ImportedProjectGroup(project: "notes", name: "notes", items: [realNotesItem]),
            ]
        )

        var model = ImportListModel(snapshot: snapshot, pageSize: 50)
        #expect(model.groups.count == 3)
        #expect(model.groups.first { $0.project == "/Users/sam/Developer/harbor-api" }?.displayCount == 342)
        #expect(model.groups.first { $0.project == "" }?.items.first?.project == "")
        #expect(model.groups.first { $0.project == "notes" }?.items.first?.project == "notes")

        model.setQuery("One")
        #expect(model.groups.first?.displayCount == 1)
    }

    @Test func filtersGroupsPagesAndSelectsAcrossMoreThanTwoHundredItems() {
        let projects = [
            "/Users/sam/Developer/alpha",
            "/Users/sam/Developer/beta",
            "/Users/sam/Developer/gamma",
            "/Users/sam/Developer/delta",
            "/Users/sam/Developer/epsilon",
        ]
        let sources: [ImportSource] = [.claude, .codex, .pi, .t3code]
        let items: [ImportedConversation] = (0..<240).map { index in
            let day = (index % 28) + 1
            let hour = index % 24
            let updated = String(format: "2026-12-%02dT%02d:00:00Z", day, hour)
            let source = sources[index % sources.count]
            let project = projects[index % projects.count]
            return ImportedConversation(
                id: "imp_\(index)",
                source: source,
                sourceID: "src-\(index)",
                title: index == 123 ? "Fix retry backoff on 429" : "Conversation \(index)",
                project: project,
                updatedAt: updated,
                messageCount: (index % 50) + 1,
                resumeKind: (source == .claude || source == .codex) ? .native : .summary,
                summary: index == 123 ? "Adjusted retry delay in client.py" : "Notes for task \(index)"
            )
        }

        var model = ImportListModel(items: items, total: 300, scannedAt: "2026-12-26T02:00:00Z", pageSize: 50)
        #expect(model.state() == .ready)
        #expect(model.filteredItems.count == 240)
        #expect(model.groups.count == 5)
        #expect(model.visibleItems.count == 50)
        #expect(model.hasMoreLocal)
        #expect(model.hasMoreFromHelper)

        model.showMore()
        #expect(model.visibleItems.count == 100)

        // Move selection in visible grouped order and clamp at the rendered page boundary.
        model.moveSelection(offset: 1)
        let firstID = model.selectedID
        #expect(firstID == model.visibleItems.first?.id)
        model.moveSelection(offset: 1)
        #expect(model.selectedID == model.visibleItems[1].id)
        model.moveSelection(offset: -1)
        #expect(model.selectedID == firstID)
        model.moveSelection(offset: 500)
        #expect(model.selectedID == model.visibleItems.last?.id)
        #expect(model.selectedID != model.groupedDisplayItems.last?.id)

        // Multi-word query narrows across title and project name and clears hidden selection.
        model.setQuery("retry delta")
        #expect(model.filteredItems.map(\.id) == ["imp_123"])
        #expect(model.selectedItem == nil)
        model.select("imp_123")
        #expect(model.selectedItem?.id == "imp_123")

        // Source filter hides mismatching selection.
        model.setSourceFilter(.codex)
        #expect(model.state() == .noMatch)
        #expect(model.selectedItem == nil)
        model.setQuery("")
        #expect(model.filteredItems.count == 60)
        #expect(model.filteredItems.allSatisfy { $0.source == .codex })

        // Marking continued flips row state immediately.
        model.markContinued(importID: "imp_123", sessionID: "sess-123")
        model.setSourceFilter(nil)
        #expect(model.items.first { $0.id == "imp_123" }?.existingSessionID == "sess-123")

        // Appending deduplicates overlapping IDs and updates in place.
        let updated123 = ImportedConversation(
            id: "imp_123",
            source: .t3code,
            sourceID: "src-123",
            title: "Fix retry backoff updated",
            project: projects[3],
            updatedAt: "2026-12-28T23:00:00Z",
            messageCount: 52,
            resumeKind: .summary
        )
        let brandNew = ImportedConversation(
            id: "imp_240",
            source: .pi,
            sourceID: "src-240",
            title: "New pi chat",
            project: projects[0],
            updatedAt: "2026-12-28T22:00:00Z",
            messageCount: 5,
            resumeKind: .summary
        )
        model.mergePage(
            ImportsSnapshot(total: 300, scannedAt: "2026-12-26T03:00:00Z", groups: [ImportedProjectGroup(project: projects[0], items: [updated123, brandNew])]),
            replacing: false
        )
        #expect(model.items.count == 241)
        #expect(model.items.first { $0.id == "imp_123" }?.title == "Fix retry backoff updated")

        // Clear resets list and selection.
        model.clearIndex()
        #expect(model.items.isEmpty)
        #expect(model.state() == .empty)
        #expect(model.state(isReachable: false) == .unreachable)

        // Device capabilities.
        let mac = ImportListModel.Capabilities.forDevice(.mac)
        #expect(mac.canScan && mac.canClearIndex && mac.canContinue && mac.macOnlyNote == nil)
        let phone = ImportListModel.Capabilities.forDevice(.phone)
        #expect(!phone.canScan && !phone.canClearIndex && phone.canContinue && phone.macOnlyNote == Copy.MovingIn.macOnly)
        let offline = ImportListModel.Capabilities.forDevice(.phone, isReachable: false)
        #expect(!offline.canScan && !offline.canClearIndex && !offline.canContinue)
    }
}

struct TrackerWorkTests {
    @Test func decodesAdaptersSanitizesURLsAndBuildsLabels() throws {
        let snapshot = try Made.decode(HostsSnapshot.self, [
            "hosts": [
                [
                    "id": "gitlab",
                    "name": "GitLab",
                    "priority": 2,
                    "supports_issues": true,
                    "supports_pull_requests": true,
                    "auth_kind": "cli",
                    "auth_state": "signed_in",
                    "signed_in": true,
                    "account": "sam",
                    "cli": "glab",
                    "url": "https://user:secret@gitlab.example.com/team?token=abc#top",
                ],
                [
                    "id": "linear",
                    "name": "Linear",
                    "priority": 3,
                    "supports_issues": true,
                    "supports_pull_requests": false,
                    "auth_kind": "oauth",
                    "auth_state": "waiting",
                    "signed_in": false,
                ],
                [
                    "id": "bitbucket",
                    "name": "Bitbucket",
                    "priority": 5,
                    "supports_issues": true,
                    "supports_pull_requests": true,
                    "auth_kind": "token",
                    "has_token": true,
                    "issues_enabled": false,
                ],
                [
                    "id": "future_tracker",
                    "auth_kind": "magic_link",
                    "auth_state": "beam_in",
                    "supports_issues": true,
                ],
                ["name": "Dropped without ID"],
            ],
        ])

        #expect(snapshot.hosts.count == 4)
        let gitlab = snapshot.hosts[0]
        #expect(gitlab.url == "https://gitlab.example.com/team")
        #expect(gitlab.statusLabel == "Signed in as sam")
        #expect(gitlab.capabilityLabel == Copy.MovingIn.trackersCapIssuesAndPRs)

        let linear = snapshot.hosts[1]
        #expect(linear.isPureTracker)
        #expect(linear.statusLabel == Copy.MovingIn.trackersWaitingSignIn)
        #expect(linear.capabilityLabel == Copy.MovingIn.trackersCapIssuesOnly)

        let bitbucket = snapshot.hosts[2]
        #expect(bitbucket.capabilityLabel == Copy.MovingIn.trackersBitbucketNoIssues)
        #expect(bitbucket.statusLabel == Copy.MovingIn.trackersKeySaved)

        let future = snapshot.hosts[3]
        #expect(future.authKind == .unknown)
        #expect(future.authState == .unknown)
        #expect(!future.isConnected)
    }

    @Test func tokenRequestRedactsSecretEverywhereAndEncodesClearExclusively() throws {
        let save = TrackerTokenRequest.save("  super-secret-value  ", account: " sam ", url: "https://user:pw@jira.example.com?a=1#frag")
        #expect(!String(describing: save).contains("super-secret-value"))
        #expect(!String(reflecting: save).contains("super-secret-value"))
        let mirrorText = Mirror(reflecting: save).children.map { "\($0.label ?? "")=\($0.value)" }.joined(separator: " ")
        #expect(!mirrorText.contains("super-secret-value"))
        #expect(!String(describing: save).contains("pw"))
        #expect(!String(describing: save).contains("a=1"))
        let saveJSON = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(save)) as? [String: Any])
        #expect(saveJSON["token"] as? String == "super-secret-value")
        #expect(saveJSON["account"] as? String == "sam")
        #expect(saveJSON["url"] as? String == "https://jira.example.com")

        let clear = TrackerTokenRequest.clear
        let clearJSON = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(clear)) as? [String: Any])
        #expect(clearJSON["clear"] as? Bool == true)
        #expect(clearJSON["token"] == nil)

        let tokenReply = try Made.decode(TrackerTokenResponse.self, ["has_token": true, "account": "sam"])
        #expect(tokenReply.hasToken && tokenReply.signedIn && tokenReply.account == "sam")

        let wrappedSignIn = try Made.decode(TrackerSignInResponse.self, ["sign_in": ["state": "waiting", "on": "mac", "link": "https://linear.app"]])
        #expect(wrappedSignIn.adapter == nil)
        #expect(wrappedSignIn.signIn?.state == "waiting")

        let bareSignIn = try Made.decode(TrackerSignInResponse.self, ["state": "failed", "line": "Timed out."])
        #expect(bareSignIn.signIn?.hasFailed == true)

        let fullSignIn = try Made.decode(TrackerSignInResponse.self, ["id": "linear", "auth_kind": "oauth", "sign_in": ["state": "waiting"]])
        #expect(fullSignIn.adapter?.id == "linear")
        #expect(fullSignIn.signIn?.state == "waiting")
    }

    @Test func trackerBindingSeparatesHostAndTrackerAndEncodesExplicitClears() throws {
        let binding = try Made.decode(TrackerBinding.self, [
            "host_kind": "github",
            "host_account": "sam",
            "host_url": "https://u:p@github.com/org?k=v",
            "tracker_kind": "linear",
            "tracker_project": "LIN",
            "tracker_url": "https://linear.app/team",
            "tracker_account": "sam@example.com",
        ])
        #expect(binding.hasSeparateTracker)
        #expect(binding.effectiveIssueTracker == "linear")
        #expect(binding.hostURL == "https://github.com/org")
        #expect(binding.trackerOriginChanged(to: "https://other.example.com"))
        #expect(!binding.trackerOriginChanged(to: "https://linear.app/other-team"))

        let fallback = TrackerBinding(hostKind: "gitlab")
        #expect(!fallback.hasSeparateTracker)
        #expect(fallback.effectiveIssueTracker == "gitlab")

        let patch = TrackerBindingUpdate(
            clearHostURL: true,
            trackerKind: "jira",
            trackerProject: "   ",
            trackerURL: "https://user:pw@jira.example.com?token=abc#frag"
        )
        let patchJSON = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(patch)) as? [String: Any])
        #expect(patchJSON["tracker_kind"] as? String == "jira")
        #expect(patchJSON["tracker_project"] == nil)
        #expect(patchJSON["tracker_url"] as? String == "https://jira.example.com")
        #expect(patchJSON["host_url"] is NSNull)
        #expect(patchJSON["host_kind"] == nil)
    }

    @Test func decodesNumericAndStringTrackerIssuesAndDefaultsTaintTrue() throws {
        let list = try Made.decode(TrackerIssueListResponse.self, [
            "tracker": "linear",
            "page": 0,
            "has_more": true,
            "issues_enabled": true,
            "issues": [
                ["key": "LIN-42", "title": "Fix retry loop", "url": "https://linear.app/team/issue/LIN-42", "linked_pr_url": "https://github.com/org/repo/pull/9"],
                ["number": 108, "title": "Add docs", "url": "http://insecure.example.com/108", "tainted": false],
                ["title": "Missing key and number is dropped"],
            ],
        ])
        #expect(list.page == 1)
        #expect(list.hasMore)
        #expect(list.issues.count == 2)
        #expect(list.issues[0].key == "LIN-42")
        #expect(list.issues[0].tainted)
        #expect(list.issues[0].safeLinkedPRURL != nil)
        #expect(list.issues[1].key == "108")
        #expect(list.issues[1].number == 108)
        #expect(!list.issues[1].tainted)
        #expect(list.issues[1].safeURL == nil)

        let linkReply = try Made.decode(LinkPullRequestResponse.self, ["pr_url": "https://github.com/org/repo/pull/9", "issue": "LIN-42"])
        #expect(!linkReply.linked)
        #expect(linkReply.safeURL != nil)

        let emptyLink = try Made.decode(LinkPullRequestResponse.self, [:])
        #expect(!emptyLink.linked)
        let malformedLink = try Made.decode(LinkPullRequestResponse.self, ["linked": "no"])
        #expect(!malformedLink.linked)
        let confirmedLink = try Made.decode(LinkPullRequestResponse.self, ["linked": true, "pr_url": "https://github.com/org/repo/pull/9"])
        #expect(confirmedLink.linked)
    }

    @Test func trackerAdapterSurfacesErrorsAndExcludesBrokenTokenAdaptersFromConnected() throws {
        let brokenToken = try Made.decode(TrackerAdapter.self, [
            "id": "jira",
            "auth_kind": "token",
            "has_token": true,
            "signed_in": false,
            "auth_state": "error",
            "detail": "Key expired.",
        ])
        #expect(!brokenToken.isConnected)
        #expect(brokenToken.statusLabel == "Key expired.")

        let signedOutToken = try Made.decode(TrackerAdapter.self, [
            "id": "jira",
            "auth_kind": "token",
            "has_token": true,
            "auth_state": "signed_out",
        ])
        #expect(!signedOutToken.isConnected)
        #expect(signedOutToken.statusLabel == Copy.MovingIn.trackersKeyMissing)

        let cliError = try Made.decode(TrackerAdapter.self, [
            "id": "gitlab",
            "auth_kind": "cli",
            "signed_in": true,
            "auth_state": "error",
            "account": "sam",
            "detail": "Key expired.",
        ])
        #expect(!cliError.isConnected)
        #expect(cliError.statusLabel == "Key expired.")

        let cliErrorNoDetail = try Made.decode(TrackerAdapter.self, [
            "id": "gitlab",
            "auth_kind": "cli",
            "signed_in": true,
            "auth_state": "error",
        ])
        #expect(!cliErrorNoDetail.isConnected)
        #expect(cliErrorNoDetail.statusLabel == Copy.MovingIn.trackersError)

        let unavailable = try Made.decode(TrackerAdapter.self, [
            "id": "gitlab",
            "auth_kind": "cli",
            "signed_in": true,
            "auth_state": "unavailable",
        ])
        #expect(!unavailable.isConnected)
        #expect(unavailable.statusLabel == Copy.MovingIn.trackersUnavailable)

        let decodedMismatch = try Made.decode(TrackerAdapter.self, [
            "id": "linear",
            "auth_state": "signed_in",
            "signed_in": false,
        ])
        let initMismatch = TrackerAdapter(id: "linear", authState: .signedIn, signedIn: false)
        #expect(decodedMismatch.signedIn == initMismatch.signedIn)
        #expect(decodedMismatch.authState == initMismatch.authState)

        let grouped = TrackerListModel(adapters: [brokenToken, signedOutToken])
        #expect(grouped.groups.map(\.kind) == [.available])
    }

    @Test func trackerListModelGroupsRanksFiltersAndChecksDeviceCapabilities() {
        let adapters = [
            TrackerAdapter(id: "azure_devops", name: "Azure DevOps", priority: 6, supportsIssues: true, supportsPullRequests: true, authKind: .cli),
            TrackerAdapter(id: "jira", name: "Jira", priority: 4, supportsIssues: true, supportsPullRequests: false, authKind: .token, authState: .error, detail: "Check key."),
            TrackerAdapter(id: "linear", name: "Linear", priority: 3, supportsIssues: true, supportsPullRequests: false, authKind: .oauth, authState: .waiting),
            TrackerAdapter(id: "gitlab", name: "GitLab", priority: 2, supportsIssues: true, supportsPullRequests: true, authKind: .cli, signedIn: true, account: "sam", cli: "glab"),
            TrackerAdapter(id: "bitbucket", name: "Bitbucket", priority: 5, supportsIssues: true, supportsPullRequests: true, authKind: .token, url: "https://bitbucket.org/org/repo"),
        ]

        var model = TrackerListModel(adapters: adapters)
        #expect(model.groups.map(\.kind) == [.connected, .available])
        #expect(model.groups[0].adapters.map(\.id) == ["gitlab"])
        #expect(model.groups[1].adapters.map(\.id) == ["jira", "linear", "bitbucket", "azure_devops"])

        model.moveSelection(offset: 1)
        #expect(model.selectedID == "gitlab")
        model.moveSelection(offset: 1)
        #expect(model.selectedID == "jira")

        model.setFilter(.pullRequests)
        #expect(model.selectedAdapter == nil)
        #expect(model.filteredAdapters.map(\.id) == ["gitlab", "bitbucket", "azure_devops"])

        model.setFilter(.all)
        model.setQuery("bitbucket.org")
        #expect(model.filteredAdapters.map(\.id) == ["bitbucket"])

        let phone = TrackerListModel.Capabilities.forDevice(.phone)
        #expect(!phone.canSignInCLI && !phone.canSignInOAuth && !phone.canSaveToken && !phone.canBindProject && phone.canLinkPR)
        #expect(!phone.canManageAuth(for: adapters[0]))
        let mac = TrackerListModel.Capabilities.forDevice(.mac)
        #expect(mac.canManageAuth(for: adapters[0]) && mac.canManageAuth(for: adapters[1]) && mac.canManageAuth(for: adapters[2]))
    }
}

struct MovingInCallsTests {
    @Test func routesQueryItemsAndBodiesMatchContract() async throws {
        let sender = FakeMovingInSender()

        try await sender.reply(json: ["total": 0, "sources": [], "groups": []])
        _ = try await sender.fetchImports(query: " retry ", source: .claude, offset: -5, limit: 500)
        _ = try await sender.scanImports()
        try await sender.reply(json: ["session_id": "s1"])
        _ = try await sender.continueImport(id: "imp_1")
        try await sender.reply(json: ["cleared": true, "deleted_count": 3])
        _ = try await sender.clearImportIndex()
        try await sender.reply(json: ["hosts": []])
        _ = try await sender.fetchHosts()
        try await sender.reply(json: ["state": "waiting"])
        _ = try await sender.signInHost(id: "linear")
        try await sender.reply(json: ["id": "linear"])
        _ = try await sender.cancelHostSignIn(id: "linear")
        try await sender.reply(json: ["has_token": true, "signed_in": true])
        _ = try await sender.saveHostToken(id: "jira", TrackerTokenRequest(token: "  tok-1  ", account: " sam ", url: "https://u:p@jira.example.com?k=v"))
        try await sender.reply(json: ["tracker_kind": "linear"])
        _ = try await sender.updateTrackerBinding(
            TrackerBindingUpdate(trackerKind: "linear", trackerProject: "   ", trackerURL: "https://u:p@linear.app/team?k=v"),
            path: "/work/app"
        )
        try await sender.reply(json: ["issues": [], "page": 1, "has_more": false])
        _ = try await sender.fetchTrackerIssues(path: "/work/app", tracker: "linear", query: "429", state: "open", page: 0)
        try await sender.reply(json: ["key": "LIN-1", "title": "Bug"])
        _ = try await sender.createTrackerIssue(TrackerIssueDraft(path: "/work/app", title: "Bug", tracker: "linear"))
        _ = try await sender.updateTrackerIssue(number: "LIN-1", TrackerIssueChange(path: "/work/app", state: "closed", tracker: "linear"))
        try await sender.reply(json: ["linked": true, "url": "https://github.com/org/repo/pull/5"])
        _ = try await sender.linkPullRequest(
            issueNumber: "LIN-1",
            LinkPullRequestRequest(path: "/work/app", prURL: "https://u:p@github.com/org/repo/pull/5?k=v#top", tracker: "linear")
        )

        let calls = await sender.calls
        #expect(calls.count == 13)
        #expect(calls[0] == RecordedMovingInCall(method: "GET", path: "/api/imports", query: ["offset": "0", "limit": "200", "q": "retry", "source": "claude"], body: nil))
        #expect(calls[1].method == "POST" && calls[1].path == "/api/imports/scan")
        #expect(calls[2].method == "POST" && calls[2].path == "/api/imports/imp_1/continue")
        #expect(calls[3].method == "DELETE" && calls[3].path == "/api/imports/index")
        #expect(calls[4].method == "GET" && calls[4].path == "/api/hosts")
        #expect(calls[5].method == "POST" && calls[5].path == "/api/hosts/linear/sign-in")
        #expect(calls[6].method == "DELETE" && calls[6].path == "/api/hosts/linear/sign-in")
        #expect(calls[7].method == "POST" && calls[7].path == "/api/hosts/jira/token")
        let tokenBody = try #require(calls[7].body.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] })
        #expect(tokenBody["token"] as? String == "tok-1")
        #expect(tokenBody["account"] as? String == "sam")
        #expect(tokenBody["url"] as? String == "https://jira.example.com")
        #expect(calls[8].method == "PATCH" && calls[8].path == "/api/project" && calls[8].query["path"] == "/work/app")
        let bindingBody = try #require(calls[8].body.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] })
        #expect(bindingBody["tracker_kind"] as? String == "linear")
        #expect(bindingBody["tracker_url"] as? String == "https://linear.app/team")
        #expect(bindingBody["tracker_project"] == nil)
        #expect(calls[9] == RecordedMovingInCall(method: "GET", path: "/api/project/issues", query: ["path": "/work/app", "state": "open", "page": "1", "q": "429", "tracker": "linear"], body: nil))
        #expect(calls[10].method == "POST" && calls[10].path == "/api/project/issues")
        let createBody = try #require(calls[10].body.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] })
        #expect(createBody["title"] as? String == "Bug" && createBody["tracker"] as? String == "linear")
        #expect(calls[11].method == "PATCH" && calls[11].path == "/api/project/issues/LIN-1")
        let updateBody = try #require(calls[11].body.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] })
        #expect(updateBody["state"] as? String == "closed" && updateBody["tracker"] as? String == "linear")
        #expect(calls[12].method == "POST" && calls[12].path == "/api/project/issues/LIN-1/link-pr")
        let linkBody = try #require(calls[12].body.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] })
        #expect(linkBody["pr_url"] as? String == "https://github.com/org/repo/pull/5")
        #expect(linkBody["tracker"] as? String == "linear")
    }

    @Test func distinguishesOlderHelper404FlagsFromEntity404AndOtherErrors() async throws {
        let sender = FakeMovingInSender()

        await sender.reply(error: APIError.serverError(statusCode: 404, message: "Not Found"))
        #expect(try await sender.fetchImportsStatus() == ImportsSnapshotResult(snapshot: nil, isSupported: false))
        #expect(try await sender.fetchHostsStatus() == HostsSnapshotResult(snapshot: nil, isSupported: false))
        #expect(try await sender.continueImportStatus(id: "imp_1") == ImportContinueResult(response: nil, isSupported: false, fileMissing: false))
        #expect(try await sender.fetchTrackerIssuesStatus(path: "/work/app") == TrackerIssuesResult(response: nil, isSupported: false))
        #expect(try await sender.linkPullRequestStatus(issueNumber: "LIN-1", LinkPullRequestRequest(path: "/work/app", prURL: "https://github.com/org/repo/pull/1")) == LinkPullRequestResult(response: nil, isSupported: false))

        await sender.reply(error: APIError.serverError(statusCode: 405, message: "Method Not Allowed"))
        #expect(try await sender.fetchImportsStatus().isSupported == false)
        #expect(try await sender.fetchHostsStatus().isSupported == false)
        #expect(try await sender.continueImportStatus(id: "imp_1").isSupported == false)

        await sender.reply(error: APIError.serverError(statusCode: 404, message: "Source file no longer exists."))
        #expect(try await sender.continueImportStatus(id: "imp_1") == ImportContinueResult(response: nil, isSupported: true, fileMissing: true))
        await sender.reply(error: APIError.serverError(statusCode: 404, message: "Import not found."))
        await #expect(throws: APIError.self) {
            _ = try await sender.continueImportStatus(id: "imp_stale")
        }
        await sender.reply(error: APIError.serverError(statusCode: 404, message: "Session not found"))
        await #expect(throws: APIError.self) {
            _ = try await sender.continueImportStatus(id: "imp_missing")
        }
        await sender.reply(error: APIError.serverError(statusCode: 404, message: "Issue not found."))
        await #expect(throws: APIError.self) {
            _ = try await sender.linkPullRequestStatus(issueNumber: "LIN-999", LinkPullRequestRequest(path: "/work/app", prURL: "https://github.com/org/repo/pull/1"))
        }

        try await sender.reply(json: ["issues": [], "page": 1, "has_more": false])
        let ignored = try await sender.fetchTrackerIssuesStatus(path: "/work/app", tracker: "linear")
        #expect(ignored.isSupported && ignored.trackerIgnored)
        try await sender.reply(json: ["tracker": "linear", "issues": [], "page": 1, "has_more": false])
        let echoed = try await sender.fetchTrackerIssuesStatus(path: "/work/app", tracker: "linear")
        #expect(echoed.isSupported && !echoed.trackerIgnored)

        await sender.reply(error: APIError.unauthorized)
        await #expect(throws: APIError.self) {
            _ = try await sender.fetchImportsStatus()
        }
    }

    @Test func validatesPathsTokensAndPullRequestURLsBeforeSending() async throws {
        let sender = FakeMovingInSender()
        for badID in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) { _ = try MovingInPath.importContinue(id: badID) }
            #expect(throws: APIError.self) { _ = try MovingInPath.hostSignIn(id: badID) }
            #expect(throws: APIError.self) { _ = try MovingInPath.hostToken(id: badID) }
            #expect(throws: APIError.self) { _ = try MovingInPath.issueLinkPR(number: badID) }
        }
        await #expect(throws: APIError.self) {
            _ = try await sender.saveHostToken(id: "jira", TrackerTokenRequest(token: "   ", clear: nil))
        }
        do {
            _ = try await sender.linkPullRequest(
                issueNumber: "LIN-1",
                LinkPullRequestRequest(path: "/work/app", prURL: "http://user:secret@github.com/org/repo/pull/1?token=abc")
            )
            Issue.record("expected invalidURL error")
        } catch let error as APIError {
            let text = error.errorDescription ?? ""
            #expect(!text.contains("user") && !text.contains("secret") && !text.contains("abc"))
        }
        #expect(await sender.calls.isEmpty)
    }
}

struct MovingInCopyTests {
    @Test func draftCopyFollowsVoiceRules() {
        let samples = [
            Copy.MovingIn.importLink,
            Copy.MovingIn.importHeading,
            Copy.MovingIn.importSearchPlaceholder,
            Copy.MovingIn.importSearchPlaceholder(1482),
            Copy.MovingIn.importAllSources,
            Copy.MovingIn.importNote,
            Copy.MovingIn.importNotePhone,
            Copy.MovingIn.importEmpty,
            Copy.MovingIn.importNoMatch,
            Copy.MovingIn.importScan,
            Copy.MovingIn.importScanAgain,
            Copy.MovingIn.importScanning,
            Copy.MovingIn.importCancel,
            Copy.MovingIn.importShowMore,
            Copy.MovingIn.importNativeResume,
            Copy.MovingIn.importSummaryResume,
            Copy.MovingIn.importAlreadyImported,
            Copy.MovingIn.importSummaryOnly,
            Copy.MovingIn.importItemCount(1),
            Copy.MovingIn.importItemCount(342),
            Copy.MovingIn.importMessageCount(48),
            Copy.MovingIn.importSelected(title: "Fix retry", messages: 48, source: "Claude Code"),
            Copy.MovingIn.importFooterNative(folder: "~/Developer/harbor-api", command: "claude --resume abc"),
            Copy.MovingIn.importFooterCopy,
            Copy.MovingIn.importFooterSummary,
            Copy.MovingIn.importFooterCodexNote,
            Copy.MovingIn.importContinue,
            Copy.MovingIn.importOpenSession,
            Copy.MovingIn.importStartWithSummary,
            Copy.MovingIn.importClearIndex,
            Copy.MovingIn.importClearTitle,
            Copy.MovingIn.importClearNote,
            Copy.MovingIn.importT3CodeError,
            Copy.MovingIn.importSourceError("Pi"),
            Copy.MovingIn.importFileMissing,
            Copy.MovingIn.importUpdateMac,
            Copy.MovingIn.macOnly,
            Copy.MovingIn.tryAgain,
            Copy.MovingIn.dismiss,
            Copy.MovingIn.keyboardTitle,
            Copy.MovingIn.keyboardFilter,
            Copy.MovingIn.keyboardResetAll,
            Copy.MovingIn.keyboardExport,
            Copy.MovingIn.keyboardImport,
            Copy.MovingIn.keyboardChange,
            Copy.MovingIn.keyboardReset,
            Copy.MovingIn.keyboardReplace,
            Copy.MovingIn.keyboardFileLabel,
            Copy.MovingIn.keyboardResetTitle,
            Copy.MovingIn.keyboardResetNote,
            Copy.MovingIn.keyboardScopeEverywhere,
            Copy.MovingIn.keyboardScopeComposer,
            Copy.MovingIn.keyboardScopeChanges,
            Copy.MovingIn.keyboardScopeFiles,
            Copy.MovingIn.keyboardScopeChecks,
            Copy.MovingIn.keyboardScopeList,
            Copy.MovingIn.keyboardReservedError("⌘Q"),
            Copy.MovingIn.keyboardEditingError("⌘C"),
            Copy.MovingIn.keyboardClashError(command: "Changes", scope: "Everywhere"),
            Copy.MovingIn.keyboardModifierError,
            Copy.MovingIn.keyboardLoadError,
            Copy.MovingIn.keyboardUpdateMac,
            Copy.MovingIn.trackersTitle,
            Copy.MovingIn.trackersEmpty,
            Copy.MovingIn.trackersChecking,
            Copy.MovingIn.trackersLinkPR,
            Copy.MovingIn.trackersSignIn,
            Copy.MovingIn.trackersSignOut,
            Copy.MovingIn.trackersCopyCommand,
            Copy.MovingIn.trackersSaveKey,
            Copy.MovingIn.trackersRemoveKey,
            Copy.MovingIn.trackersCapIssuesAndPRs,
            Copy.MovingIn.trackersCapIssuesOnly,
            Copy.MovingIn.trackersCapPRsOnly,
            Copy.MovingIn.trackersBitbucketNoIssues,
            Copy.MovingIn.trackersAuthNote,
            Copy.MovingIn.trackersKeySaved,
            Copy.MovingIn.trackersKeyMissing,
            Copy.MovingIn.trackersSignedIn,
            Copy.MovingIn.trackersSignedInAs("sam"),
            Copy.MovingIn.trackersWaitingSignIn,
            Copy.MovingIn.trackersError,
            Copy.MovingIn.trackersUnavailable,
            Copy.MovingIn.trackersUpdateMac,
            Copy.MovingIn.trackersOriginChangeWarning,
            Copy.MovingIn.trackersIssuesUnavailable,
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }
}

struct MovingInPhoneEntryTests {
    @Test func aMissingSourceHasACodeInAnyLanguage() throws {
        let data = Data(#"{"code":"source_file_missing","detail":"[file]"}"#.utf8)
        let failure = APIClient.statusError(404, data)
        #expect(failure.isImportFileMissing)
        #expect(failure.errorDescription == "[file]")
        #expect(!APIClient.statusError(403, data).isImportFileMissing)
        let response = try JSONDecoder().decode(
            ModelOffersResponse.self, from: Data(#"{"models":[],"line":"[retry]","retryable":true}"#.utf8)
        )
        #expect(response.retryable == true)
        let tool = try JSONDecoder().decode(
            ToolCallItem.self, from: Data(#"{"id":"a","name":"run_command","status":"error","timed_out":true}"#.utf8)
        )
        #expect(tool.timedOut == true)
    }

    @Test func supportStateGuardsOlderHelpersReconnectAndReset() {
        var imports = MovingInPhoneEntry.ImportsSupportState()
        #expect(!MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: false))
        #expect(!MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: false))

        imports.apply(ImportsSnapshotResult(snapshot: nil, isSupported: false))
        #expect(imports.hasChecked)
        #expect(!imports.isSupported)
        #expect(!MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: false))
        #expect(!MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: false))

        let summaryOnly = ImportsSnapshot(total: 1482, scannedAt: "2026-12-26T02:10:00Z", groups: [])
        imports.apply(ImportsSnapshotResult(snapshot: summaryOnly, isSupported: true))
        #expect(MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: false))
        #expect(!MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: true))
        #expect(!MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: true))

        let cachedImports = ImportsSnapshot(
            total: 1482,
            scannedAt: "2026-12-26T02:10:00Z",
            groups: [ImportedProjectGroup(project: "/Users/sam/Developer/harbor-api", items: [
                ImportedConversation(id: "imp_1", source: .claude, title: "Fix retry", project: "/Users/sam/Developer/harbor-api"),
            ])]
        )
        imports.apply(ImportsSnapshotResult(snapshot: cachedImports, isSupported: true))
        #expect(imports.isSupported)
        #expect(imports.hasCachedItems)
        #expect(MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: false))
        #expect(MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: false))
        #expect(MovingInPhoneEntry.importsRowNote(snapshot: cachedImports) == "1,482 found on your computer")

        imports.markDisconnectedForReconnect()
        #expect(imports.hasCachedItems)
        #expect(MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: true))
        #expect(MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: true))

        // Older helper on reconnect clears stale cached entries.
        imports.apply(ImportsSnapshotResult(snapshot: nil, isSupported: false))
        #expect(!imports.hasCachedItems)
        #expect(!MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: true))

        let emptySupported = ImportsSnapshot(total: 0, scannedAt: nil, groups: [])
        imports.apply(ImportsSnapshotResult(snapshot: emptySupported, isSupported: true))
        #expect(MovingInPhoneEntry.showsImportsEntry(support: imports, isOffline: false))
        #expect(!MovingInPhoneEntry.showsImportsInHome(support: imports, isOffline: false))
        #expect(MovingInPhoneEntry.importsRowNote(snapshot: emptySupported) == Copy.MovingIn.importRowNotScanned)

        imports.reset()
        #expect(imports.snapshot == nil && !imports.isSupported && !imports.hasChecked)

        var trackers = MovingInPhoneEntry.TrackersSupportState()
        #expect(!MovingInPhoneEntry.showsTrackersEntry(support: trackers, isOffline: false))
        trackers.apply(HostsSnapshotResult(snapshot: nil, isSupported: false))
        #expect(!MovingInPhoneEntry.showsTrackersEntry(support: trackers, isOffline: false))

        let cachedHosts = HostsSnapshot(hosts: [
            TrackerAdapter(id: "gitlab", name: "GitLab", priority: 2, supportsIssues: true, supportsPullRequests: true, authKind: .cli, signedIn: true, account: "sam"),
            TrackerAdapter(id: "linear", name: "Linear", priority: 3, supportsIssues: true, supportsPullRequests: false, authKind: .oauth, authState: .signedOut),
            TrackerAdapter(id: "jira", name: "Jira", priority: 4, supportsIssues: true, supportsPullRequests: false, authKind: .token, authState: .error),
        ])
        trackers.apply(HostsSnapshotResult(snapshot: cachedHosts, isSupported: true))
        #expect(MovingInPhoneEntry.showsTrackersEntry(support: trackers, isOffline: false))
        #expect(MovingInPhoneEntry.trackersRowNote(snapshot: cachedHosts) == "Jira needs sign-in, GitLab ready, and 1 more")

        trackers.markDisconnectedForReconnect()
        #expect(MovingInPhoneEntry.showsTrackersEntry(support: trackers, isOffline: true))
        trackers.reset()
        #expect(trackers.snapshot == nil && !trackers.hasChecked && !trackers.isSupported)
    }

    @Test func importPageStateKeepsExcerptHitsAndClearsOverlappingLoadFlags() {
        var page = MovingInPhoneEntry.ImportPageState(pageSize: 2)
        #expect(page.mode(isSupported: true, hasChecked: true, isOffline: false) == .loading)

        page.updateSearch("webhook")
        #expect(page.needsServerSearch)
        let excerptHit = ImportedConversation(
            id: "imp_excerpt",
            source: .claude,
            sourceID: "u9",
            title: "Retry client cleanup",
            project: "/Users/sam/Developer/harbor-api",
            summary: "Adjusted timeout."
        )
        let searchPage = ImportsSnapshot(
            total: 3,
            scannedAt: "2026-12-26T02:10:00Z",
            groups: [ImportedProjectGroup(project: "/Users/sam/Developer/harbor-api", items: [
                excerptHit,
                ImportedConversation(id: "imp_2", source: .codex, title: "Docs cleanup", project: "/Users/sam/Developer/harbor-api"),
            ])]
        )
        page.applyPage(searchPage, replacing: true, query: "webhook", source: nil, offset: 0)
        #expect(page.list.filteredItems.map(\.id).contains("imp_excerpt"))
        #expect(page.mode(isSupported: true, hasChecked: true, isOffline: false) == .ready)
        #expect(page.serverQuery == "webhook")
        #expect(page.showsShowMore(isOffline: false))
        #expect(!page.showsShowMore(isOffline: true))
        #expect(!page.needsServerSearch)

        // Empty server reply for a search query shows `.noMatch`, not `.empty`.
        page.applyPage(ImportsSnapshot(total: 0, scannedAt: "2026-12-26T02:10:00Z", groups: []), replacing: true, query: "zzz", source: nil, offset: 0)
        #expect(page.mode(isSupported: true, hasChecked: true, isOffline: false) == .noMatch)

        // Overlapping paging and replacing requests never leave either spinner flag stuck.
        let loadMoreToken = page.beginLoad(replacing: false)
        #expect(!page.isLoading && page.isLoadingMore)
        let refreshToken = page.beginLoad(replacing: true)
        #expect(page.isLoading && !page.isLoadingMore)
        page.finishLoad(token: loadMoreToken)
        #expect(page.isLoading && !page.isLoadingMore)
        page.finishLoad(token: refreshToken)
        #expect(!page.isLoading && !page.isLoadingMore)

        // Reverse overlap: replacing superseded by loadMore.
        let firstRefresh = page.beginLoad(replacing: true)
        #expect(page.isLoading && !page.isLoadingMore)
        let secondMore = page.beginLoad(replacing: false)
        #expect(!page.isLoading && page.isLoadingMore)
        page.finishLoad(token: firstRefresh)
        #expect(!page.isLoading && page.isLoadingMore)
        page.finishLoad(token: secondMore)
        #expect(!page.isLoading && !page.isLoadingMore)
    }

    @Test func computesImportAndTrackerModesSubtitlesAndSummaryFallback() {
        let emptyList = ImportListModel()
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: false, hasChecked: true, isOffline: false, hasLoaded: true, isLoading: false, loadFailed: false, list: emptyList
        ) == .unsupported)
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: true, isOffline: true, hasLoaded: false, isLoading: false, loadFailed: false, list: emptyList
        ) == .outOfReach)
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: false, isOffline: false, hasLoaded: false, isLoading: false, loadFailed: false, list: emptyList
        ) == .loading)
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: true, isOffline: false, hasLoaded: false, isLoading: true, loadFailed: false, list: emptyList
        ) == .loading)
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: true, isOffline: false, hasLoaded: false, isLoading: false, loadFailed: true, list: emptyList
        ) == .failed)
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: true, isOffline: false, hasLoaded: true, isLoading: false, loadFailed: false, list: emptyList
        ) == .empty)

        var filteredEmpty = ImportListModel()
        filteredEmpty.setQuery("missing")
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: true, isOffline: false, hasLoaded: true, isLoading: false, loadFailed: false, list: filteredEmpty
        ) == .noMatch)

        let nativeItem = ImportedConversation(
            id: "imp_1",
            source: .claude,
            sourceID: "u1",
            title: "Fix retry",
            project: "/Users/sam/Developer/harbor-api",
            updatedAt: "2026-12-24T19:02:00Z",
            messageCount: 48,
            resumeKind: .native,
            summary: "Fixed backoff loop."
        )
        let summaryItem = ImportedConversation(
            id: "imp_2",
            source: .pi,
            sourceID: "p1",
            title: "Notes",
            project: "/Users/sam/Developer/harbor-api",
            messageCount: 12,
            resumeKind: .summary
        )
        let importedItem = ImportedConversation(
            id: "imp_3",
            source: .codex,
            title: "Done",
            project: "/Users/sam/Developer/harbor-api",
            existingSessionID: "sess-1"
        )
        let listWithItems = ImportListModel(items: [nativeItem, summaryItem], total: 2)
        #expect(MovingInPhoneEntry.importScreenMode(
            isSupported: true, hasChecked: true, isOffline: true, hasLoaded: true, isLoading: false, loadFailed: false, list: listWithItems
        ) == .ready)

        let nativeSubtitle = MovingInPhoneEntry.importRowSubtitle(nativeItem, now: Date(timeIntervalSince1970: 1_800_000_000))
        #expect(nativeSubtitle.contains("Claude Code"))
        #expect(nativeSubtitle.contains("48 messages"))
        #expect(!nativeSubtitle.contains("summary only"))
        #expect(MovingInPhoneEntry.importRowSubtitle(summaryItem) == "Pi, 12 messages, summary only")
        #expect(MovingInPhoneEntry.importRowSubtitle(importedItem) == Copy.MovingIn.importAlreadyImported)

        #expect(MovingInPhoneEntry.canStartWithSummary(item: nativeItem, fileMissingID: "imp_1"))
        #expect(MovingInPhoneEntry.importFooterActionTitle(for: nativeItem, fileMissingID: "imp_1") == Copy.MovingIn.importStartWithSummary)
        #expect(MovingInPhoneEntry.importFooterNote(for: nativeItem, fileMissingID: "imp_1") == Copy.MovingIn.importFooterSummary)
        #expect(MovingInPhoneEntry.importFileMissingBanner(for: nativeItem, fileMissingID: "imp_1") == Copy.MovingIn.importFileMissing)
        #expect(!MovingInPhoneEntry.canStartWithSummary(item: summaryItem, fileMissingID: "imp_2"))
        #expect(MovingInPhoneEntry.importFooterNote(for: summaryItem, fileMissingID: "imp_2") == Copy.MovingIn.importMissingFileNoSummary)
        #expect(MovingInPhoneEntry.importFileMissingBanner(for: summaryItem, fileMissingID: "imp_2") == nil)
        #expect(MovingInPhoneEntry.isSourceFileMissing("Original file removed."))
        #expect(!MovingInPhoneEntry.isSourceFileMissing("Not Found"))

        let gitlab = TrackerAdapter(id: "gitlab", name: "GitLab", supportsIssues: true, supportsPullRequests: true, authKind: .cli, signedIn: true)
        #expect(MovingInPhoneEntry.trackersScreenMode(
            isSupported: false, hasChecked: true, isOffline: false, hasLoaded: true, isLoading: false, loadFailed: false, adapters: [], filtered: []
        ) == .unsupported)
        #expect(MovingInPhoneEntry.trackersScreenMode(
            isSupported: true, hasChecked: true, isOffline: true, hasLoaded: false, isLoading: false, loadFailed: false, adapters: [], filtered: []
        ) == .outOfReach)
        #expect(MovingInPhoneEntry.trackersScreenMode(
            isSupported: true, hasChecked: false, isOffline: false, hasLoaded: false, isLoading: false, loadFailed: false, adapters: [], filtered: []
        ) == .loading)
        #expect(MovingInPhoneEntry.trackersScreenMode(
            isSupported: true, hasChecked: true, isOffline: true, hasLoaded: true, isLoading: false, loadFailed: false, adapters: [gitlab], filtered: [gitlab]
        ) == .ready)
        #expect(MovingInPhoneEntry.trackersScreenMode(
            isSupported: true, hasChecked: true, isOffline: false, hasLoaded: true, isLoading: false, loadFailed: false, adapters: [gitlab], filtered: []
        ) == .noMatch)
        #expect(MovingInPhoneEntry.trackerFilterTitle(.pullRequests) == "PRs")

        let phoneSamples = [
            Copy.MovingIn.importPhoneRowTitle,
            Copy.MovingIn.importRowCount(1482),
            Copy.MovingIn.importRowNotScanned,
            Copy.MovingIn.importLoading,
            Copy.MovingIn.importLoadFailed,
            Copy.MovingIn.importContinueFailed,
            Copy.MovingIn.importMissingFileNoSummary,
            Copy.MovingIn.importOfflineCached,
            Copy.MovingIn.importScanClearTitle,
            Copy.MovingIn.trackersLoadFailed,
            Copy.MovingIn.trackersNoMatch,
            Copy.MovingIn.trackersOfflineCached,
            Copy.MovingIn.trackersFilterAll,
            Copy.MovingIn.trackersFilterConnected,
            Copy.MovingIn.trackersFilterIssues,
            Copy.MovingIn.trackersFilterPRs,
            Copy.MovingIn.trackersNoneConnected,
            Copy.MovingIn.trackersRowReady("GitLab"),
            Copy.MovingIn.trackersRowNotSignedIn("Linear"),
            Copy.MovingIn.trackersRowProblem("Jira"),
            Copy.MovingIn.preferencesHeading,
        ]
        for text in phoneSamples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }
}
