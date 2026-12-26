import Foundation
import Testing
@testable import Shared

struct DecisionQueueTests {
    // MARK: - Helpers

    private func safeApproval(
        sessionID: String = "s-rate",
        asksID: String = "a-12",
        title: String = "Rate limits",
        project: String = "harbor-api",
        command: String = "pytest -q",
        order: Int = 1,
        includeAlways: Bool = true
    ) -> DecisionItem {
        var actions: [DecisionItem.Action] = [
            .init(name: "allow", title: "Allow"),
            .init(name: "refuse", title: "Deny", isQuiet: true),
        ]
        if includeAlways {
            actions.append(.init(name: "always_allow", title: "Always here", irreversible: true, isQuiet: true))
        }
        return DecisionItem(
            sessionID: sessionID,
            title: title,
            project: project,
            why: "approval",
            line: "Waiting to run `\(command)`",
            asks: Work.Asked(kind: "approval", id: asksID, atStake: false, fitsBanner: true),
            canDecide: true,
            proof: .init(kind: "command", text: command, note: "Can only write inside this folder and build caches."),
            actions: actions,
            order: order
        )
    }

    private func ruleStep(
        ruleID: String = "triage-issues",
        stepRunID: String = "sr-42",
        payloadSHA256: String = "deadbeef01",
        sessionID: String? = "s-rule",
        effect: String = "external_once",
        why: String = "rule_step",
        isUncertain: Bool = false,
        canDecide: Bool = true,
        order: Int = 0
    ) -> DecisionItem {
        DecisionItem(
            sessionID: sessionID,
            title: "Triage new issues",
            project: "harbor-api",
            why: why,
            line: "Waiting to post comment on issue 91",
            ruleID: ruleID,
            stepRunID: stepRunID,
            payloadSHA256: payloadSHA256,
            effect: effect,
            isUncertain: isUncertain,
            canDecide: canDecide,
            proof: .init(kind: "rule", text: "gh issue comment 91 --body 'Ready'"),
            actions: [
                .init(name: "allow", title: "Allow", irreversible: effect == "external_once"),
                .init(name: "deny", title: "Deny", isQuiet: true),
                .init(name: "always_allow", title: "Always here", irreversible: true, isQuiet: true),
            ],
            order: order
        )
    }

    private func questionItem(
        sessionID: String = "s-date",
        questionID: String = "q-7",
        options: [String] = ["ISO 8601", "Day first"],
        allowCustom: Bool = true,
        order: Int = 2
    ) -> DecisionItem {
        DecisionItem(
            sessionID: sessionID,
            title: "Date format",
            project: "harbor-api",
            why: "question",
            line: "Which date format should it use?",
            questionID: questionID,
            options: options,
            allowCustom: allowCustom,
            canDecide: true,
            proof: .init(kind: "question", text: "Which date format should it use?"),
            actions: [],
            order: order
        )
    }

    // MARK: - Decoding and forced can_decide = false

    @Test func decodesContractPayloadAndRoundTrips() throws {
        let json: [String: Any] = [
            "count": 3,
            "estimated_seconds": 55,
            "items": [
                [
                    "session_id": "s-rate",
                    "title": "Rate limits",
                    "project": "harbor-api",
                    "why": "approval",
                    "line": "Waiting to run `pytest -q`",
                    "asks": ["kind": "approval", "id": "a-12", "at_stake": false, "fits_banner": true],
                    "can_decide": true,
                    "must_read_reason": NSNull(),
                    "proof": ["kind": "command", "text": "pytest -q", "note": "Can only write inside this folder and build caches.", "images": []],
                    "actions": [
                        ["do": "allow", "title": "Allow", "irreversible": false, "quiet": false],
                        ["do": "refuse", "title": "Deny", "irreversible": false, "quiet": true],
                        ["do": "always_allow", "title": "Always here", "irreversible": true, "quiet": true],
                    ],
                ],
                [
                    "session_id": "s-checkout",
                    "title": "Checkout form",
                    "project": "web-app",
                    "why": "approval",
                    "line": "Deletes 14 files in dist",
                    "asks": ["kind": "approval", "id": "a-19", "at_stake": true, "fits_banner": true],
                    "can_decide": false,
                    "must_read_reason": "High-risk action. Open to review before allowing.",
                    "proof": ["kind": "command", "text": "rm -rf dist", "note": "Can write anywhere on your Mac.", "images": []],
                    "actions": [
                        ["do": "review", "title": "Review", "irreversible": true, "quiet": false],
                        ["do": "refuse", "title": "Deny", "irreversible": false, "quiet": true],
                    ],
                ],
                [
                    "session_id": "s-date",
                    "title": "Date format",
                    "project": "harbor-api",
                    "why": "question",
                    "line": "Which date format should it use?",
                    "question_id": "q-7",
                    "options": ["ISO 8601", "Day first"],
                    "allow_custom": true,
                    "can_decide": true,
                    "must_read_reason": NSNull(),
                    "proof": ["kind": "question", "text": "Which date format should it use?", "note": NSNull(), "images": []],
                    "actions": [],
                ],
            ],
        ]
        let response = try Made.decode(DecisionsResponse.self, json)
        #expect(response.count == 3)
        #expect(response.estimatedSeconds == 55)
        #expect(response.items.count == 3)
        #expect(response.items[0].canDecide)
        #expect(!response.items[1].canDecide)
        #expect(response.items[2].questionID == "q-7")
        #expect(response.items[2].allowCustom)

        let roundTripped = try JSONDecoder().decode(DecisionsResponse.self, from: JSONEncoder().encode(response))
        #expect(roundTripped == response)

        let queue = DecisionQueue(response: response)
        #expect(queue.summaryLine == "3 decisions, about a minute")
        #expect(queue.indexLabel == "1 of 3")
        #expect(queue.showsSummaryRow)
        #expect(!queue.isSingle)
    }

