import Foundation
import Testing
@testable import Shared

private func repoRootURL() -> URL {
    URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
}

private func readRepoFile(_ relativePath: String) throws -> String {
    let url = repoRootURL().appendingPathComponent(relativePath)
    return try String(contentsOf: url, encoding: .utf8)
}

private func functionBody(named signature: String, in source: String) -> String? {
    guard let start = source.range(of: signature) else { return nil }
    let tail = source[start.lowerBound...]
    guard let openBrace = tail.firstIndex(of: "{") else { return nil }
    var depth = 0
    var cursor = openBrace
    while cursor < tail.endIndex {
        let ch = tail[cursor]
        if ch == "{" { depth += 1 }
        if ch == "}" {
            depth -= 1
            if depth == 0 {
                return String(tail[openBrace...cursor])
            }
        }
        cursor = tail.index(after: cursor)
    }
    return nil
}

struct GlanceIntentsTests {
    // MARK: - IntentPolicy and DecisionQueue rules for AnswerSessionIntent / StartSessionIntent

    @Test func startModeAndActionPoliciesExcludeAutoAndAlwaysAllow() {
        #expect(IntentPolicy.StartMode.allCases == [.ask, .plan, .agent])
        #expect(IntentPolicy.startMode(from: "auto") == nil)
        #expect(IntentPolicy.validateStart(project: "/work/app", prompt: "Fix test", mode: "bypass") == .failure(.disallowedMode("bypass")))
        #expect(IntentPolicy.validateStart(project: "/work/app", prompt: "Fix test", mode: "auto") == .failure(.disallowedMode("auto")))
        #expect(IntentPolicy.validateStart(project: "/work/app", prompt: "Fix test", mode: "agent") == .success(.init(project: "/work/app", prompt: "Fix test", mode: .agent)))

        #expect(IntentPolicy.checkAction("always_allow", canDecide: true) == .forbiddenAlwaysAllow)
        #expect(IntentPolicy.checkAction("approve_always", canDecide: true) == .forbiddenAlwaysAllow)
        #expect(IntentPolicy.checkAction("approve_hook", canDecide: true) == .forbiddenAlwaysAllow)
        #expect(IntentPolicy.checkAction("allow", canDecide: false) == .needsAppReview)
        #expect(IntentPolicy.checkAction("allow", canDecide: true) == .proceed(action: "allow"))
        #expect(IntentPolicy.checkAction("refuse", canDecide: true) == .proceed(action: "refuse"))
    }

