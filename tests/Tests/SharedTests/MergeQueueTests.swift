import Foundation
import Testing
@testable import Shared

struct MergeQueueTests {
    @Test func bitbucketUsesTheTrackerToken() throws {
        let host = try Made.decode(ProjectHost.self, ["kind": "bitbucket", "signed_in": false])
        #expect(host.kind == .bitbucket)
        #expect(host.signInNote(.bitbucket) == Copy.PullRequest.bitbucketSignIn)
    }

    @Test func decodesContractMergeQueuePayload() throws {
        let queue = try Made.decode(MergeQueue.self, [
            "batch_id": "b7f1",
            "auto_resolve": true,
            "eligible": [
                [
                    "session_id": "s3",
                    "title": "CSV export",
                    "why": "checked",
                    "tip": "11223344556677889900aabbccddeeff00112233",
                    "tree": "aabbccddeeff00112233445566778899aabbccdd",
                    "parent_branch": NSNull(),
                    "behind": 0,
                ]
            ],
            "items": [
                [
                    "session_id": "s1",
                    "title": "Rate limits",
                    "place": 1,
                    "step": "prove",
                    "line": "Verifying lines in main",
                    "parent_branch": NSNull(),
                    "resolve_round": 0,
                ],
                [
                    "session_id": "s2",
                    "title": "Cache headers",
                    "place": 2,
                    "step": "wait",
                    "line": "Waiting for Rate limits",
                    "parent_branch": "hyg/rate-limits",
                    "resolve_round": 1,
                ],
            ],
        ])
        #expect(queue.batchID == "b7f1")
        #expect(queue.autoResolve)
        #expect(queue.eligible.count == 1)
        #expect(queue.eligible[0].sessionID == "s3")
        #expect(queue.eligible[0].parentBranch == nil)
        #expect(queue.items.count == 2)
        #expect(queue.items[0].knownStep == .prove)
        #expect(queue.items[0].isFinishing)
        #expect(!queue.items[0].isWaiting)
        #expect(queue.items[1].knownStep == .wait)
        #expect(queue.items[1].isWaiting)
        #expect(!queue.items[1].isFinishing)
        #expect(queue.items[1].parentBranch == "hyg/rate-limits")
        #expect(queue.items[1].resolveRound == 1)
        #expect(try JSONDecoder().decode(MergeQueue.self, from: JSONEncoder().encode(queue)) == queue)
    }

    @Test func decodesKindlyWhenOlderHelperOmitsOrCorruptsFields() throws {
        let older = try Made.decode(ProjectMergeSnapshot.self, [
            "path": "/Users/sam/harbor-api",
            "target": "main",
        ])
        #expect(older.mergeQueue == nil)
        #expect(!older.hasAutoTrashSetting)
        #expect(older.autoTrashHours == nil)
        #expect(older.stripAgentNames == nil)
        #expect(older.fetchBeforeMerge == nil)
        #expect(older.host == nil)
        #expect(older.pieceAutoTrashAt.isEmpty)

        let disabled = try Made.decode(ProjectMergeSnapshot.self, [
            "path": "/Users/sam/harbor-api",
            "auto_trash_hours": NSNull(),
            "strip_agent_names": true,
            "fetch_before_merge": false,
            "host": [
                "kind": "gitlab",
                "cli": "glab",
                "signed_in": true,
                "account": "sam",
                "accounts": ["sam", 42, "work"],
            ],
            "pieces": [
                ["id": "p1", "auto_trash_at": "2026-12-27T12:00:00Z"],
                ["id": "p2", "auto_trash_at": NSNull()],
                ["title": "Missing id"],
            ],
        ])
        #expect(disabled.hasAutoTrashSetting)
        #expect(disabled.autoTrashHours == nil)
        #expect(disabled.stripAgentNames == true)
        #expect(disabled.fetchBeforeMerge == false)
        #expect(disabled.host?.kind == .gitlab)
        #expect(disabled.host?.accounts == ["sam", "work"])
        #expect(disabled.pieceAutoTrashAt == ["p1": "2026-12-27T12:00:00Z"])

        let invalidHours = try Made.decode(ProjectMergeSnapshot.self, [
            "path": "/Users/sam/harbor-api",
            "auto_trash_hours": 0,
            "host": ["kind": "bitbucket-server"],
        ])
        #expect(!invalidHours.hasAutoTrashSetting)
        #expect(invalidHours.autoTrashHours == nil)
        #expect(invalidHours.host?.kind == nil)

        let partialQueue = try Made.decode(MergeQueue.self, [
            "eligible": [["title": "No id"], ["session_id": "s1", "title": "Good", "behind": "bad"]],
            "items": [["session_id": "s2", "step": "future_step", "resolve_round": -2]],
        ])
        #expect(partialQueue.eligible.map(\.sessionID) == ["s1"])
        #expect(partialQueue.eligible[0].behind == 0)
        #expect(partialQueue.items[0].step == "future_step")
        #expect(partialQueue.items[0].knownStep == nil)
        #expect(partialQueue.items[0].resolveRound == 0)
    }