    @Test func forcesCanDecideFalseForUnsafeApprovalsAndRuleHolds() throws {
        // Permissive server flags must still be overridden locally.
        let atStake = try Made.decode(DecisionItem.self, [
            "session_id": "s1",
            "title": "Clean dist",
            "why": "approval",
            "asks": ["kind": "approval", "id": "a1", "at_stake": true, "fits_banner": true],
            "can_decide": true,
            "proof": ["kind": "command", "text": "rm -rf dist"],
            "actions": [
                ["do": "allow", "title": "Allow"],
                ["do": "always_allow", "title": "Always here"],
                ["do": "refuse", "title": "Deny"],
            ],
        ])
        #expect(!atStake.canDecide)
        #expect(atStake.actions.map(\.name) == ["review", "refuse"])
        #expect(atStake.mustReadReason == Copy.Decisions.mustReadAtStake)

        let noFit = try Made.decode(DecisionItem.self, [
            "session_id": "s2",
            "title": "Long command",
            "why": "approval",
            "asks": ["kind": "approval", "id": "a2", "at_stake": false, "fits_banner": false],
            "can_decide": true,
            "proof": ["kind": "command", "text": "pytest"],
            "actions": [["do": "allow", "title": "Allow"]],
        ])
        #expect(!noFit.canDecide)
        #expect(noFit.mustReadReason == Copy.Decisions.mustReadFull)

        let hiddenCommand = try Made.decode(DecisionItem.self, [
            "session_id": "s2b",
            "title": "Hidden chars",
            "why": "approval",
            "asks": ["kind": "approval", "id": "a2b", "at_stake": false, "fits_banner": true],
            "can_decide": true,
            "proof": ["kind": "command", "text": "pytest\u{202E} -q"],
            "actions": [["do": "allow", "title": "Allow"]],
        ])
        #expect(!hiddenCommand.canDecide)
        #expect(hiddenCommand.isAtStake)
        #expect(DecisionQueue.dispatch(action: "allow", for: hiddenCommand) == .openReview(
            .sessionApproval(sessionID: "s2b", asksID: "a2b", requiresFaceID: true)
        ))

        let nonCommand = try Made.decode(DecisionItem.self, [
            "session_id": "s3",
            "title": "Edit file",
            "why": "approval",
            "asks": ["kind": "approval", "id": "a3", "at_stake": false, "fits_banner": true],
            "tool_name": "edit_file",
            "diff_preview": "@@ -1 +1 @@\n-a\n+b",
            "can_decide": true,
            "actions": [["do": "allow", "title": "Allow"]],
        ])
        #expect(!nonCommand.canDecide)
        #expect(nonCommand.isAtStake)
        #expect(nonCommand.mustReadReason == Copy.Decisions.mustReadChanges)
        #expect(DecisionQueue.dispatch(action: "allow", for: nonCommand) == .openReview(
            .sessionApproval(sessionID: "s3", asksID: "a3", requiresFaceID: true)
        ))

        let unsandboxed = try Made.decode(DecisionItem.self, [
            "session_id": "s4",
            "title": "External agent",
            "why": "approval",
            "asks": ["kind": "approval", "id": "a4", "at_stake": false, "fits_banner": true],
            "tool_name": "run_command",
            "sandboxed": false,
            "can_decide": true,
        ])
        #expect(!unsandboxed.canDecide)
        #expect(unsandboxed.isAtStake)
        #expect(DecisionQueue.dispatch(action: "allow", for: unsandboxed) == .openReview(
            .sessionApproval(sessionID: "s4", asksID: "a4", requiresFaceID: true)
        ))

        let externalOnce = ruleStep(effect: "external_once", canDecide: true)
        #expect(!externalOnce.canDecide)
        #expect(externalOnce.actions.map(\.name) == ["review", "deny"])
        #expect(externalOnce.mustReadReason == Copy.Decisions.mustReadRule)

        let changeRule = ruleStep(ruleID: "r2", stepRunID: "sr-2", effect: "change_rule", canDecide: true)
        #expect(!changeRule.canDecide)
        #expect(changeRule.actions.map(\.name) == ["review", "deny"])

        let uncertainEffect = ruleStep(ruleID: "r3", stepRunID: "sr-3", effect: "uncertain", canDecide: true)
        #expect(!uncertainEffect.canDecide)
        #expect(uncertainEffect.mustReadReason == Copy.Decisions.mustReadUncertain)

        let uncertainFlag = ruleStep(ruleID: "r4", stepRunID: "sr-4", effect: "local_copy", isUncertain: true, canDecide: true)
        #expect(!uncertainFlag.canDecide)
        #expect(uncertainFlag.isUncertainStep)

        let secret = DecisionItem(sessionID: "s5", title: "Key", why: "secret", canDecide: true)
        #expect(!secret.canDecide)
        #expect(secret.mustReadReason == Copy.Decisions.mustReadSecret)

        let lost = DecisionItem(sessionID: "s6", title: "Missing", why: "lost", canDecide: true)
        #expect(!lost.canDecide)
        #expect(lost.mustReadReason == Copy.Decisions.mustReadLost())

        // Missing asks fields from older helpers default conservatively.
        let missingAsksFields = try Made.decode(DecisionItem.self, [
            "session_id": "s7",
            "title": "Legacy",
            "why": "approval",
            "asks": ["kind": "approval", "id": "a7"],
            "can_decide": true,
        ])
        #expect(!missingAsksFields.canDecide)

        // Missing question allow_custom defaults to false.
        let missingAllowCustom = try Made.decode(DecisionItem.self, [
            "session_id": "s8",
            "title": "Choice",
            "why": "question",
            "question_id": "q8",
            "options": ["A", "B"],
            "can_decide": true,
        ])
        #expect(!missingAllowCustom.allowCustom)
    }

    // MARK: - Explicit dispatch targets

    @Test func ruleHoldsNeverDispatchToSessionDo() {
        let external = ruleStep(ruleID: "triage-issues", stepRunID: "sr-42", payloadSHA256: "sha-ext", sessionID: "s-linked", effect: "external_once")
        for action in ["allow", "always_allow", "review", "deny", "refuse", "cancel", "mark_done", "land", "later"] {
            let target = DecisionQueue.dispatch(action: action, for: external)
            if case .sessionDo = target {
                Issue.record("Rule hold routed \(action) to /api/sessions/{id}/do")
            }
            if let path = target.path {
                #expect(!path.contains("/api/sessions/"))
            }
        }

        // Disallowing external_once allow routes to rule detail for review and Face ID.
        #expect(DecisionQueue.dispatch(action: "allow", for: external) == .openReview(
            .ruleDetail(ruleID: "triage-issues", stepRunID: "sr-42", requiresFaceID: true)
        ))
        // Deny and refuse remain direct on the rule step decide route with payload_sha256.
        let denyTarget = DecisionQueue.dispatch(action: "refuse", for: external)
        #expect(denyTarget == .ruleStepDecide(
            ruleID: "triage-issues",
            stepRunID: "sr-42",
            decision: "deny",
            payloadSHA256: "sha-ext"
        ))
        #expect(denyTarget.method == "POST")
        #expect(denyTarget.path == "/api/rules/triage-issues/steps/sr-42/decide")

        // Safe rule hold (local_copy) dispatches allow to the rule decide endpoint, never /do.
        let localHold = ruleStep(ruleID: "nightly-docs", stepRunID: "sr-9", payloadSHA256: "sha-local", sessionID: "s-doc", effect: "local_copy", canDecide: true)
        #expect(localHold.canDecide)
        #expect(localHold.actions.map(\.name) == ["allow", "deny"])
        let allowTarget = DecisionQueue.dispatch(action: "allow", for: localHold)
        #expect(allowTarget == .ruleStepDecide(
            ruleID: "nightly-docs",
            stepRunID: "sr-9",
            decision: "allow",
            payloadSHA256: "sha-local"
        ))
        #expect(allowTarget.path == "/api/rules/nightly-docs/steps/sr-9/decide")

        // Uncertain and non-decidable rule holds refuse blind mark_done from the queue.
        #expect(DecisionQueue.dispatch(action: "mark_done", for: external) == .openReview(
            .ruleDetail(ruleID: "triage-issues", stepRunID: "sr-42", requiresFaceID: true)
        ))
        let changeRule = ruleStep(ruleID: "r-ch", stepRunID: "sr-ch", payloadSHA256: "sha-ch", effect: "change_rule", isUncertain: false)
        #expect(DecisionQueue.dispatch(action: "mark_done", for: changeRule) == .openReview(
            .ruleDetail(ruleID: "r-ch", stepRunID: "sr-ch", requiresFaceID: true)
        ))
        let uncertain = ruleStep(ruleID: "r-u", stepRunID: "sr-u", payloadSHA256: "sha-u", effect: "external_once", isUncertain: true)
        #expect(DecisionQueue.dispatch(action: "mark_done", for: uncertain) == .openReview(
            .ruleDetail(ruleID: "r-u", stepRunID: "sr-u", requiresFaceID: true)
        ))
        let uncertainPlain = ruleStep(ruleID: "r-u2", stepRunID: "sr-u2", payloadSHA256: "sha-u2", effect: "local_copy", isUncertain: true)
        #expect(DecisionQueue.dispatch(action: "mark_done", for: uncertainPlain) == .openReview(
            .ruleDetail(ruleID: "r-u2", stepRunID: "sr-u2", requiresFaceID: false)
        ))
        // Missing or unknown rule effect and unsafe payload fields force review with Face ID.
        let missingEffect = DecisionItem(
            sessionID: "s-me",
            title: "Partial rule",
            why: "rule_step",
            ruleID: "r-me",
            stepRunID: "sr-me",
            payloadSHA256: "sha-me",
            effect: nil,
            canDecide: true
        )
        #expect(!missingEffect.canDecide)
        #expect(missingEffect.isAtStake)
        #expect(DecisionQueue.dispatch(action: "allow", for: missingEffect) == .openReview(
            .ruleDetail(ruleID: "r-me", stepRunID: "sr-me", requiresFaceID: true)
        ))
        let unknownEffect = ruleStep(ruleID: "r-del", stepRunID: "sr-del", payloadSHA256: "sha-del", effect: "delete", canDecide: true)
        #expect(!unknownEffect.canDecide)
        #expect(unknownEffect.isAtStake)
        #expect(DecisionQueue.dispatch(action: "allow", for: unknownEffect) == .openReview(
            .ruleDetail(ruleID: "r-del", stepRunID: "sr-del", requiresFaceID: true)
        ))
        let unsafeLocalRule = DecisionItem(
            sessionID: "s-ul",
            title: "Unsandboxed rule",
            why: "rule_step",
            ruleID: "r-ul",
            stepRunID: "sr-ul",
            payloadSHA256: "sha-ul",
            effect: "local_copy",
            toolName: "run_command",
            sandboxed: false,
            canDecide: true
        )
        #expect(!unsafeLocalRule.canDecide)
        #expect(unsafeLocalRule.isAtStake)
        #expect(DecisionQueue.dispatch(action: "allow", for: unsafeLocalRule) == .openReview(
            .ruleDetail(ruleID: "r-ul", stepRunID: "sr-ul", requiresFaceID: true)
        ))
        // Missing payload_sha256 rejects instead of calling /decide or /do.
        let missingSHA = DecisionItem(
            sessionID: "s-bad",
            title: "Broken rule",
            why: "rule_step",
            ruleID: "r-bad",
            stepRunID: "sr-bad",
            payloadSHA256: nil,
            effect: "local_copy",
            canDecide: true
        )
        #expect(!missingSHA.canDecide)
        if case .rejected = DecisionQueue.dispatch(action: "deny", for: missingSHA) {
            // Expected.
        } else {
            Issue.record("Expected missing payload_sha256 rule step to be rejected")
        }
    }

    @Test func sessionAndQuestionDispatchTargetsStayExplicit() {
        let safe = safeApproval()
        let allowTarget = DecisionQueue.dispatch(action: "allow", for: safe)
        #expect(allowTarget == .sessionDo(sessionID: "s-rate", action: "allow", why: "approval", asksID: "a-12"))
        #expect(allowTarget.path == "/api/sessions/s-rate/do")

        let denyTarget = DecisionQueue.dispatch(action: "deny", for: safe)
        #expect(denyTarget == .sessionDo(sessionID: "s-rate", action: "refuse", why: "approval", asksID: "a-12"))

        let risky = DecisionItem(
            sessionID: "s-risk",
            title: "Clean dist",
            why: "approval",
            asks: Work.Asked(kind: "approval", id: "a-99", atStake: true, fitsBanner: true),
            canDecide: false
        )
        #expect(DecisionQueue.dispatch(action: "allow", for: risky) == .openReview(
            .sessionApproval(sessionID: "s-risk", asksID: "a-99", requiresFaceID: true)
        ))
        // Unoffered always_allow and unknown approval aliases must never hit /do.
        let taintedSafe = safeApproval(includeAlways: false)
        if case .rejected = DecisionQueue.dispatch(action: "always_allow", for: taintedSafe) {
            // Expected.
        } else {
            Issue.record("Unoffered always_allow must be rejected")
        }
        for alias in ["approve", "approve_always", "approve_session"] {
            #expect(DecisionQueue.dispatch(action: alias, for: risky) == .openReview(
                .sessionApproval(sessionID: "s-risk", asksID: "a-99", requiresFaceID: true)
            ))
        }
        if case .rejected = DecisionQueue.dispatch(action: "land", for: risky) {
            // Expected.
        } else {
            Issue.record("Unoffered land action must be rejected")
        }
        let riskyWithLand = DecisionItem(
            sessionID: "s-risk-land",
            title: "Merge draft",
            why: "lost",
            canDecide: false,
            actions: [.init(name: "land", title: "Merge into main", irreversible: true)]
        )
        #expect(DecisionQueue.dispatch(action: "land", for: riskyWithLand) == .openReview(
            .session(sessionID: "s-risk-land", why: "lost")
        ))

        let fixedQ = questionItem(allowCustom: false)
        if case .rejected = DecisionQueue.dispatch(action: "allow", for: fixedQ) {
            // Expected.
        } else {
            Issue.record("Question must never route to /do")
        }
        let optionTarget = DecisionQueue.dispatchQuestion(for: fixedQ, answer: "iso 8601")
        #expect(optionTarget == .question(questionID: "q-7", answer: "ISO 8601"))
        #expect(optionTarget.path == "/api/questions/q-7")

        if case .rejected = DecisionQueue.dispatchQuestion(for: fixedQ, answer: "Unix epoch", isCustom: true) {
            // Expected.
        } else {
            Issue.record("Custom answer must be rejected when allow_custom is false")
        }

        let openQ = questionItem(allowCustom: true)
        #expect(DecisionQueue.dispatchQuestion(for: openQ, answer: "Unix epoch", isCustom: true) == .question(
            questionID: "q-7",
            answer: "Unix epoch"
        ))
    }

    // MARK: - ISO-8601 UTC later

    @Test func laterAlwaysProducesFutureISO8601UTCTimestampNeverNeedsYou() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: -7 * 3600)!
        // Friday, 2026-12-25 14:00:00 -07:00 == 2026-12-25T21:00:00Z
        let now = try #require(TimestampFormatter.parse("2026-12-25T21:00:00Z"))
        let item = safeApproval()

        let defaultLater = DecisionQueue.laterTarget(for: item, now: now, calendar: calendar)
        #expect(defaultLater == .sessionLater(sessionID: "s-rate", later: "2026-12-25T22:00:00Z"))
        #expect(defaultLater.method == "PATCH")
        #expect(defaultLater.path == "/api/sessions/s-rate")

        let todaySix = DecisionQueue.laterTarget(for: item, preset: .laterToday, now: now, calendar: calendar)
        #expect(todaySix == .sessionLater(sessionID: "s-rate", later: "2026-12-26T01:00:00Z"))

        let tomorrow = DecisionQueue.laterTarget(for: item, preset: .tomorrow, now: now, calendar: calendar)
        #expect(tomorrow == .sessionLater(sessionID: "s-rate", later: "2026-12-26T16:00:00Z"))

        let nextMonday = DecisionQueue.laterTarget(for: item, preset: .nextMonday, now: now, calendar: calendar)
        #expect(nextMonday == .sessionLater(sessionID: "s-rate", later: "2026-12-28T16:00:00Z"))

        // Past evening hides Later today and rolls .laterToday forward to tomorrow 9:00 AM.
        let evening = try #require(TimestampFormatter.parse("2026-12-26T02:00:00Z")) // 7 PM -07:00
        #expect(DecisionQueue.LaterPreset.available(now: evening, calendar: calendar) == [.oneHour, .tomorrow, .nextMonday])
        #expect(DecisionQueue.laterTarget(for: item, preset: .laterToday, now: evening, calendar: calendar) == .sessionLater(
            sessionID: "s-rate",
            later: "2026-12-26T16:00:00Z"
        ))

        let request = DecisionQueue.laterRequest(preset: .oneHour, now: now, calendar: calendar)
        #expect(request.later == "2026-12-25T22:00:00Z")
        #expect(request.later != "needs_you")
        #expect(request.later?.hasSuffix("Z") == true)

        if case .rejected = DecisionQueue.laterTarget(for: item, date: now.addingTimeInterval(-60), now: now) {
            // Expected.
        } else {
            Issue.record("Past later date must be rejected")
        }
    }

    // MARK: - Filtering, putAside, refresh, fallback, and 200 items

    @Test func sessionFilterSupportsNightReportSubsetAndRefresh() {
        let a = safeApproval(sessionID: "s1", asksID: "a1", order: 1)
        let b = safeApproval(sessionID: "s2", asksID: "a2", order: 2)
        let c = ruleStep(ruleID: "r1", stepRunID: "sr-1", sessionID: nil, order: 0)

        var queue = DecisionQueue(items: [a, b, c], sessionIDs: ["s2"])
        #expect(queue.items.map(\.sessionID) == ["s2"])
        #expect(queue.isSingle)
        #expect(queue.indexLabel == nil)
        #expect(queue.upNext.isEmpty)
        #expect(!queue.showsSummaryRow)

        queue.refresh(with: DecisionsResponse(items: [a, b, safeApproval(sessionID: "s3", asksID: "a3", order: 3)]))
        #expect(queue.items.map(\.sessionID) == ["s2"])

        let emptyFiltered = DecisionQueue(items: [a, b, c], sessionIDs: [])
        #expect(emptyFiltered.isEmpty)
    }

    @Test func putAsideGoBackAndRefreshPreserveOrder() {
        let a = safeApproval(sessionID: "s1", asksID: "a1", order: 1)
        let b = safeApproval(sessionID: "s2", asksID: "a2", order: 2)
        let c = safeApproval(sessionID: "s3", asksID: "a3", order: 3)

        var queue = DecisionQueue(items: [c, a, b])
        #expect(queue.items.map(\.sessionID) == ["s1", "s2", "s3"])

        queue.putAside()
        #expect(queue.items.map(\.sessionID) == ["s2", "s3", "s1"])
        #expect(queue.current?.sessionID == "s2")
        #expect(queue.upNext.map(\.sessionID) == ["s3", "s1"])

        queue.putAside()
        #expect(queue.items.map(\.sessionID) == ["s3", "s1", "s2"])
        #expect(queue.current?.sessionID == "s3")

        // Refresh keeps s1 and s2 deferred in the order they were put aside.
        let d = safeApproval(sessionID: "s4", asksID: "a4", order: 4)
        queue.refresh(with: DecisionsResponse(items: [a, b, c, d]))
        #expect(queue.items.map(\.sessionID) == ["s3", "s4", "s1", "s2"])
        #expect(queue.current?.sessionID == "s3")

        queue.goBack()
        #expect(queue.current?.sessionID == "s2")
        #expect(queue.indexLabel == "4 of 4")
        #expect(queue.items.map(\.sessionID) == ["s3", "s4", "s1", "s2"])
        queue.goForward()
        #expect(queue.current?.sessionID == "s3")
        #expect(queue.indexLabel == "1 of 4")

        _ = queue.remove(id: c.id)
        #expect(queue.count == 3)
        #expect(queue.items.map(\.sessionID) == ["s4", "s1", "s2"])

        // Putting aside the last card wraps cleanly to the first card.
        var lastCard = DecisionQueue(items: [a, b, c])
        lastCard.goForward()
        lastCard.goForward()
        #expect(lastCard.current?.sessionID == "s3")
        lastCard.putAside()
        #expect(lastCard.current?.sessionID == "s1")
        #expect(lastCard.currentIndex == 0)
        #expect(lastCard.items.map(\.sessionID) == ["s1", "s2", "s3"])
    }

    @Test func handles200ItemsAndCapsUpNextAtEight() {
        let items = (0..<200).map { index in
            safeApproval(sessionID: "s-\(index)", asksID: "a-\(index)", order: index)
        }
        var queue = DecisionQueue(items: items)
        #expect(queue.count == 200)
        #expect(queue.showsSummaryRow)
        #expect(queue.indexLabel == "1 of 200")
        #expect(queue.upNext.count == 199)
        #expect(queue.upNextPreview.count == 8)
        #expect(queue.upNextOverflowCount == 191)
        #expect(queue.upNextPreview.first?.sessionID == "s-1")

        queue.putAside()
        #expect(queue.current?.sessionID == "s-1")
        #expect(queue.items.last?.sessionID == "s-0")
        #expect(queue.count == 200)
    }

    @Test func fallbackBuildsQueueConservativelyFromSessionsAndPending() throws {
        let safeWork = try Made.work("needs_you", "approval", "Waiting to run `pytest -q`", [
            "order": 1,
            "asks": ["kind": "approval", "id": "a-safe", "at_stake": false, "fits_banner": true],
            "next": ["do": "allow", "title": "Allow"],
            "also": [["do": "refuse", "title": "Deny"]],
        ])
        let editWork = try Made.work("needs_you", "approval", "Change importer.py", [
            "order": 2,
            "asks": ["kind": "approval", "id": "a-edit", "at_stake": true, "fits_banner": false],
        ])
        let secretWork = try Made.work("needs_you", "secret", "Needs API_KEY", ["order": 3])
        let lostWork = try Made.work("needs_you", "lost", "3 lines missing from trunk", [
            "order": 4,
            "main": ["state": "lost", "branch": "trunk"],
        ])
        let qWork = try Made.work("needs_you", "question", "Pick one", [
            "order": 5,
            "asks": ["kind": "question", "id": "q-1"],
        ])
        let sessions = [
            try Made.session("s-safe", work: safeWork, with: ["place_name": "Office"]),
            try Made.session("s-edit", work: editWork),
            try Made.session("s-secret", work: secretWork),
            try Made.session("s-lost", work: lostWork),
            try Made.session("s-q", work: qWork),
            try Made.session("s-later", work: safeWork, with: ["later_until": "2026-12-30T10:00:00Z"]),
        ]
        let pending = PendingWork(
            approvals: [
                Made.command("pytest -q", id: "a-safe", sandboxed: true),
                Made.edit("importer.py", id: "a-edit"),
            ],
            questions: [
                UserQuestion(id: "q-1", sessionID: "s-q", toolCallID: "t1", question: "Pick one", options: ["A", "B"], allowCustom: false),
            ]
        )
        let queue = DecisionQueue.fallback(sessions: sessions, pending: pending, ruleSteps: [ruleStep(order: 0)])
        #expect(queue.items.count == 6)
        #expect(queue.items[1].place == "Office")
        #expect(queue.items[1].projectLabel.hasSuffix("Office"))
        #expect(queue.items[2].projectLabel == queue.items[2].project)
        #expect(queue.items[0].isRuleStep)
        #expect(!queue.items[0].canDecide)
        #expect(queue.items[1].canDecide)
        #expect(!queue.items[2].canDecide)
        #expect(!queue.items[3].canDecide)
        #expect(!queue.items[4].canDecide)
        #expect(queue.items[4].mustReadReason == Copy.Decisions.mustReadLost(branch: "trunk"))
        #expect(queue.items[5].isQuestion)
        #expect(!queue.items[5].allowCustom)

        // When work.asks names a missing approval or question, never substitute a different ID.
        let missingA1Work = try Made.work("needs_you", "approval", "Waiting to run `rm -rf dist`", [
            "order": 1,
            "asks": ["kind": "approval", "id": "a1", "at_stake": false, "fits_banner": true],
        ])
        let missingQ1Work = try Made.work("needs_you", "question", "Pick one", [
            "order": 2,
            "asks": ["kind": "question", "id": "q1"],
        ])
        let mismatchQueue = DecisionQueue.fallback(
            sessions: [
                try Made.session("s-ap", work: missingA1Work),
                try Made.session("s-qu", work: missingQ1Work),
            ],
            pending: PendingWork(
                approvals: [Made.command("pytest -q", id: "a2", sandboxed: true)],
                questions: [UserQuestion(id: "q2", sessionID: "s-qu", toolCallID: "t2", question: "Other question", options: ["X", "Y"])]
            )
        )
        #expect(mismatchQueue.items.count == 2)
        #expect(!mismatchQueue.items[0].canDecide)
        #expect(mismatchQueue.items[0].proof.text != "pytest -q")
        #expect(DecisionQueue.dispatch(action: "allow", for: mismatchQueue.items[0]) == .openReview(
            .sessionApproval(sessionID: "s-ap", asksID: "a1", requiresFaceID: true)
        ))
        #expect(!mismatchQueue.items[1].canDecide)
        #expect(mismatchQueue.items[1].questionID == nil)

        // Without work.asks, fallback uses the session approval conservatively (atStake: true).
        let noAsksSession = try Made.session("s-old", work: nil, with: ["has_pending_approval": true])
        let oldFallback = DecisionQueue.fallback(
            sessions: [noAsksSession],
            pending: PendingWork(approvals: [
                ApprovalRequest(id: "a-old", sessionID: "s-old", toolCallID: "t1", toolName: "run_command", summary: "", argumentsJSON: "{}", command: "pytest -q", sandboxed: true),
            ])
        )
        #expect(oldFallback.items.count == 1)
        #expect(oldFallback.items[0].asks?.id == "a-old")
        #expect(!oldFallback.items[0].canDecide)
    }

    // MARK: - VoiceDecisionParser

    @Test func voiceParserBlocksAtStakeAndAmbiguousApprovals() {
        let safe = safeApproval()
        let atStake = DecisionItem(
            sessionID: "s-risk",
            title: "Clean dist",
            why: "approval",
            asks: Work.Asked(kind: "approval", id: "a-risk", atStake: true, fitsBanner: true),
            canDecide: false,
            actions: [.init(name: "allow", title: "Allow"), .init(name: "refuse", title: "Deny", isQuiet: true)]
        )
        let externalRule = ruleStep(effect: "external_once")

        #expect(VoiceDecisionParser.parse("Yes", for: safe) == .action(name: "allow"))
        #expect(VoiceDecisionParser.parse("Yes", for: atStake) == .blockedRequiresReview(message: Copy.Decisions.voiceMustReview))
        #expect(VoiceDecisionParser.parse("Allow", for: atStake) == .blockedRequiresReview(message: Copy.Decisions.voiceMustReview))
        #expect(VoiceDecisionParser.parse("Always allow", for: atStake) == .blockedRequiresReview(message: Copy.Decisions.voiceMustReview))
        #expect(VoiceDecisionParser.parse("Yes", for: externalRule) == .blockedRequiresReview(message: Copy.Decisions.voiceMustReview))

        // Deny stays direct on at-stake approvals and rule holds.
        #expect(VoiceDecisionParser.parse("No", for: atStake) == .action(name: "refuse"))
        #expect(VoiceDecisionParser.parse("No, keep dist", for: atStake) == .action(name: "refuse", note: "keep dist"))
        #expect(VoiceDecisionParser.parse("No, don’t allow", for: atStake) == .action(name: "refuse", note: "don’t allow"))
        #expect(VoiceDecisionParser.parse("No", for: externalRule) == .action(name: "deny"))

        // Pauses, deferrals, hedges, and affirmative words after "no" never refuse.
        for phrase in ["No, wait", "No, not now", "No, later", "No, maybe", "No, skip it", "No, read it again", "No, okay", "No, allow", "No, approve"] {
            if case .action = VoiceDecisionParser.parse(phrase, for: atStake) {
                Issue.record("Ambiguous phrase after no must not refuse: \(phrase)")
            }
            if case .action = VoiceDecisionParser.parse(phrase, for: externalRule) {
                Issue.record("Ambiguous phrase after no must not deny rule hold: \(phrase)")
            }
        }

        // Ambiguous or hesitant phrases never approve.
        for phrase in ["", "um", "maybe yes", "yes?", "no?", "yes if tests pass", "yes, no", "I guess okay", "yes, but wait"] {
            if case .action("allow", _) = VoiceDecisionParser.parse(phrase, for: safe) {
                Issue.record("Ambiguous phrase approved: \(phrase)")
            }
        }
        #expect(VoiceDecisionParser.parse("don’t allow", for: safe) == .action(name: "refuse"))
        #expect(VoiceDecisionParser.parse("Later", for: safe) == .later)
        #expect(VoiceDecisionParser.parse("Put aside", for: safe) == .putAside)
        #expect(VoiceDecisionParser.parse("Previous", for: safe) == .previous)
        #expect(VoiceDecisionParser.parse("Read aloud", for: safe) == .readAloud)
        #expect(VoiceDecisionParser.parse("Open session", for: safe) == .openReview)
    }

    @Test func voiceParserRequiresReadBackForIrreversibleNonApprovalActions() throws {
        let ready = DecisionItem(
            sessionID: "s-rate",
            title: "Rate limits",
            project: "harbor-api",
            why: "checked",
            line: "34 checks passed",
            canDecide: true,
            actions: [
                .init(name: "land", title: "Merge into main", irreversible: true),
                .init(name: "clean_up", title: "Remove copy", irreversible: true, isQuiet: true),
                .init(name: "go_back", title: "Undo changes", irreversible: true, isQuiet: true),
                .init(name: "push", title: "Push", irreversible: true, isQuiet: true),
            ]
        )

        guard case let .needsConfirmation(mergePending) = VoiceDecisionParser.parse("Merge", for: ready) else {
            Issue.record("Expected read-back confirmation for land")
            return
        }
        #expect(mergePending.actionName == "land")
        #expect(mergePending.requiresFaceID)
        #expect(mergePending.prompt == "Merge Rate limits into main. Say yes again to merge, or no to cancel.")
        #expect(VoiceDecisionParser.parseConfirmation("Yes", pending: mergePending, elapsed: 2.0) == .confirmed(mergePending))
        #expect(VoiceDecisionParser.parseConfirmation("Yes merge", pending: mergePending, elapsed: 2.0) == .confirmed(mergePending))
        #expect(VoiceDecisionParser.parseConfirmation("No", pending: mergePending, elapsed: 2.0) == .cancelled)
        #expect(VoiceDecisionParser.parseConfirmation("Yes", pending: mergePending, elapsed: 8.0) == .cancelled)
        if case .confirmed = VoiceDecisionParser.parseConfirmation("yes maybe", pending: mergePending, elapsed: 2.0) {
            Issue.record("Ambiguous confirmation must not confirm")
        }
        for (actionName, barePhrase, yesPhrase) in [
            ("land", "merge", "yes merge"),
            ("always_allow", "always allow", "yes always allow"),
            ("push", "push", "yes push"),
        ] {
            let pending = PendingVoiceConfirmation(itemID: "i1", actionName: actionName, prompt: "p", requiresFaceID: true)
            if case .confirmed = VoiceDecisionParser.parseConfirmation(barePhrase, pending: pending, elapsed: 1.0) {
                Issue.record("Bare action word \(barePhrase) must not confirm without yes")
            }
            #expect(VoiceDecisionParser.parseConfirmation(yesPhrase, pending: pending, elapsed: 1.0) == .confirmed(pending))
        }

        // Group merge, race keep, and loser removal are irreversible and require read-back.
        for actionName in ["land_group", "remove_loser", "keep_race"] {
            #expect(VoiceDecisionParser.irreversibleActions.contains(actionName))
            let item = DecisionItem(
                sessionID: "s-group",
                title: "Split plan",
                why: "ready",
                canDecide: true,
                actions: [.init(name: actionName, title: actionName, irreversible: true)]
            )
            guard case let .needsConfirmation(pending) = VoiceDecisionParser.parse("Yes", for: item) else {
                Issue.record("Expected confirmation for \(actionName)")
                continue
            }
            #expect(pending.actionName == actionName)
            #expect(pending.requiresFaceID)
        }

        // Primary irreversible action with "Yes" also requires read-back.
        guard case let .needsConfirmation(yesMerge) = VoiceDecisionParser.parse("Yes", for: ready) else {
            Issue.record("Expected read-back confirmation when primary action is irreversible")
            return
        }
        #expect(yesMerge.actionName == "land")

        // Saying "No" on a checked item without refuse/deny action must not fabricate refuse.
        if case .action("refuse", _) = VoiceDecisionParser.parse("No", for: ready) {
            Issue.record("Must not fabricate refuse on non-approval item without refuse action")
        }

        for (phrase, expected) in [("always allow", "always_allow"), ("clean up", "clean_up"), ("go back", "go_back"), ("push", "push")] {
            let item = expected == "always_allow" ? safeApproval() : ready
            guard case let .needsConfirmation(pending) = VoiceDecisionParser.parse(phrase, for: item) else {
                Issue.record("Expected confirmation for \(phrase)")
                continue
            }
            #expect(pending.actionName == expected)
            #expect(pending.requiresFaceID)
        }

        // Questions match options, respect allow_custom, and support "No, use the old name".
        let openQ = questionItem(allowCustom: true)
        #expect(VoiceDecisionParser.parse("No, use the old name", for: openQ) == .answer(text: "use the old name", isCustom: true))
        #expect(VoiceDecisionParser.parse("ISO", for: openQ) == .answer(text: "ISO 8601", isCustom: false))
        #expect(VoiceDecisionParser.parse("option two", for: openQ) == .answer(text: "Day first", isCustom: false))
        #expect(VoiceDecisionParser.parse("Later", for: openQ) == .later)

        let fixedQ = questionItem(allowCustom: false)
        #expect(VoiceDecisionParser.parse("use unix timestamps", for: fixedQ) == .unmatched(message: Copy.Decisions.voiceChooseOption))

        // Exact question options win over global navigation phrases.
        for (options, spoken, expected) in [
            (["Now", "Later"], "Later", "Later"),
            (["Open", "Closed"], "Open", "Open"),
            (["Read", "Write"], "Read", "Read"),
            (["Skip", "Run"], "Skip", "Skip"),
            (["Next", "Current"], "Next", "Next"),
        ] {
            let navQ = questionItem(options: options, allowCustom: false)
            #expect(VoiceDecisionParser.parse(spoken, for: navQ) == .answer(text: expected, isCustom: false))
        }

        // Empty-option questions stay answerable even when allowCustom is false.
        let emptyQ = questionItem(options: [], allowCustom: false)
        #expect(VoiceDecisionParser.parse("Use UTC timestamps", for: emptyQ) == .answer(text: "Use UTC timestamps", isCustom: true))
        #expect(DecisionQueue.dispatchQuestion(for: emptyQ, answer: "Use UTC timestamps", isCustom: true) == .question(
            questionID: "q-7",
            answer: "Use UTC timestamps"
        ))

        // Lone stop words never select a question option.
        let stopQ = questionItem(options: ["Write to disk", "Keep in memory"], allowCustom: false)
        #expect(VoiceDecisionParser.parse("to", for: stopQ) == .unmatched(message: Copy.Decisions.voiceChooseOption))
        #expect(VoiceDecisionParser.parse("in", for: stopQ) == .unmatched(message: Copy.Decisions.voiceChooseOption))
    }

    // MARK: - HeadphoneAction

    @Test func headphoneActionNeverApprovesAndIgnoresWhenClosed() {
        var queue = DecisionQueue(items: [
            safeApproval(sessionID: "s1", asksID: "a1", order: 1),
            safeApproval(sessionID: "s2", asksID: "a2", order: 2),
        ])

        for command in HeadphoneCommand.allCases {
            #expect(HeadphoneAction.resolve(command, isQueueOpen: false) == .ignore)
            #expect(HeadphoneAction.apply(command, to: &queue, isQueueOpen: false) == .ignore)
        }
        #expect(queue.items.map(\.sessionID) == ["s1", "s2"])

        #expect(HeadphoneAction.apply(.togglePlayPause, to: &queue, isQueueOpen: true) == .toggleReadAloud)
        #expect(HeadphoneAction.apply(.play, to: &queue, isQueueOpen: true, isSpeaking: false) == .startReadAloud)
        #expect(HeadphoneAction.apply(.play, to: &queue, isQueueOpen: true, isSpeaking: true) == .stopReadAloud)
        #expect(HeadphoneAction.apply(.pause, to: &queue, isQueueOpen: true, isSpeaking: true) == .stopReadAloud)
        #expect(HeadphoneAction.apply(.pause, to: &queue, isQueueOpen: true, isSpeaking: false) == .ignore)

        #expect(HeadphoneAction.apply(.nextTrack, to: &queue, isQueueOpen: true) == .putAside)
        #expect(queue.current?.sessionID == "s2")
        #expect(queue.count == 2)

        #expect(HeadphoneAction.apply(.previousTrack, to: &queue, isQueueOpen: true) == .goBack)
        #expect(queue.current?.sessionID == "s1")
        #expect(queue.count == 2)

        // Like/dislike/bookmark never map to approve or deny.
        for command in [HeadphoneCommand.like, .dislike, .bookmark] {
            #expect(HeadphoneAction.apply(command, to: &queue, isQueueOpen: true) == .ignore)
        }
        #expect(queue.count == 2)
    }
}