    @Test func answerIntentRuleHoldsNeverHitSessionDoAndUsePayloadHash() {
        let safeRule = DecisionItem(
            sessionID: "s-linked",
            title: "Nightly check",
            project: "harbor-api",
            why: "rule_step",
            line: "Run local check",
            ruleID: "nightly-check",
            stepRunID: "sr-10",
            payloadSHA256: "sha256-safe",
            effect: "local_copy",
            canDecide: true,
            proof: .init(kind: "rule", text: "pytest -q"),
            actions: [
                .init(name: "allow", title: "Allow"),
                .init(name: "deny", title: "Deny", isQuiet: true),
            ]
        )

        let allowDispatch = DecisionQueue.dispatch(action: "allow", for: safeRule)
        #expect(allowDispatch == .ruleStepDecide(
            ruleID: "nightly-check",
            stepRunID: "sr-10",
            decision: "allow",
            payloadSHA256: "sha256-safe"
        ))
        #expect(allowDispatch.path == "/api/rules/nightly-check/steps/sr-10/decide")

        let denyDispatch = DecisionQueue.dispatch(action: "refuse", for: safeRule)
        #expect(denyDispatch == .ruleStepDecide(
            ruleID: "nightly-check",
            stepRunID: "sr-10",
            decision: "deny",
            payloadSHA256: "sha256-safe"
        ))
        #expect(denyDispatch.path == "/api/rules/nightly-check/steps/sr-10/decide")

        for effect in ["external_once", "change_rule", "uncertain"] {
            let restricted = DecisionItem(
                sessionID: "s-linked",
                title: "External step",
                project: "harbor-api",
                why: "rule_step",
                line: "Post comment",
                ruleID: "triage",
                stepRunID: "sr-42",
                payloadSHA256: "sha256-ext",
                effect: effect,
                isUncertain: effect == "uncertain",
                canDecide: true,
                proof: .init(kind: "rule", text: "gh issue comment 1"),
                actions: [
                    .init(name: "allow", title: "Allow"),
                    .init(name: "deny", title: "Deny", isQuiet: true),
                ]
            )
            #expect(!restricted.canDecide)
            #expect(IntentPolicy.checkAction("allow", canDecide: restricted.canDecide) == .needsAppReview)
            let dispatch = DecisionQueue.dispatch(action: "allow", for: restricted)
            if case .sessionDo = dispatch {
                Issue.record("Rule step with effect \(effect) must never route to /do")
            }
            #expect(dispatch == .openReview(.ruleDetail(ruleID: "triage", stepRunID: "sr-42", requiresFaceID: true)))
        }
    }

    @Test func answerIntentQuestionsEnforceAllowCustomAndApprovalsCheckAsks() {
        let lockedQuestion = DecisionItem(
            sessionID: "s-q",
            title: "Choose format",
            project: "harbor-api",
            why: "question",
            line: "Which format?",
            questionID: "q-1",
            options: ["JSON", "YAML"],
            allowCustom: false,
            canDecide: true
        )
        #expect(IntentPolicy.validateQuestionAnswer("TOML", options: lockedQuestion.options, allowCustom: false) == .customNotAllowed)
        if case .rejected = DecisionQueue.dispatchQuestion(for: lockedQuestion, answer: "TOML", isCustom: true) {
            // Expected.
        } else {
            Issue.record("Custom answer must be rejected when allow_custom is false")
        }
        #expect(IntentPolicy.validateQuestionAnswer("JSON", options: lockedQuestion.options, allowCustom: false) == .accepted("JSON"))

        let safeApproval = DecisionItem(
            sessionID: "s-a",
            title: "Run tests",
            project: "harbor-api",
            why: "approval",
            line: "Waiting to run `npm test`",
            asks: Work.Asked(kind: "approval", id: "a-5", atStake: false, fitsBanner: true),
            canDecide: true,
            proof: .init(kind: "command", text: "npm test"),
            actions: [.init(name: "allow", title: "Allow"), .init(name: "refuse", title: "Deny", isQuiet: true)]
        )
        #expect(DecisionQueue.dispatch(action: "allow", for: safeApproval) == .sessionDo(
            sessionID: "s-a",
            action: "allow",
            why: "approval",
            asksID: "a-5"
        ))

        let riskyApproval = DecisionItem(
            sessionID: "s-r",
            title: "Delete build",
            project: "harbor-api",
            why: "approval",
            line: "Deletes 14 files",
            asks: Work.Asked(kind: "approval", id: "a-6", atStake: true, fitsBanner: true),
            canDecide: false,
            proof: .init(kind: "command", text: "rm -rf dist"),
            actions: [.init(name: "allow", title: "Allow"), .init(name: "refuse", title: "Deny", isQuiet: true)]
        )
        #expect(DecisionQueue.dispatch(action: "allow", for: riskyApproval) == .openReview(
            .sessionApproval(sessionID: "s-r", asksID: "a-6", requiresFaceID: true)
        ))
    }

    // MARK: - Push clear refresh preserving limits, widgets, and supportsPinLater

    @Test func clearPushRefreshesGlanceSnapshotAndDropsClearedTop() throws {
        let (defaults, cleanup) = TestDefaults.make()
        defer { cleanup() }
        let store = GlanceSnapshotStore(defaults: defaults)
        let initial = GlanceSnapshot(
            updatedAt: 1_798_233_240,
            lastFailedAt: 1_798_233_500,
            counts: GlanceCounts(needsYou: 1, working: 1, ready: 0),
            phase: .needsYou,
            startedAt: 1_798_233_192,
            top: GlanceTopSession(
                sessionID: "s-top",
                title: "Fix clash",
                project: "harbor-api",
                line: "Waiting",
                state: "needs_you",
                why: "approval"
            ),
            limits: [WidgetLimit(agentID: "claude", name: "Claude Code", left: 0.25, pace: "plenty")],
            widgets: [AgentWidget(slot: "status-1", form: .status, title: "Nightly", note: "2 ready", status: .ready, by: "Codex", updatedAt: 1_798_233_240)],
            supportsPinLater: true
        )
        store.save(initial)

        let clear = PushPayload(
            kind: .clear,
            eventID: "",
            sessionID: "s-top",
            badge: 0,
            dismissIDs: ["approval:1"],
            live: LiveState(needsYou: 0, working: 1, ready: 0)
        )
        let decrypted = NotificationDecrypter.makeResult(from: clear)
        let now = Date(timeIntervalSince1970: 1_798_233_900)
        let updated = try #require(NotificationDecrypter.updateGlanceSnapshot(for: decrypted, store: store, now: now))

        #expect(updated.counts == GlanceCounts(needsYou: 0, working: 1, ready: 0))
        #expect(updated.phase == .working)
        #expect(updated.top == nil)
        #expect(updated.limits == initial.limits)
        #expect(updated.widgets == initial.widgets)
        #expect(updated.supportsPinLater == true)
        #expect(updated.lastFailedAt == nil)
        #expect(updated.updatedAt == now.timeIntervalSince1970)
    }

    // MARK: - Wiring and g8-2 404 guards across piece 5a files

    @Test func appStateMirrorsWidgetConnectionStoreAndWipesOnUnpair() throws {
        let source = try readRepoFile("ios/Hypergravity/App/AppState.swift")
        #expect(source.contains("WidgetConnectionStore.save(saved.widgetCredentials)"))
        #expect(source.contains("WidgetConnectionStore.save(updated.widgetCredentials)"))
        #expect(source.contains("WidgetConnectionStore.save(cfg.widgetCredentials)"))

        let unpairBody = try #require(functionBody(named: "func disconnectAndUnpair()", in: source))
        #expect(unpairBody.contains("WidgetConnectionStore.clear()"))
        #expect(unpairBody.contains("GlanceSnapshotCoordinator.clear()"))
        #expect(unpairBody.contains("SpotlightIndex.clear()"))
        #expect(unpairBody.contains("WidgetCenter.shared.reloadAllTimelines()"))

        let silentPushBody = try #require(functionBody(named: "func handleSilentPush(_ payload: PushPayload) async", in: source))
        #expect(silentPushBody.contains("NotificationDecrypter.updateGlanceSnapshot"))
        #expect(silentPushBody.contains("payload.kind == .clear"))
        #expect(silentPushBody.contains("refreshGlanceFromMacForSilentPush"))
        #expect(silentPushBody.contains("WidgetCenter.shared.reloadAllTimelines()"))

        // Guards for g8-2 routes returning 404 until g8-2 lands.
        #expect(source.contains("glanceUnsupported"))
        #expect(source.contains("widgetsUnsupported"))
        #expect(source.contains("saveFallbackGlanceSnapshot"))
    }

    @Test func pushDelegateRefreshesGlanceOnClearAndBuffersRuleDetail() throws {
        let source = try readRepoFile("ios/Hypergravity/App/PushDelegate.swift")
        #expect(source.contains("NotificationDecrypter.updateGlanceSnapshot(for: decrypted)"))
        #expect(source.contains("payload.kind == .clear"))
        #expect(source.contains("refreshGlanceInBackground()"))
        #expect(source.contains("WidgetCenter.shared.reloadAllTimelines()"))
        #expect(source.contains("deliverRuleDetailFromIntent"))
        #expect(source.contains("appState?.pendingRuleDetailID = ruleID"))
    }

    @Test func intentsEnforceAuthConfirmationRuleDispatchAndG82Guards() throws {
        let source = try readRepoFile("ios/Hypergravity/Intents/HypergravityIntents.swift")

        // StartSessionIntent excludes auto and sends HTTP messages with 404 WebSocket fallback.
        let startEnum = try #require(functionBody(named: "enum StartModeEnum", in: source))
        #expect(!startEnum.contains("case auto"))
        let startBody = try #require(functionBody(named: "struct StartSessionIntent", in: source))
        #expect(startBody.contains("authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication"))
        #expect(startBody.contains("openAppWhenRun = false"))
        #expect(startBody.contains("confirmFirst("))
        // iOS 18 and iOS 17 each have their own call, and both ask.
        let confirm = try #require(functionBody(named: "func confirmFirst(", in: source))
        #expect(confirm.contains("requestConfirmation(actionName: action, dialog: dialog)"))
        #expect(confirm.contains("requestConfirmation(result: .result(dialog: dialog)"))
        #expect(startBody.contains("autoApprove: false"))
        #expect(startBody.contains("IntentMessageSender.send("))
        #expect(startBody.contains("client.deleteSession(id: created.id)"))
        #expect(startBody.contains("GlanceCopy.intentCreateOnly(created.id)"))

        // Decision enum excludes always_allow.
        let decisionEnum = try #require(functionBody(named: "enum IntentDecisionEnum", in: source))
        #expect(!decisionEnum.contains("always_allow"))
        #expect(!decisionEnum.contains("alwaysAllow"))

        // AnswerSessionIntent enforces ForegroundContinuableIntent, auth, live SessionDetail, and rule dispatch.
        let answerBody = try #require(functionBody(named: "struct AnswerSessionIntent", in: source))
        #expect(answerBody.contains("authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication"))
        #expect(answerBody.contains("openAppWhenRun = false"))
        #expect(answerBody.contains("requestToContinueInForeground"))
        #expect(answerBody.contains("client.fetchSessionDetail(id: sid)"))
        #expect(answerBody.contains("IntentPolicy.validateQuestionAnswer("))
        #expect(answerBody.contains("DecisionQueue.dispatchQuestion("))
        #expect(answerBody.contains("DecisionQueue.dispatch("))

        // Held rule step handler never calls /do or decideNotificationStep.
        let ruleHandler = try #require(functionBody(named: "private func handleRuleStep(", in: source))
        #expect(ruleHandler.contains("client.decideRuleStep("))
        #expect(ruleHandler.contains("payloadSHA256: sha"))
        #expect(ruleHandler.contains(".ruleDetail("))
        #expect(!ruleHandler.contains("decideNotificationStep"))
        #expect(!ruleHandler.contains("/do"))

        // g8-2 routes degrade cleanly on 404/405.
        let glanceExact = try #require(functionBody(named: "func fetchGlanceExact(", in: source))
        #expect(glanceExact.contains("statusCode == 404 || error.statusCode == 405"))
        #expect(glanceExact.contains("GlanceSnapshotBuilder.fromSessions"))
        let widgetsExact = try #require(functionBody(named: "func fetchWidgetsExact(", in: source))
        #expect(widgetsExact.contains("statusCode == 404 || error.statusCode == 405"))
        #expect(widgetsExact.contains("return .unsupported"))
        let deleteWidget = try #require(functionBody(named: "func deleteAgentWidget(", in: source))
        #expect(deleteWidget.contains("error.statusCode == 404"))
        let httpSend = try #require(functionBody(named: "func sendSessionMessageHTTP(", in: source))
        #expect(httpSend.contains("statusCode == 404 || error.statusCode == 405"))
        #expect(httpSend.contains("return false"))
        let messageSender = try #require(functionBody(named: "enum IntentMessageSender", in: source))
        #expect(messageSender.contains("sendViaSocket"))
    }

    @Test func spotlightAndWidgetSettingsRespectCapsAndUnsupportedStates() throws {
        let spotlight = try readRepoFile("ios/Hypergravity/Intents/SpotlightIndex.swift")
        #expect(spotlight.contains("static let maxItems = 200"))
        #expect(spotlight.contains("SessionGroups.newest(sessions, limit: limit"))
        let groups = try readRepoFile("shared/Models/SessionGroups.swift")
        let newest = try #require(functionBody(named: "static func newest(", in: groups))
        #expect(newest.contains("!$0.isArchived"))
        #expect(spotlight.contains("deleteSearchableItems(withDomainIdentifiers:"))
        #expect(spotlight.contains("CSSearchableIndex.isIndexingAvailable()"))

        let screen = try readRepoFile("ios/Hypergravity/Views/GlanceWidgetsScreen.swift")
        #expect(screen.contains("if !appState.widgetsUnsupported"))
        #expect(screen.contains("GlanceCopy.removeWidgetAsk("))
        #expect(screen.contains("WidgetCenter.shared.reloadAllTimelines()"))

        let notifications = try readRepoFile("ios/Hypergravity/Views/NotificationsScreen.swift")
        #expect(notifications.contains("GlanceCopy.privacyHeading"))
        #expect(notifications.contains("GlanceCopy.privacyToggle"))
        #expect(notifications.contains("if !appState.widgetsUnsupported"))
        #expect(notifications.contains("GlanceWidgetsScreen(showsPrivacyToggle: false)"))

        let connection = try readRepoFile("ios/Hypergravity/Views/ConnectionScreen.swift")
        #expect(connection.contains("GlanceCopy.privacyHeading"))
        #expect(connection.contains("GlanceWidgetsScreen(showsPrivacyToggle: true)"))
    }
}