    @Test func workLandingDecodesWaitAndReportsWaiting() throws {
        let work = try Made.work("working", "landing", "Waiting for Rate limits", [
            "landing": ["step": "wait", "line": "Waiting for Rate limits", "place": 2],
        ])
        #expect(work.landing?.step == "wait")
        #expect(work.landing?.isWaiting == true)
        #expect(work.landing?.place == 2)
        #expect(work.landing?.line == "Waiting for Rate limits")

        let queued = Made.work("landing_waits")
        #expect(queued.landing?.step == "commit")
        #expect(queued.landing?.place == 2)
        #expect(queued.landing?.isWaiting == true)

        let waitAtPlaceOne = try Made.work("working", "landing", "Waiting", [
            "landing": ["step": "wait", "line": "Waiting", "place": 1],
        ])
        #expect(waitAtPlaceOne.landing?.isWaiting == true)

        let active = try Made.work("working", "landing", "Merging", [
            "landing": ["step": "merge", "line": "Merging", "place": 1],
        ])
        #expect(active.landing?.isWaiting == false)
    }

    @Test func approvalRequestDecodesHookFieldsKindlyAndPreservesDecisionWireName() throws {
        #expect(ApprovalDecision.approveHook.rawValue == "approve_hook")

        let hook = try Made.decode(ApprovalRequest.self, [
            "id": "a9",
            "session_id": "s1",
            "tool_call_id": "t9",
            "tool_name": "git_hook",
            "summary": "Hook pre-commit",
            "arguments_json": "{}",
            "hook_name": "pre-commit",
            "hook_summary": "npm run lint",
            "hook_sha256": "  deadbeef  ",
            "created_at": "2026-12-26T00:00:00Z",
        ])
        #expect(hook.isHook)
        #expect(hook.hasHookSHA256)
        #expect(ApprovalDecision.approve.hookAction == .allow)
        #expect(ApprovalDecision.approveHook.hookAction == .alwaysAllow)
        #expect(ApprovalDecision.reject.hookAction == .refuse)
        #expect(ApprovalDecision.approveSession.hookAction == nil)
        #expect(ApprovalDecision.approveAlways.hookAction == nil)
        #expect(hook.trimmedHookSHA256 == "deadbeef")
        #expect(hook.hookName == "pre-commit")
        #expect(hook.hookSummary == "npm run lint")
        #expect(WorkSteps.hookPlan(for: .alwaysAllow, approval: hook) == .sendStep(hookSHA256: "deadbeef"))
        #expect(WorkSteps.hookPlan(for: .allow, approval: hook) == .sendStep(hookSHA256: "deadbeef"))
        #expect(WorkSteps.hookPlan(for: .refuse, approval: hook) == .sendStep(hookSHA256: "deadbeef"))

        let blankHashHook = ApprovalRequest(
            id: "a10",
            sessionID: "s1",
            toolCallID: "t10",
            toolName: "git_hook",
            summary: "Hook pre-commit",
            argumentsJSON: "{}",
            hookName: "pre-commit",
            hookSummary: "npm run lint",
            hookSHA256: "   "
        )
        #expect(blankHashHook.isHook)
        #expect(!blankHashHook.hasHookSHA256)
        #expect(blankHashHook.trimmedHookSHA256 == nil)
        #expect(WorkSteps.hookPlan(for: .alwaysAllow, approval: blankHashHook) == .rejectMissingHash)
        #expect(WorkSteps.hookPlan(for: .allow, approval: blankHashHook) == .rejectMissingHash)
        #expect(WorkSteps.hookPlan(for: .refuse, approval: blankHashHook) == .sendApproval(.reject))

        let unnamed = ApprovalRequest(id: "a12", sessionID: "s1", toolCallID: "t12",
                                      toolName: "git_hook", summary: "Review", argumentsJSON: "{}")
        #expect(WorkSteps.hookPlan(for: .allow, approval: unnamed) == .rejectMissingHash)

        let blankName = ApprovalRequest(
            id: "a11",
            sessionID: "s1",
            toolCallID: "t11",
            toolName: "run_command",
            summary: "Run tests",
            argumentsJSON: "{}",
            hookName: "   ",
            hookSHA256: ""
        )
        #expect(!blankName.isHook)
        #expect(WorkSteps.hookPlan(for: .alwaysAllow, approval: blankName) == nil)

        let body = StepRequestBody(step: .alwaysAllow, work: nil, hookSHA256: "deadbeef", asksID: "a9")
        let bodyJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(body)) as? [String: Any]
        #expect(bodyJSON?["do"] as? String == "always_allow")
        #expect(bodyJSON?["asks"] as? String == "a9")
        #expect(bodyJSON?["hook_sha256"] as? String == "deadbeef")

