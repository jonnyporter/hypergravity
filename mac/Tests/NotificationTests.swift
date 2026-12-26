import XCTest

/// Headless tests for Mac notification policy, dismissal, Dock badge, presence, settings, and pairing.
@MainActor
final class NotificationTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ object: [String: Any]) throws -> T {
        let data = try JSONSerialization.data(withJSONObject: object)
        return try JSONDecoder().decode(T.self, from: data)
    }

    private func makeWork(
        _ state: String,
        _ why: String,
        _ line: String,
        extra: [String: Any] = [:]
    ) throws -> Work {
        var json: [String: Any] = ["state": state, "why": why, "line": line]
        for (key, value) in extra { json[key] = value }
        return try decode(Work.self, json)
    }

    private func makeSession(
        _ id: String,
        title: String? = nil,
        updated: String = "2026-12-26T01:00:00Z",
        active: Bool = false,
        state: AgentState = .idle,
        approval: Bool = false,
        question: Bool = false,
        work: Work? = nil
    ) throws -> SessionSummary {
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
            "has_pending_approval": approval,
            "has_pending_question": question,
            "is_active": active,
            "active_state": state.rawValue,
        ]
        if let work {
            let encoded = try JSONEncoder().encode(work)
            json["work"] = try JSONSerialization.jsonObject(with: encoded)
        }
        return try decode(SessionSummary.self, json)
    }

    private func makeApproval(
        _ id: String,
        session: String,
        command: String? = "pytest",
        sandboxed: Bool? = true
    ) throws -> ApprovalRequest {
        var json: [String: Any] = [
            "id": id,
            "session_id": session,
            "tool_call_id": "call-\(id)",
            "tool_name": command == nil ? "edit_file" : "run_command",
            "summary": "",
            "arguments_json": command == nil ? #"{"path":"router.py"}"# : "{}",
            "diff_preview": command == nil ? "@@ -1 +1 @@\n-a\n+b\n" : "",
            "created_at": "2026-12-26T01:00:00Z",
        ]
        if let command { json["command"] = command }
        if let sandboxed { json["sandboxed"] = sandboxed }
        return try decode(ApprovalRequest.self, json)
    }

    private func makeQuestion(_ id: String, session: String, text: String = "Which format?") throws -> UserQuestion {
        try decode(UserQuestion.self, [
            "id": id,
            "session_id": session,
            "tool_call_id": "call-\(id)",
            "question": text,
            "options": ["JSON", "CSV"],
            "allow_custom": true,
            "created_at": "2026-12-26T01:00:00Z",
        ])
    }

    // MARK: - MacNotificationState

    func testSeedsWithoutAlertingAndBadgesOnlyNeedsYou() throws {
        var state = MacNotificationState()
        let needWork = try makeWork("needs_you", "approval", "Deletes 14 files in dist", extra: [
            "event_id": "approval:a1",
            "asks": ["kind": "approval", "id": "a1", "at_stake": true, "fits_banner": false],
            "seen": false,
        ])
        let waiting = try makeSession("s1", title: "Fix router clash", approval: true, work: needWork)
        let working = try makeSession("s2", active: true, state: .thinking, work: try makeWork("working", "writing", "Writing file"))
        let ready = try makeSession("s3", work: try makeWork("ready", "checked", "34 passed", extra: ["seen": false, "event_id": "work:s3:checked:1"]))
        let done = try makeSession("s4", work: try makeWork("done", "answered", "Answered"))
        let approval = try makeApproval("a1", session: "s1", command: "rm -rf dist")

        let first = state.process(.init(
            sessions: [waiting, working, ready, done],
            approvals: [approval],
            questions: [],
            choice: .alsoReady,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertTrue(first.toPost.isEmpty)
        XCTAssertTrue(first.toDismiss.isEmpty)
        XCTAssertEqual(first.badgeLabel, "1")

        let off = state.process(.init(
            sessions: [waiting, working, ready, done],
            approvals: [approval],
            questions: [],
            choice: .off,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertNil(off.badgeLabel)
    }

    func testSafeCommandOffersAlwaysHereAndAllowsDirectDecision() throws {
        var state = MacNotificationState()
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))

        let work = try makeWork("needs_you", "approval", "Waiting to run `pytest`", extra: [
            "event_id": "approval:safe1",
            "seen": false,
            "asks": ["kind": "approval", "id": "safe1", "at_stake": false, "fits_banner": true],
            "next": ["do": "allow", "title": "Allow"],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let session = try makeSession("s1", title: "Run tests", approval: true, work: work)
        let approval = try makeApproval("safe1", session: "s1", command: "pytest", sandboxed: true)

        let update = state.process(.init(
            sessions: [session],
            approvals: [approval],
            questions: [],
            choice: .needsYou,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertEqual(update.toPost.count, 1)
        let item = try XCTUnwrap(update.toPost.first)
        XCTAssertEqual(item.eventID, "approval:safe1")
        XCTAssertEqual(item.decision.category, .commandSafeAlways)
        XCTAssertEqual(item.decision.body, "Waiting to run pytest")
        XCTAssertEqual(item.decision.actions.map(\.id), [.allow, .deny, .alwaysAllow])
        XCTAssertEqual(item.decision.actions.map(\.title), [NotificationCopy.allow, NotificationCopy.deny, NotificationCopy.alwaysHere])
        XCTAssertTrue(item.decision.hasSound)

        XCTAssertEqual(
            state.handleAction(eventID: item.eventID, actionID: .allow, userInfoSessionID: "s1"),
            .decide(approval, .approve)
        )
        XCTAssertEqual(
            state.handleAction(eventID: item.eventID, actionID: .alwaysAllow, userInfoSessionID: "s1"),
            .decide(approval, .approveAlways)
        )
        XCTAssertEqual(
            state.handleAction(eventID: item.eventID, actionID: .deny, userInfoSessionID: "s1"),
            .decide(approval, .reject)
        )
    }

    func testAtStakeAndUnsandboxedAndOlderHelperAlwaysUseReview() throws {
        var state = MacNotificationState()
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))

        let stakeWork = try makeWork("needs_you", "approval", "Deletes 14 files in dist, and does more", extra: [
            "event_id": "approval:stake1",
            "seen": false,
            "asks": ["kind": "approval", "id": "stake1", "at_stake": true, "fits_banner": false],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let unsandboxedWork = try makeWork("needs_you", "approval", "Waiting to run `pytest`", extra: [
            "event_id": "approval:ext1",
            "seen": false,
            "asks": ["kind": "approval", "id": "ext1", "at_stake": false, "fits_banner": true],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let olderWork = try makeWork("needs_you", "approval", "Waiting to run `pytest`", extra: [
            "event_id": "approval:old1",
            "asks": ["kind": "approval", "id": "old1"],
        ])
        let emptyBodyWork = try makeWork("needs_you", "approval", "   ", extra: [
            "event_id": "approval:empty1",
            "seen": false,
            "asks": ["kind": "approval", "id": "empty1", "at_stake": false, "fits_banner": true],
        ])

        let s1 = try makeSession("s1", title: "Clean dist", approval: true, work: stakeWork)
        let s2 = try makeSession("s2", title: "External", approval: true, work: unsandboxedWork)
        let s3 = try makeSession("s3", title: "Older", approval: true, work: olderWork)
        let s4 = try makeSession("s4", title: "Blank", approval: true, work: emptyBodyWork)
        let a1 = try makeApproval("stake1", session: "s1", command: "rm -rf dist && pytest", sandboxed: true)
        let a2 = try makeApproval("ext1", session: "s2", command: "pytest", sandboxed: false)
        let a3 = try makeApproval("old1", session: "s3", command: "pytest", sandboxed: true)
        let a4 = try makeApproval("empty1", session: "s4", command: "secret-cmd", sandboxed: true)

        let update = state.process(.init(
            sessions: [s1, s2, s3, s4],
            approvals: [a1, a2, a3, a4],
            questions: [],
            choice: .needsYou,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertEqual(update.toPost.count, 4)
        XCTAssertEqual(update.badgeLabel, "4")
        XCTAssertEqual(update.toPost.first { $0.eventID == "approval:empty1" }?.decision.body, NotificationCopy.fallbackBody)
        for item in update.toPost {
            XCTAssertEqual(item.decision.actions.map(\.id), [.review, .deny])
            XCTAssertEqual(item.decision.actions.map(\.title), [NotificationCopy.review, NotificationCopy.deny])
            XCTAssertFalse(item.decision.allowsBackgroundAllow)
            XCTAssertEqual(
                state.handleAction(eventID: item.eventID, actionID: .allow, userInfoSessionID: item.sessionID),
                .open(sessionID: item.sessionID, approval: item.approval)
            )
            XCTAssertEqual(
                state.handleAction(eventID: item.eventID, actionID: .alwaysAllow, userInfoSessionID: item.sessionID),
                .open(sessionID: item.sessionID, approval: item.approval)
            )
            XCTAssertEqual(
                state.handleAction(eventID: item.eventID, actionID: .deny, userInfoSessionID: item.sessionID),
                .decide(item.approval!, .reject)
            )
        }
        XCTAssertEqual(update.toPost.first { $0.eventID == "approval:stake1" }?.decision.body, "Deletes 14 files in dist, and does more")
    }

    func testDedupSuppressesActiveSessionAndDismissesOnSeenOrResolve() throws {
        var state = MacNotificationState()
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .alsoReady, isAppActive: false, activeSessionID: nil))

        let clashWork = try makeWork("needs_you", "clash", "Main changed the same lines in router.ts", extra: [
            "event_id": "work:s1:clash:abc",
            "seen": false,
        ])
        let readyWork = try makeWork("ready", "checked", "34 checks passed, no clash", extra: [
            "event_id": "work:s2:checked:def",
            "seen": false,
        ])
        let s1 = try makeSession("s1", title: "Router clash", work: clashWork)
        let s2 = try makeSession("s2", title: "Tests", work: readyWork)

        // Active session is suppressed and never re-emits when focus moves away.
        let suppressed = state.process(.init(
            sessions: [s1, s2],
            approvals: [],
            questions: [],
            choice: .alsoReady,
            isAppActive: true,
            activeSessionID: "s1"
        ))
        XCTAssertEqual(suppressed.toPost.map(\.eventID), ["work:s2:checked:def"])
        XCTAssertEqual(suppressed.toPost.first?.decision.hasSound, false)
        XCTAssertEqual(suppressed.badgeLabel, "1")

        let unfocused = state.process(.init(
            sessions: [s1, s2],
            approvals: [],
            questions: [],
            choice: .alsoReady,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertTrue(unfocused.toPost.isEmpty)

        // New event on s1 while unfocused alerts; flipping seen from false to true dismisses both.
        let newClash = try makeWork("needs_you", "checks_failed", "2 of 34 checks failed", extra: [
            "event_id": "work:s1:checks_failed:xyz",
            "seen": false,
        ])
        let s1New = try makeSession("s1", title: "Router clash", work: newClash)
        let posted = state.process(.init(
            sessions: [s1New, s2],
            approvals: [],
            questions: [],
            choice: .alsoReady,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertEqual(posted.toPost.map(\.eventID), ["work:s1:checks_failed:xyz"])
        XCTAssertEqual(posted.toPost.first?.decision.hasSound, true)

        let s1Seen = try makeSession("s1", title: "Router clash", work: try makeWork("needs_you", "checks_failed", "2 of 34 checks failed", extra: [
            "event_id": "work:s1:checks_failed:xyz",
            "seen": true,
        ]))
        let s2Seen = try makeSession("s2", title: "Tests", work: try makeWork("ready", "checked", "34 checks passed, no clash", extra: [
            "event_id": "work:s2:checked:def",
            "seen": true,
        ]))
        let dismissed = state.process(.init(
            sessions: [s1Seen, s2Seen],
            approvals: [],
            questions: [],
            choice: .alsoReady,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertEqual(Set(dismissed.toDismiss), ["work:s1:checks_failed:xyz", "work:s2:checked:def"])
        XCTAssertTrue(dismissed.toPost.isEmpty)

        // Reconciling delivered notifications matches userInfo["event_id"] and removes stale banners.
        let stale = MacNotificationState.staleDeliveredIdentifiers(
            delivered: [
                (identifier: "sys-1", eventID: "work:s1:checks_failed:xyz"),
                (identifier: "sys-2", eventID: "approval:keep"),
                (identifier: "legacy-id", eventID: nil),
            ],
            activeEventIDs: ["approval:keep"]
        )
        XCTAssertEqual(stale, ["sys-1", "legacy-id"])
    }

    func testQuestionsSecretsAndOlderHelperDefaults() throws {
        var state = MacNotificationState()
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))

        let qWork = try makeWork("needs_you", "question", "Which format?", extra: [
            "event_id": "question:q1",
            "seen": false,
            "asks": ["kind": "question", "id": "q1"],
        ])
        let secWork = try makeWork("needs_you", "secret", "Needs API_KEY", extra: [
            "event_id": "secret:e1",
            "seen": false,
            "asks": ["kind": "secret", "id": "e1"],
        ])
        let readyWork = try makeWork("ready", "checked", "10 passed", extra: [
            "event_id": "work:s3:checked:1",
            "seen": false,
        ])
        let s1 = try makeSession("s1", question: true, work: qWork)
        let s2 = try makeSession("s2", work: secWork)
        let s3 = try makeSession("s3", work: readyWork)
        let q1 = try makeQuestion("q1", session: "s1")

        let update = state.process(.init(
            sessions: [s1, s2, s3],
            approvals: [],
            questions: [q1],
            choice: .needsYou,
            isAppActive: false,
            activeSessionID: nil
        ))
        XCTAssertEqual(Set(update.toPost.map(\.eventID)), ["question:q1", "secret:e1"])
        for item in update.toPost {
            XCTAssertEqual(item.decision.category, .answer)
            XCTAssertEqual(item.decision.actions.map(\.title), [NotificationCopy.answer])
            XCTAssertEqual(
                state.handleAction(eventID: item.eventID, actionID: .answer, userInfoSessionID: item.sessionID),
                .open(sessionID: item.sessionID, approval: nil)
            )
        }
        // Stale answered banner refuses background decisions.
        XCTAssertEqual(
            state.handleAction(eventID: "approval:gone", actionID: .allow, userInfoSessionID: "s1"),
            .ignore
        )
        XCTAssertEqual(
            state.handleAction(eventID: "approval:gone", actionID: nil, userInfoSessionID: "s1"),
            .open(sessionID: "s1", approval: nil)
        )
        XCTAssertEqual(
            MacNotificationState.categories.first { $0.identifier == NotificationCategory.commandSafeAlways.rawValue }?.actions.map(\.title),
            [NotificationCopy.allow, NotificationCopy.deny, NotificationCopy.alwaysHere]
        )
    }

    func testApprovalWithoutSeenRemainsActiveUntilAnswered() throws {
        var state = MacNotificationState()
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))

        let work = try makeWork("needs_you", "approval", "Waiting", extra: [
            "event_id": "approval:a1",
            "asks": ["kind": "approval", "id": "a1", "at_stake": true, "fits_banner": false],
        ])
        let session = try makeSession("s1", approval: true, work: work)
        let approval = try makeApproval("a1", session: "s1", command: "rm -rf build")

        let first = state.process(.init(sessions: [session], approvals: [approval], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))
        XCTAssertEqual(first.toPost.map(\.eventID), ["approval:a1"])

        let second = state.process(.init(sessions: [session], approvals: [approval], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))
        XCTAssertTrue(second.toDismiss.isEmpty)
        XCTAssertTrue(second.activeEventIDs.contains("approval:a1"))

        let cleared = state.process(.init(sessions: [try makeSession("s1")], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil))
        XCTAssertEqual(cleared.toDismiss, ["approval:a1"])
        XCTAssertNil(cleared.badgeLabel)
    }

    func testGraceWindowWaitsForMatchingWorkAndReplacesFallbackInPlace() throws {
        var state = MacNotificationState()
        let t0 = Date(timeIntervalSince1970: 1_766_706_000)
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0))

        // On a newer helper, an approval arriving ahead of matching work.asks waits briefly.
        let busyWork = try makeWork("working", "writing", "Working")
        let s1Busy = try makeSession("s1", title: "Run tests", approval: true, work: busyWork)
        let a1 = try makeApproval("a1", session: "s1", command: "pytest", sandboxed: true)

        let waiting = state.process(.init(
            sessions: [s1Busy], approvals: [a1], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0
        ))
        XCTAssertTrue(waiting.toPost.isEmpty)
        XCTAssertTrue(waiting.activeEventIDs.contains("approval:a1"))
        XCTAssertTrue(waiting.alertableEventIDs.contains("approval:a1"))

        // When matching Work arrives within grace, the real scrubbed stake wording and Always here post.
        let a1Work = try makeWork("needs_you", "approval", "Waiting to run `pytest`", extra: [
            "event_id": "approval:a1",
            "seen": false,
            "asks": ["kind": "approval", "id": "a1", "at_stake": false, "fits_banner": true],
            "next": ["do": "allow", "title": "Allow"],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let s1Ready = try makeSession("s1", title: "Run tests", approval: true, work: a1Work)
        let real = state.process(.init(
            sessions: [s1Ready], approvals: [a1], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(2)
        ))
        XCTAssertEqual(real.toPost.map(\.eventID), ["approval:a1"])
        XCTAssertEqual(real.toPost.first?.decision.category, .commandSafeAlways)

        // A second concurrent approval falls back to Review after grace, then upgrades in place.
        let a2 = try makeApproval("a2", session: "s1", command: "pytest", sandboxed: true)
        let held = state.process(.init(
            sessions: [s1Ready], approvals: [a1, a2], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(3)
        ))
        XCTAssertTrue(held.toPost.isEmpty)

        let fallback = state.process(.init(
            sessions: [s1Ready], approvals: [a1, a2], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(9)
        ))
        XCTAssertEqual(fallback.toPost.map(\.eventID), ["approval:a2"])
        XCTAssertEqual(fallback.toPost.first?.decision.category, .commandReview)

        let a2Work = try makeWork("needs_you", "approval", "Waiting to run `pytest`", extra: [
            "event_id": "approval:a2",
            "seen": false,
            "asks": ["kind": "approval", "id": "a2", "at_stake": false, "fits_banner": true],
            "next": ["do": "allow", "title": "Allow"],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let s1Next = try makeSession("s1", title: "Run tests", approval: true, work: a2Work)
        let replaced = state.process(.init(
            sessions: [s1Next], approvals: [a2], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(10)
        ))
        XCTAssertEqual(replaced.toPost.map(\.eventID), ["approval:a2"])
        XCTAssertEqual(replaced.toPost.first?.decision.category, .commandSafeAlways)
        XCTAssertEqual(replaced.toDismiss, ["approval:a1"])

        // Questions on newer helpers also wait for matching Work before falling back.
        let q1 = try makeQuestion("q1", session: "s1", text: "Unscrubbed question")
        let qHeld = state.process(.init(
            sessions: [s1Next], approvals: [a2], questions: [q1], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(11)
        ))
        XCTAssertTrue(qHeld.toPost.isEmpty)
        let qWork = try makeWork("needs_you", "question", "Scrubbed question?", extra: [
            "event_id": "question:q1",
            "seen": false,
            "asks": ["kind": "question", "id": "q1"],
        ])
        let qPosted = state.process(.init(
            sessions: [try makeSession("s1", title: "Run tests", question: true, work: qWork)],
            approvals: [], questions: [q1], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(12)
        ))
        XCTAssertEqual(qPosted.toPost.map(\.eventID), ["question:q1"])
        XCTAssertEqual(qPosted.toPost.first?.decision.body, "Scrubbed question?")

        // Older helpers (work == nil) post fallback Review immediately.
        let oldSession = try makeSession("s2", title: "Old helper", approval: true, work: nil)
        let oldApproval = try makeApproval("oldA", session: "s2", command: "pytest", sandboxed: true)
        let oldImmediate = state.process(.init(
            sessions: [oldSession], approvals: [oldApproval], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil, now: t0.addingTimeInterval(13)
        ))
        XCTAssertEqual(oldImmediate.toPost.map(\.eventID), ["approval:oldA"])
        XCTAssertEqual(oldImmediate.toPost.first?.decision.category, .commandReview)
    }

    func testSeededLiveApprovalBannersRemainActionableAfterRestart() throws {
        var state = MacNotificationState()
        let work = try makeWork("needs_you", "approval", "Waiting to run `pytest`", extra: [
            "event_id": "approval:a1",
            "seen": false,
            "asks": ["kind": "approval", "id": "a1", "at_stake": false, "fits_banner": true],
        ])
        let session = try makeSession("s1", title: "Run tests", approval: true, work: work)
        let approval = try makeApproval("a1", session: "s1", command: "pytest", sandboxed: true)

        let seeded = state.process(.init(
            sessions: [session], approvals: [approval], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil
        ))
        XCTAssertTrue(seeded.toPost.isEmpty)
        XCTAssertEqual(
            state.handleAction(eventID: "approval:a1", actionID: .allow, userInfoSessionID: "s1"),
            .open(sessionID: "s1", approval: approval)
        )
        XCTAssertEqual(
            state.handleAction(eventID: "approval:a1", actionID: .alwaysAllow, userInfoSessionID: "s1"),
            .open(sessionID: "s1", approval: approval)
        )
        XCTAssertEqual(
            state.handleAction(eventID: "approval:a1", actionID: .review, userInfoSessionID: "s1"),
            .open(sessionID: "s1", approval: approval)
        )
        XCTAssertEqual(
            state.handleAction(eventID: "approval:a1", actionID: nil, userInfoSessionID: "s1"),
            .open(sessionID: "s1", approval: approval)
        )
        XCTAssertEqual(
            state.handleAction(eventID: "approval:a1", actionID: .deny, userInfoSessionID: "s1"),
            .decide(approval, .reject)
        )

        _ = state.process(.init(
            sessions: [try makeSession("s1")], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil
        ))
        XCTAssertEqual(state.handleAction(eventID: "approval:a1", actionID: .deny, userInfoSessionID: "s1"), .ignore)
        XCTAssertEqual(state.handleAction(eventID: "approval:a1", actionID: .allow, userInfoSessionID: "s1"), .ignore)
    }

    func testSwitchingNotificationChoiceDismissesMutedBannersAndUpdatesAlertableSet() throws {
        var state = MacNotificationState()
        _ = state.process(.init(sessions: [], approvals: [], questions: [], choice: .alsoReady, isAppActive: false, activeSessionID: nil))

        let s1 = try makeSession("s1", work: try makeWork("needs_you", "checks_failed", "2 of 34 failed", extra: [
            "event_id": "work:s1:checks_failed:1",
            "seen": false,
        ]))
        let s2 = try makeSession("s2", work: try makeWork("ready", "checked", "34 passed", extra: [
            "event_id": "work:s2:checked:1",
            "seen": false,
        ]))

        let posted = state.process(.init(
            sessions: [s1, s2], approvals: [], questions: [], choice: .alsoReady, isAppActive: false, activeSessionID: nil
        ))
        XCTAssertEqual(Set(posted.toPost.map(\.eventID)), ["work:s1:checks_failed:1", "work:s2:checked:1"])
        XCTAssertEqual(posted.alertableEventIDs, ["work:s1:checks_failed:1", "work:s2:checked:1"])

        let needsOnly = state.process(.init(
            sessions: [s1, s2], approvals: [], questions: [], choice: .needsYou, isAppActive: false, activeSessionID: nil
        ))
        XCTAssertEqual(needsOnly.toDismiss, ["work:s2:checked:1"])
        XCTAssertEqual(needsOnly.alertableEventIDs, ["work:s1:checks_failed:1"])
        XCTAssertEqual(needsOnly.activeEventIDs, ["work:s1:checks_failed:1", "work:s2:checked:1"])
        XCTAssertEqual(needsOnly.badgeLabel, "1")

        let off = state.process(.init(
            sessions: [s1, s2], approvals: [], questions: [], choice: .off, isAppActive: false, activeSessionID: nil
        ))
        XCTAssertEqual(off.toDismiss, ["work:s1:checks_failed:1"])
        XCTAssertTrue(off.alertableEventIDs.isEmpty)
        XCTAssertEqual(off.activeEventIDs, ["work:s1:checks_failed:1", "work:s2:checked:1"])
        XCTAssertNil(off.badgeLabel)

        // Switching back to Also ready does not re-post events already seen in sentEventIDs.
        let back = state.process(.init(
            sessions: [s1, s2], approvals: [], questions: [], choice: .alsoReady, isAppActive: false, activeSessionID: nil
        ))
        XCTAssertTrue(back.toPost.isEmpty)
    }

    // MARK: - MacPresenceModel

    func testPresenceActivityIdleLockHeartbeatAndUnsupported() {
        var model = MacPresenceModel()
        let start = Date(timeIntervalSince1970: 1_766_706_000)

        let active = model.nextUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 3, activeSessionID: "s1", canAlertOnMac: true, now: start
        )
        XCTAssertEqual(active, PresenceUpdate(active: true, sessionID: "s1", idleSeconds: 3))
        model.markSent(active!, at: start)

        // No redundant send within heartbeat interval while state stays the same.
        XCTAssertNil(model.nextUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 8, activeSessionID: "s1", canAlertOnMac: true, now: start.addingTimeInterval(10)
        ))

        // Heartbeat fires after 20 s while active.
        let heartbeat = model.nextUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 12, activeSessionID: "s1", canAlertOnMac: true, now: start.addingTimeInterval(20)
        )
        XCTAssertEqual(heartbeat, PresenceUpdate(active: true, sessionID: "s1", idleSeconds: 12))
        model.markSent(heartbeat!, at: start.addingTimeInterval(20))

        // Switching sessions sends right away.
        let switched = model.nextUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 1, activeSessionID: "s2", canAlertOnMac: true, now: start.addingTimeInterval(22)
        )
        XCTAssertEqual(switched, PresenceUpdate(active: true, sessionID: "s2", idleSeconds: 1))
        model.markSent(switched!, at: start.addingTimeInterval(22))

        // Another app in front stays active only when Mac alerts can still reach the person.
        let otherAppWithAlerts = model.nextUpdate(
            isAppActive: false, isScreenLocked: false, idleSeconds: 5, activeSessionID: "s2", canAlertOnMac: true, now: start.addingTimeInterval(25)
        )
        XCTAssertEqual(otherAppWithAlerts, PresenceUpdate(active: true, sessionID: nil, idleSeconds: 5))
        model.markSent(otherAppWithAlerts!, at: start.addingTimeInterval(25))

        let otherAppNoAlerts = model.nextUpdate(
            isAppActive: false, isScreenLocked: false, idleSeconds: 5, activeSessionID: "s2", canAlertOnMac: false, now: start.addingTimeInterval(26)
        )
        XCTAssertEqual(otherAppNoAlerts, PresenceUpdate(active: false, sessionID: nil, idleSeconds: 5))
        model.markSent(otherAppNoAlerts!, at: start.addingTimeInterval(26))

        // Frontmost app with Mac alerts off/denied still stays inactive so other sessions reach the phone.
        let frontAppNoAlerts = model.makeUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 2, activeSessionID: "s1", canAlertOnMac: false
        )
        XCTAssertEqual(frontAppNoAlerts, PresenceUpdate(active: false, sessionID: nil, idleSeconds: 2))

        // No heartbeat spam while already inactive.
        XCTAssertNil(model.nextUpdate(
            isAppActive: false, isScreenLocked: false, idleSeconds: 30, activeSessionID: nil, canAlertOnMac: false, now: start.addingTimeInterval(100)
        ))

        // Stop sends inactive if last sent was active or an active send was in flight.
        model.reset()
        XCTAssertFalse(model.shouldSendInactiveOnStop(inFlightActive: false))
        XCTAssertTrue(model.shouldSendInactiveOnStop(inFlightActive: true))
        model.markSent(active!, at: start)
        XCTAssertTrue(model.shouldSendInactiveOnStop(inFlightActive: false))

        // Idle >= 60 s or screen locked sends inactive.
        model.reset()
        let idle = model.makeUpdate(isAppActive: true, isScreenLocked: false, idleSeconds: 60, activeSessionID: "s1", canAlertOnMac: true)
        XCTAssertEqual(idle, PresenceUpdate(active: false, sessionID: nil, idleSeconds: 60))
        let locked = model.makeUpdate(isAppActive: true, isScreenLocked: true, idleSeconds: 0, activeSessionID: "s1", canAlertOnMac: true)
        XCTAssertEqual(locked, PresenceUpdate(active: false, sessionID: nil, idleSeconds: 0))

        // Older helper (404/405) stops retries and stop-time sends until reconnect reset.
        model.markUnsupported()
        XCTAssertFalse(model.shouldSendInactiveOnStop(inFlightActive: true))
        XCTAssertNil(model.nextUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 0, activeSessionID: "s1", canAlertOnMac: true, now: start
        ))
        model.reset()
        XCTAssertNotNil(model.nextUpdate(
            isAppActive: true, isScreenLocked: false, idleSeconds: 0, activeSessionID: "s1", canAlertOnMac: true, now: start
        ))
    }

    // MARK: - Preferences and PairedPhone

    func testNotificationsPreferenceDefaultsPersistsAndMigratesOldFlags() throws {
        let name = "net.oovra.hypergravity.mac.tests.notifications"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }

        let fresh = Preferences(defaults: defaults)
        XCTAssertEqual(fresh.notifications, .needsYou)

        fresh.notifications = .alsoReady
        XCTAssertEqual(Preferences(defaults: defaults).notifications, .alsoReady)

        defaults.removeObject(forKey: "Notifications")
        defaults.set(true, forKey: "NotifyWaiting")
        defaults.set(true, forKey: "NotifyDone")
        XCTAssertEqual(Preferences(defaults: defaults).notifications, .alsoReady)

        defaults.set(true, forKey: "NotifyWaiting")
        defaults.set(false, forKey: "NotifyDone")
        XCTAssertEqual(Preferences(defaults: defaults).notifications, .needsYou)

        defaults.set(false, forKey: "NotifyWaiting")
        defaults.set(true, forKey: "NotifyDone")
        XCTAssertEqual(Preferences(defaults: defaults).notifications, .off)
    }

    func testPairedPhoneDecodesHasPushWithOlderHelperDefault() throws {
        let base: [String: Any] = [
            "id": "p1",
            "name": "iPhone",
            "model": "iPhone17,1",
            "app": "2.0",
            "paired_at": "2026-12-25T10:00:00Z",
            "last_seen": "2026-12-26T01:00:00Z",
            "connected": true,
            "route": "relay",
        ]
        let oldPhone = try decode(PairedPhone.self, base)
        XCTAssertFalse(oldPhone.hasPush)

        var withPush = base
        withPush["has_push"] = true
        let newPhone = try decode(PairedPhone.self, withPush)
        XCTAssertTrue(newPhone.hasPush)

        var corrupt = base
        corrupt["has_push"] = "yes"
        XCTAssertFalse(try decode(PairedPhone.self, corrupt).hasPush)
    }
}