        let noHashBody = StepRequestBody(step: .land, work: nil)
        let noHashJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(noHashBody)) as? [String: Any]
        #expect(noHashJSON?["hook_sha256"] == nil)

        let older = try Made.decode(ApprovalRequest.self, [
            "id": "a1",
            "session_id": "s1",
            "tool_call_id": "t1",
            "tool_name": "run_command",
            "summary": "Run tests",
            "arguments_json": "{}",
            "created_at": "",
        ])
        #expect(!older.isHook)
        #expect(!older.hasHookSHA256)
        #expect(older.hookName == nil)
        #expect(older.hookSummary == nil)
        #expect(older.hookSHA256 == nil)

        let sameHookPending = try Made.work("needs_you", "approval", "Hook pre-commit", [
            "asks": ["kind": "approval", "id": "a9"],
        ])
        let otherHookPending = try Made.work("needs_you", "approval", "Hook pre-push", [
            "asks": ["kind": "approval", "id": "a10"],
        ])
        let approvalWithoutID = try Made.work("needs_you", "approval", "Hook pre-commit")
        let movedOn = try Made.work("working", "landing", "Merging")
        #expect(!WorkSteps.shouldRemoveApproval("a9", afterRefusal: sameHookPending))
        #expect(WorkSteps.shouldRemoveApproval("a9", afterRefusal: otherHookPending))
        #expect(WorkSteps.shouldRemoveApproval("a9", afterRefusal: approvalWithoutID))
        #expect(WorkSteps.shouldRemoveApproval("a9", afterRefusal: movedOn))
        #expect(WorkSteps.resolvedToolStatus(for: .refuse) == .rejected)
        #expect(WorkSteps.resolvedToolStatus(for: .allow) == .running)
        #expect(WorkSteps.resolvedToolStatus(for: .alwaysAllow) == .running)
    }

    @Test func mergeAllRequestAndRefusalMatchContractShapes() throws {
        let eligible = MergeQueue.Eligible(
            sessionID: "s3",
            title: "CSV export",
            why: "checked",
            tip: "tip-sha",
            tree: "tree-sha"
        )
        let request = MergeAllRequest(
            path: "/Users/sam/harbor-api",
            target: "main",
            sessions: [.init(eligible)],
            autoResolve: true
        )
        let encoded = try JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any]
        #expect(encoded?["auto_resolve"] as? Bool == true)
        let sessions = encoded?["sessions"] as? [[String: Any]]
        #expect(sessions?.first?["id"] as? String == "s3")
        #expect(sessions?.first?["tip"] as? String == "tip-sha")
        #expect(sessions?.first?["tree"] as? String == "tree-sha")

        let refusal = try Made.decode(MergeAllRefusal.self, [
            "detail": [
                "message": "Session moved.",
                "eligible": [["session_id": "s4", "title": "Fresh", "why": "checked", "tip": "t2", "tree": "tr2"]],
                "reasons": ["s3": "moved", "s9": 123],
            ]
        ])
        #expect(refusal.detail == "Session moved.")
        #expect(refusal.eligible.map(\.sessionID) == ["s4"])
        #expect(refusal.reasons == ["s3": "moved"])
        #expect(MergeAllError.refused(MergeAllRefusal()).errorDescription == Copy.Row.changedMeanwhile)

        let cancel = try Made.decode(CancelMergeResponse.self, [
            "cancelled": ["s2", "s3"],
            "finishing": ["s1"],
        ])
        #expect(cancel.cancelled == ["s2", "s3"])
        #expect(cancel.finishing == ["s1"])
    }

    @Test func mergeRulesChangeEncodesOnlyUpdatedFieldsAndValidatesHours() throws {
        let disable = ProjectMergeRulesChange(autoTrashHours: .disable)
        let disableJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(disable)) as? [String: Any]
        #expect(disableJSON?.count == 1)
        #expect(disableJSON?["auto_trash_hours"] is NSNull)

        let revokeAll = ProjectMergeRulesChange(revokeHooks: .all)
        let revokeAllJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(revokeAll)) as? [String: Any]
        #expect(revokeAllJSON?["revoke_hooks"] as? String == "all")

        let revokeNamed = ProjectMergeRulesChange(revokeHooks: .named(["pre-commit"]))
        let revokeNamedJSON = try JSONSerialization.jsonObject(with: JSONEncoder().encode(revokeNamed)) as? [String: Any]
        #expect(revokeNamedJSON?["revoke_hooks"] as? [String] == ["pre-commit"])

        #expect(throws: APIError.self) {
            try ProjectMergeRulesChange(autoTrashHours: .hours(0)).validate()
        }
        try ProjectMergeRulesChange(autoTrashHours: .hours(24)).validate()
    }

    @Test func previewTitlesCountdownAndDraftStringsMatchContract() {
        let items = (1...200).map { MergeQueue.Eligible(sessionID: "s\($0)", title: "Session \($0)") }
        let preview = MergeQueue.previewTitles(for: items)
        #expect(preview.shown.count == 8)
        #expect(preview.moreCount == 192)
        #expect(CountWords.more(preview.moreCount) == "and 192 more")

        let now = TimestampFormatter.parse("2026-12-26T00:00:00Z")!
        #expect(MergeQueue.trashCountdownHours(autoTrashAt: "2026-12-26T17:20:00Z", now: now) == 18)
        #expect(MergeQueue.trashCountdownHours(autoTrashAt: "2026-12-25T23:00:00Z", now: now) == 0)
        #expect(MergeQueue.trashCountdownHours(autoTrashAt: "invalid", now: now) == nil)

        #expect(Copy.MergeQueue.mergeAll(1) == "Merge into main")
        #expect(Copy.MergeQueue.mergeAll(3) == "Merge all 3")
        #expect(Copy.MergeQueue.trashIn(hours: 18) == "Moves to Trash in 18 h")
        #expect(Copy.MergeQueue.haltedLost(1) == "Merge queue stopped because 1 line is missing from main.")
        #expect(Copy.MergeQueue.haltedLost(3) == "Merge queue stopped because 3 lines are missing from main.")
        #expect(Copy.Hook.runs("pre-commit", "npm run lint") == "Hook pre-commit runs `npm run lint`")
        #expect(Copy.PullRequest.notSignedIn(host: "GitLab", command: "glab auth login") == "Not signed in to GitLab. Run `glab auth login` in Terminal.")

        let copyLines = [
            Copy.MergeQueue.mergeAll(1),
            Copy.MergeQueue.mergeAll(3),
            Copy.MergeQueue.confirmTitle(3),
            Copy.MergeQueue.confirmNote(),
            Copy.MergeQueue.autoResolve,
            Copy.MergeQueue.autoResolveNote,
            Copy.MergeQueue.confirmButton(3),
            Copy.MergeQueue.heading,
            Copy.MergeQueue.waitingFor("Rate limits"),
            Copy.MergeQueue.resolvingClash(round: 1),
            Copy.MergeQueue.stackedOn("Rate limits"),
            Copy.MergeQueue.cancel,
            Copy.MergeQueue.haltedLost(3),
            Copy.MergeQueue.trashIn(hours: 18),
            Copy.MergeQueue.trashedAfterDay(),
            Copy.MergeQueue.autoTrashRule,
            Copy.MergeQueue.stripNamesRule,
            Copy.MergeQueue.fetchRule(),
            Copy.MergeQueue.hostAccountRule,
            Copy.MergeQueue.changeOnMac,
            Copy.Hook.runs("pre-commit", "npm run lint"),
            Copy.Hook.trust,
            Copy.Hook.changed,
            Copy.Hook.missingHash,
            Copy.Hook.show,
            Copy.PullRequest.tab(214),
            Copy.PullRequest.checksFailed(1, number: 214),
            Copy.PullRequest.unresolvedComments(2, number: 214),
            Copy.PullRequest.wakeToggle,
            Copy.PullRequest.wakeNote,
            Copy.PullRequest.merge,
            Copy.PullRequest.squash,
            Copy.PullRequest.enableAutoMerge,
            Copy.PullRequest.disableAutoMerge,
            Copy.PullRequest.markReady,
            Copy.PullRequest.close,
            Copy.PullRequest.reopen,
            Copy.PullRequest.postReply,
            Copy.PullRequest.pushUpdate,
            Copy.PullRequest.retargetTo("main"),
            Copy.PullRequest.filterMine,
            Copy.PullRequest.filterReview,
            Copy.PullRequest.filterOpen,
            Copy.PullRequest.empty,
            Copy.PullRequest.openOn("GitHub"),
            Copy.PullRequest.notSignedIn(host: "GitLab", command: "glab auth login"),
            Copy.PullRequest.draftLabel,
            Copy.Issues.heading,
            Copy.Issues.empty,
            Copy.Issues.startSession,
            Copy.Issues.taintedNote,
            Copy.WhyLine.menuItem,
            Copy.WhyLine.heading,
            Copy.WhyLine.checking,
            Copy.WhyLine.missing,
            Copy.WhyLine.openMessage,
            Copy.WhyLine.outside(author: "Sam", date: "Dec 3"),
            Copy.MergeQueue.cancelling,
            Copy.MergeQueue.autoTrashOff,
            Copy.MergeQueue.autoTrashHours(1),
            Copy.MergeQueue.autoTrashHours(18),
            Copy.MergeQueue.autoTrashHours(24),
            Copy.MergeQueue.autoTrashHours(48),
            Copy.MergeQueue.ruleOn,
            Copy.MergeQueue.ruleOff,
            Copy.MergeQueue.fetchRuleOn,
            Copy.MergeQueue.fetchRuleOff,
            Copy.Hook.hide,
            Copy.PullRequest.heading,
            Copy.PullRequest.checking,
            Copy.PullRequest.showMore,
            Copy.PullRequest.commentsHeading(0),
            Copy.PullRequest.commentsHeading(2),
            Copy.PullRequest.replyPlaceholder,
            Copy.PullRequest.posting,
            Copy.PullRequest.localEditsOnly,
            Copy.PullRequest.watchRoundsReached(3),
            Copy.PullRequest.resolved,
            Copy.PullRequest.drafting,
            Copy.PullRequest.draftText,
            Copy.PullRequest.gitOptions,
            Copy.PullRequest.autoMergeOn,
            Copy.PullRequest.autoMergeOff,
            Copy.PullRequest.reviewers,
            Copy.PullRequest.confirmMerge(214, sha: "abc1234"),
            Copy.PullRequest.confirmSquash(214, sha: nil),
            Copy.PullRequest.confirmClose(214),
            Copy.PullRequest.confirmNote,
            Copy.PullRequest.noDetails,
            Copy.Issues.searchPrompt,
            Copy.Issues.checking,
            Copy.Issues.starting,
            Copy.WhyLine.commit,
            Copy.WhyLine.earlierHistory,
            Copy.WhyLine.heldBackNote,
        ]
        for text in copyLines {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
            #expect(!text.contains("\u{00B7}"))
        }
        #expect(Copy.MergeQueue.autoTrashHours(1) == "1 hour")
        #expect(Copy.MergeQueue.autoTrashHours(24) == "1 day")
        #expect(Copy.MergeQueue.autoTrashHours(48) == "2 days")
        #expect(Copy.MergeQueue.autoTrashHours(18) == "18 hours")
    }

    @Test func hookNotificationFailsClosedWithoutBannerHashFields() throws {
        let work = try Made.work("needs_you", "approval", "Hook pre-commit runs npm run lint", [
            "asks": ["kind": "approval", "id": "a9"],
        ])
        let session = try Made.session("s1", work: work)
        let payload = try #require(WorkNotifications.payload(for: session, badge: 1))
        #expect(payload.atStake)
        #expect(!payload.fitsBanner)

        let decision = NotificationPolicy.decision(for: payload, isMac: false)
        #expect(decision.category == .commandReview)
        #expect(decision.requiresFaceID)
        #expect(!decision.allowsBackgroundAllow)
        #expect(decision.actions.first?.requiresForeground == true)
    }
}
