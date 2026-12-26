import Foundation
import Testing
@testable import Shared

struct RulesPathAndRequestTests {
    @Test func routesMatchContractAndEncodeOnce() throws {
        func encoded(_ path: String) -> String? {
            var parts = URLComponents()
            parts.path = path
            return parts.percentEncodedPath
        }

        #expect(RulesPath.root == "/api/rules")
        #expect(RulesPath.pauseAll == "/api/rules/pause-all")
        #expect(RulesPath.preview == "/api/rules/preview")
        #expect(RulesPath.suggestions == "/api/rules/suggestions")
        #expect(encoded(try RulesPath.suggestion("s 1")) == "/api/rules/suggestions/s%201")
        #expect(encoded(try RulesPath.suggestionAccept("s1")) == "/api/rules/suggestions/s1/accept")
        #expect(encoded(try RulesPath.suggestionSnooze("s1")) == "/api/rules/suggestions/s1/snooze")
        #expect(encoded(try RulesPath.suggestionNever("s1")) == "/api/rules/suggestions/s1/never")
        #expect(encoded(try RulesPath.rule("triage-issues")) == "/api/rules/triage-issues")
        #expect(encoded(try RulesPath.enable("triage-issues")) == "/api/rules/triage-issues/enable")
        #expect(encoded(try RulesPath.run("triage-issues")) == "/api/rules/triage-issues/run")
        #expect(encoded(try RulesPath.runs("triage-issues")) == "/api/rules/triage-issues/runs")
        #expect(encoded(try RulesPath.decideStep(ruleID: "r1", stepRunID: "step 2")) == "/api/rules/r1/steps/step%202/decide")
        #expect(encoded(try RulesPath.rotateHook("r1")) == "/api/rules/r1/hook/rotate")

        for bad in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) { _ = try RulesPath.rule(bad) }
            #expect(throws: APIError.self) { _ = try RulesPath.decideStep(ruleID: "r1", stepRunID: bad) }
            #expect(throws: APIError.self) { _ = try RulesPath.suggestionAccept(bad) }
        }
    }

    @Test func senderRecordsMethodsPathsQueriesAndBodies() async throws {
        let sender = FakeRulesSender()
        sender.enqueue(json: #"{"paused_all":false,"rules":[]}"#)
        let overview = try await sender.fetchRulesStatus()
        #expect(overview.isSupported)
        #expect(sender.lastCall?.method == "GET")
        #expect(sender.lastCall?.path == "/api/rules")

        sender.enqueue(json: #"{"paused_all":true,"disk_paused":false}"#)
        let paused = try await sender.pauseAllRules(paused: true)
        #expect(paused.pausedAll)
        #expect(sender.lastCall?.method == "POST")
        #expect(sender.lastCall?.path == "/api/rules/pause-all")
        #expect(sender.lastCall?.bodyJSON?["paused"] as? Bool == true)

        sender.enqueue(json: #"{"source":"parser","last_three_runs":[]}"#)
        _ = try await sender.previewRule(RulePreviewRequest(sentence: "Every weekday at 8", projectPath: "/work/app", zone: "America/Denver"))
        #expect(sender.lastCall?.method == "POST")
        #expect(sender.lastCall?.path == "/api/rules/preview")
        #expect(sender.lastCall?.bodyJSON?["project_path"] as? String == "/work/app")

        sender.enqueue(json: #"{"suggestions":[]}"#)
        _ = try await sender.fetchRuleSuggestions(path: "/work/app")
        #expect(sender.lastCall?.method == "GET")
        #expect(sender.lastCall?.path == "/api/rules/suggestions")
        #expect(sender.lastCall?.queryItems == [URLQueryItem(name: "path", value: "/work/app")])

        sender.enqueue(json: #"{"ok":true,"status":"snoozed"}"#)
        let snoozed = try await sender.snoozeRuleSuggestion(id: "sug-1")
        #expect(snoozed.status == .snoozed)
        #expect(sender.lastCall?.path == "/api/rules/suggestions/sug-1/snooze")

        sender.enqueue(json: #"{"ok":true,"status":"never"}"#)
        let nevered = try await sender.neverRuleSuggestion(id: "sug-1")
        #expect(nevered.status == .never)
        #expect(sender.lastCall?.path == "/api/rules/suggestions/sug-1/never")

        sender.enqueue(json: #"{"ok":true,"status":"dismissed"}"#)
        let dismissed = try await sender.dismissRuleSuggestion(id: "sug-1")
        #expect(dismissed.status == .dismissed)
        #expect(sender.lastCall?.method == "DELETE")
        #expect(sender.lastCall?.path == "/api/rules/suggestions/sug-1")

        sender.enqueue(json: #"{"runs":[],"total":0,"limit":50,"offset":50,"has_more":false}"#)
        _ = try await sender.fetchRuleRuns(id: "r1", limit: 99, offset: 50)
        #expect(sender.lastCall?.path == "/api/rules/r1/runs")
        #expect(sender.lastCall?.queryItems == [
            URLQueryItem(name: "limit", value: "50"),
            URLQueryItem(name: "offset", value: "50"),
        ])

        sender.enqueue(json: #"{"deleted":true,"removed_file":false}"#)
        let deleted = try await sender.deleteRule(id: "r1", RuleDeleteRequest(removeFile: false, confirm: true))
        #expect(deleted.deleted)
        #expect(!deleted.removedFile)
        #expect(sender.lastCall?.method == "DELETE")
        #expect(sender.lastCall?.bodyJSON?["remove_file"] as? Bool == false)
        #expect(sender.lastCall?.bodyJSON?["confirm"] as? Bool == true)

        sender.enqueue(json: #"{"hook_id":"h1","hook_url":"https://relay.example/v1/hooks/room/h1","webhook_secret":"secret-123"}"#)
        let rotated = try await sender.rotateRuleHookSecret(id: "r1")
        #expect(rotated.hookID == "h1")
        #expect(sender.lastCall?.method == "POST")
        #expect(sender.lastCall?.path == "/api/rules/r1/hook/rotate")
    }

    @Test func fallback404OnOverviewDiffersFromReal404AndForbidden() async throws {
        let sender = FakeRulesSender()
        sender.enqueue(error: APIError.serverError(statusCode: 404, message: "Not Found"))
        let status = try await sender.fetchRulesStatus()
        #expect(status == RulesOverviewResult(overview: nil, isSupported: false))

        sender.enqueue(error: APIError.serverError(statusCode: 405, message: "Method Not Allowed"))
        let status405 = try await sender.fetchRulesStatus()
        #expect(!status405.isSupported)

        sender.enqueue(error: APIError.forbidden("Project not known."))
        await #expect(throws: APIError.self) {
            _ = try await sender.fetchRuleSuggestions(path: "/unknown")
        }

        let missingRule = APIError.serverError(statusCode: 404, message: "Rule not found.")
        #expect(!RulesError.isRouteMissing(missingRule))
        #expect(RulesError.isFileMissing(missingRule))
        #expect(RulesError.message(for: APIError.serverError(statusCode: 404, message: "Not Found")) == Copy.Rules.updateMac)
        #expect(RulesError.message(for: APIError.serverError(statusCode: 409, message: "")) == Copy.Rules.stateChangedError)
        #expect(RulesError.message(for: APIError.serverError(statusCode: 422, message: "")) == Copy.Rules.validationError)
        #expect(RulesError.message(for: APIError.serverError(statusCode: 503, message: "")) == Copy.Rules.keyUnavailable)
        #expect(RulesError.message(for: APIError.forbidden("")) == Copy.Rules.agentRefused)
        #expect(RulesError.message(for: CancellationError()) == nil)

        let conflictWithSafety = RulesError.message(
            for: APIError.serverError(statusCode: 409, message: "Hash mismatch"),
            confirmFilesSafe: true
        )
        #expect(conflictWithSafety == "Hash mismatch. \(Copy.Rules.filesSafeNote)")
    }

    @Test func holdDecisionRequiresPayloadHashAndPhoneFreshAuth() {
        let mac = RulesCapabilities.forDevice(.mac)
        let phone = RulesCapabilities.forDevice(.phone)
        let offline = RulesCapabilities.forDevice(.phone, isReachable: false)

        let missing = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .allow,
            effect: .externalOnce,
            payloadSHA256: "   ",
            capabilities: mac
        )
        #expect(missing == .failure(.missingPayloadHash))

        let validMac = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .allow,
            effect: .externalOnce,
            payloadSHA256: "abc123",
            capabilities: mac
        )
        guard case let .success(macDecision) = validMac else {
            Issue.record("expected valid mac hold decision")
            return
        }
        #expect(macDecision.request == RuleDecideRequest(decision: .allow, payloadSHA256: "abc123"))
        #expect(!macDecision.requiresFreshAuth)

        let validPhone = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .allow,
            effect: .externalOnce,
            payloadSHA256: "abc123",
            capabilities: phone
        )
        guard case let .success(phoneDecision) = validPhone else {
            Issue.record("expected valid phone hold decision")
            return
        }
        #expect(phoneDecision.requiresFreshAuth)

        let unknownEffectPhone = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .allow,
            effect: .unknown,
            payloadSHA256: "abc123",
            capabilities: phone
        )
        guard case let .success(unknownDecision) = unknownEffectPhone else {
            Issue.record("expected valid unknown effect decision")
            return
        }
        #expect(unknownDecision.requiresFreshAuth)

        let denyWithoutHash = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .deny,
            effect: .externalOnce,
            payloadSHA256: nil,
            capabilities: phone
        )
        guard case let .success(denyDecision) = denyWithoutHash else {
            Issue.record("expected deny to pass without hash")
            return
        }
        #expect(!denyDecision.requiresFreshAuth)

        let uncertainMarkDone = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .markDone,
            effect: .externalOnce,
            isUncertain: true,
            payloadSHA256: nil,
            capabilities: phone
        )
        guard case let .success(markDoneDecision) = uncertainMarkDone else {
            Issue.record("expected mark_done to succeed")
            return
        }
        #expect(markDoneDecision.requiresFreshAuth)

        let offlineDecision = RuleHoldDecision.prepare(
            ruleID: "r1",
            stepRunID: "sr1",
            decision: .deny,
            effect: .readOnly,
            payloadSHA256: nil,
            capabilities: offline
        )
        #expect(offlineDecision == .failure(.unreachable))

        let badSegment = RuleHoldDecision.prepare(
            ruleID: "../escape",
            stepRunID: "sr1",
            decision: .deny,
            effect: .readOnly,
            payloadSHA256: nil,
            capabilities: mac
        )
        #expect(badSegment == .failure(.invalidID))
    }

    @Test func secretBannerRedactsValuesInDescriptionAndDump() {
        let banner = RuleHookSecretBanner(hookURL: "https://relay.example/v1/hooks/room/h1", secret: "top-secret-hmac")
        #expect(!String(describing: banner).contains("top-secret-hmac"))
        #expect(!String(reflecting: banner).contains("top-secret-hmac"))
        var dumped = ""
        dump(banner, to: &dumped)
        #expect(!dumped.contains("top-secret-hmac"))
    }
}

@MainActor
struct RulesModelsBehaviorTests {
    @Test func listModelHandlesOlderHelperOfflineCacheAndRevert() async {
        let sender = FakeRulesSender()
        let model = RulesListModel(client: sender, device: .phone)

        sender.enqueue(error: APIError.serverError(statusCode: 404, message: "Not Found"))
        await model.load()
        #expect(!model.isSupported)
        #expect(model.hasLoaded)
        #expect(model.problem == Copy.Rules.updateMac)

        sender.enqueue(json: """
        {
          "paused_all": false,
          "rules": [
            {"id": "approved", "name": "Approved rule", "enabled": false, "enabled_hash": "h1", "current_hash": "h1"},
            {"id": "changed", "name": "Changed rule", "enabled": true, "enabled_hash": "h1", "current_hash": "h2", "paused_reason": "file_changed"}
          ],
          "suggestions": [
            {"id": "sug-md", "source": "correction", "project_path": "/work/app", "target": "agents_md", "sentence": "Use single quotes."}
          ]
        }
        """)
        await model.load()
        #expect(model.isSupported)
        #expect(model.response.rules.count == 2)

        // Phone cannot enable a file_changed rule and asks caller to open its diff.
        let openDiff = await model.setRuleEnabled(id: "changed", enabled: true)
        #expect(openDiff)
        #expect(sender.calls.count == 2)

        // Phone cannot accept AGENTS.md suggestions.
        let accepted = await model.acceptSuggestion(id: "sug-md", expectedHash: "h1")
        #expect(accepted == nil)
        #expect(model.problem == Copy.Rules.finishOnMac)

        // Toggle failure reverts optimistic state and captures failing rule filePath.
        sender.enqueue(error: APIError.serverError(statusCode: 409, message: "Hash mismatch"))
        let failedToggle = await model.setRuleEnabled(id: "approved", enabled: true)
        #expect(!failedToggle)
        #expect(!model.response.rules[0].enabled)
        #expect(model.problemFilePath == ".hypergravity/rules/approved.toml")

        // Unreachable refresh keeps cached rules dimmed and read-only.
        sender.enqueue(error: APIError.networkError("offline"))
        await model.load()
        let view = model.overview()
        #expect(!view.isReachable)
        #expect(view.cachedRowsDimmed)
        #expect(view.isReadOnly)
        #expect(view.sections.paused.items.count == 2)

        // Pause-all failure reverts switch cleanly.
        sender.enqueue(json: #"{"paused_all":false,"rules":[{"id":"approved","name":"Approved rule","enabled":true,"enabled_hash":"h1","current_hash":"h1"}]}"#)
        await model.load()
        sender.enqueue(error: APIError.serverError(statusCode: 500, message: "Failed"))
        await model.setPausedAll(true)
        #expect(!model.response.pausedAll)
        #expect(model.problem == "Failed. \(Copy.Rules.filesSafeNote)")

        // Suggestion snooze failure restores the removed suggestion.
        sender.enqueue(json: #"{"paused_all":false,"rules":[],"suggestions":[{"id":"sug-1","source":"agent","target":"rule","sentence":"Watch main"}]}"#)
        await model.load()
        sender.enqueue(error: APIError.serverError(statusCode: 500, message: "Boom"))
        await model.snoozeSuggestion(id: "sug-1")
        #expect(model.response.suggestions.map(\.id) == ["sug-1"])
    }

    @Test func editorModelPreviewsSavesAndBlocksPhoneRestrictedChanges() async {
        let sender = FakeRulesSender()
        let editor = RuleEditorModel(client: sender, projectPath: "/work/app", device: .phone)
        editor.sentence = "Every weekday at 8, check new issues"

        sender.enqueue(error: APIError.serverError(statusCode: 500, message: "Parser busy"))
        #expect(!(await editor.preview()))
        #expect(editor.sentence == "Every weekday at 8, check new issues")
        #expect(editor.parseNote == "Parser busy")

        sender.enqueue(json: """
        {
          "parts": {
            "name": "Check issues",
            "when": {"kind": "schedule", "days": ["mon","tue","wed","thu","fri"], "time": "08:00", "zone": "America/Denver", "missed_policy": "once"},
            "where": {"project_rel": ".", "session": "new", "copy": true},
            "who": {"agent": "codex", "model": "default"},
            "may_do": {"mode": "agent", "commands": ["pytest"]},
            "stop": {"max_minutes": 15, "max_tokens": 100000, "max_runs_per_day": 6}
          },
          "last_three_runs": ["2026-12-23T15:00:00Z", "2026-12-24T15:00:00Z", "2026-12-25T15:00:00Z"],
          "source": "parser"
        }
        """)
        #expect(await editor.preview())
        #expect(editor.draft.name == "Check issues")
        #expect(editor.draft.place.projectPath == nil)
        #expect(editor.formattedLastThreeRuns == "Would have run: Wed Dec 23 at 8:00 AM, Thu Dec 24 at 8:00 AM, Fri Dec 25 at 8:00 AM")

        // Phone cannot create a rule with commands.
        let blocked = await editor.save()
        #expect(blocked == nil)
        #expect(editor.problem == Copy.Rules.finishOnMac)

        // Phone editing an existing rule CAN change its schedule without touching commands.
        let existing = RuleDetail(
            id: "check-issues",
            spec: editor.draft,
            projectPath: "/work/app",
            enabled: true,
            enabledHash: "h1",
            currentHash: "h1"
        )
        let phoneEdit = RuleEditorModel(client: sender, projectPath: "/work/app", editing: existing, device: .phone)
        phoneEdit.draft.when.time = "09:00"
        #expect(!phoneEdit.willPauseForWidening)
        sender.enqueue(json: #"{"id":"check-issues","enabled":true,"enabled_hash":"h1","current_hash":"h2"}"#)
        let saved = await phoneEdit.save()
        #expect(saved?.rule.id == "check-issues")
        #expect(sender.lastCall?.method == "PATCH")
        #expect(sender.lastCall?.bodyJSON?["expected_hash"] as? String == "h1")
        #expect(sender.lastCall?.bodyJSON?["confirm"] as? Bool == true)
        let sentSpec = sender.lastCall?.bodyJSON?["spec"] as? [String: Any]
        #expect((sentSpec?["where"] as? [String: Any])?["project_path"] == nil)
        #expect((sentSpec?["steps"] as? [[String: Any]])?.count == 1)

        // Raising a budget on an enabled rule flags widening.
        phoneEdit.draft.stop.maxMinutes = 30
        #expect(phoneEdit.willPauseForWidening)
        #expect(await phoneEdit.save() == nil)
        #expect(phoneEdit.problem == Copy.Rules.finishOnMac)

        // Symbol-only name yields slug validation error instead of empty slug.
        let macEditor = RuleEditorModel(client: sender, projectPath: "/work/app", device: .mac)
        macEditor.draft.name = "!!!"
        #expect(await macEditor.save() == nil)
        #expect(macEditor.validationErrors.contains { $0.field == .slug })
    }

    @Test func editPreviewPreservesSavedFieldsAndAskModeEnforcesReadOnlySteps() async {
        let sender = FakeRulesSender()
        let savedSpec = RuleSpec(
            id: "triage-issues",
            name: "Triage issues",
            sentence: "Every weekday at 8, triage issues",
            when: RuleWhen(kind: .schedule, days: RuleDay.weekdays, time: "08:00", zone: "America/Denver"),
            place: RuleWhere(projectRel: ".", projectPath: "/work/app", session: .new, copy: true),
            who: RuleWho(agent: "codex", model: "default"),
            mayDo: RuleMayDo(mode: .agent, commands: ["pytest"], paths: ["src/"]),
            stop: RuleStop(maxMinutes: 30, maxTokens: 100_000, maxRunsPerDay: 6, maxConsecutiveFailures: 3),
            steps: [RuleStep(id: "fix", kind: .agent, effect: .localCopy, prompt: "Fix bug")]
        )
        let editing = RuleDetail(id: "triage-issues", spec: savedSpec, projectPath: "/work/app", enabled: true)
        let editor = RuleEditorModel(client: sender, projectPath: "/work/app", editing: editing, device: .mac)
        editor.sentence = "Every weekday at 9, triage new issues"

        sender.enqueue(json: """
        {
          "parts": {
            "id": "triage-new-issues",
            "name": "Triage new issues",
            "when": {"kind": "schedule", "days": ["mon","tue","wed","thu","fri"], "time": "09:00", "zone": "America/Denver", "missed_policy": "once"},
            "may_do": {"mode": "agent", "commands": [], "paths": []},
            "stop": {"max_minutes": 15, "max_tokens": 100000, "max_runs_per_day": 6},
            "steps": [{"id": "new", "kind": "agent", "effect": "local_copy", "prompt": "New"}]
          },
          "last_three_runs": [],
          "source": "parser"
        }
        """)
        #expect(await editor.preview())
        #expect(editor.draft.id == "triage-issues")
        #expect(editor.draft.name == "Triage issues")
        #expect(editor.draft.when.time == "09:00")
        #expect(editor.draft.mayDo.commands == ["pytest"])
        #expect(editor.draft.mayDo.paths == ["src/"])
        #expect(editor.draft.stop.maxMinutes == 30)
        #expect(editor.draft.steps.map(\.id) == ["fix"])

        // Editing with nil spec still pins editingRuleID when saving.
        let specLess = RuleDetail(id: "legacy-rule", spec: nil, projectPath: "/work/app")
        let legacyEditor = RuleEditorModel(client: sender, projectPath: "/work/app", editing: specLess, device: .mac)
        legacyEditor.draft.name = "Renamed rule"
        sender.enqueue(json: #"{"id":"legacy-rule","enabled":false}"#)
        let savedLegacy = await legacyEditor.save()
        #expect(savedLegacy?.rule.id == "legacy-rule")
        let legacySpec = sender.lastCall?.bodyJSON?["spec"] as? [String: Any]
        #expect(legacySpec?["id"] as? String == "legacy-rule")
        #expect((legacySpec?["where"] as? [String: Any])?["project_path"] == nil)
        #expect((legacySpec?["steps"] as? [[String: Any]])?.count == 1)

        // Switching to Ask downgrades agent local_copy steps; direct local_copy or command steps are rejected.
        editor.setMode(.ask)
        #expect(editor.draft.steps[0].effect == .readOnly)
        editor.draft.steps = [RuleStep(id: "cmd", kind: .command, effect: .localCopy, command: "pytest")]
        #expect(await editor.save() == nil)
        #expect(editor.validationErrors.contains { $0.message == Copy.Rules.askModeStepError })

        // Phone cannot widen mode from ask to agent or create a non-ask rule.
        let askSpec = RuleSpec(id: "read-only", name: "Read only", mayDo: RuleMayDo(mode: .ask))
        var agentSpec = askSpec
        agentSpec.mayDo.mode = .agent
        #expect(RulePermissionScope.requiresMac(from: askSpec, to: agentSpec))
        #expect(RulePermissionScope.requiresMac(from: nil, to: agentSpec))
        var readOnlyWithWriteStep = askSpec
        readOnlyWithWriteStep.steps = [RuleStep(id: "w", kind: .agent, effect: .localCopy, prompt: "Write")]
        #expect(RulePermissionScope.requiresMac(from: nil, to: readOnlyWithWriteStep))
    }

    @Test func reviewConcurrencyAndFailureGuardsHold() async {
        // Initial load finishing after a concurrent pause-all must not hang on loading.
        let sender = FakeRulesSender()
        let list = RulesListModel(client: sender, device: .mac)
        sender.suspendNext()
        let loadTask = Task { await list.load() }
        await sender.waitUntilSuspended()
        sender.enqueue(json: #"{"paused_all":true,"disk_paused":false}"#)
        await list.setPausedAll(true)
        sender.resumeSuspended(with: .success(Data(#"{"paused_all":false,"rules":[]}"#.utf8)))
        await loadTask.value
        #expect(!list.isLoading)
        #expect(list.hasLoaded)
        #expect(list.response.pausedAll)

        // Stale snooze failure after a newer load must not duplicate suggestions.
        sender.enqueue(json: #"{"paused_all":false,"rules":[],"suggestions":[{"id":"sug-1","source":"agent","target":"rule","sentence":"Watch main"}]}"#)
        await list.load()
        sender.suspendNext()
        let snoozeTask = Task { await list.snoozeSuggestion(id: "sug-1") }
        await sender.waitUntilSuspended()
        sender.enqueue(json: #"{"paused_all":false,"rules":[],"suggestions":[{"id":"sug-1","source":"agent","target":"rule","sentence":"Watch main"}]}"#)
        await list.load()
        sender.resumeSuspended(with: .failure(APIError.serverError(statusCode: 500, message: "Boom")))
        await snoozeTask.value
        #expect(list.response.suggestions.map(\.id) == ["sug-1"])

        // Duplicate concurrent accepts send once, and new rule responses enter response.rules.
        sender.suspendNext()
        let accept1 = Task { await list.acceptSuggestion(id: "sug-1", expectedHash: nil) }
        await sender.waitUntilSuspended()
        let callsDuringAccept = sender.calls.count
        #expect(await list.acceptSuggestion(id: "sug-1", expectedHash: nil) == nil)
        #expect(sender.calls.count == callsDuringAccept)
        sender.resumeSuspended(with: .success(Data(#"{"ok":true,"rule":{"id":"new-rule","enabled":false,"spec":{"id":"new-rule","name":"New rule"}}}"#.utf8)))
        _ = await accept1.value
        #expect(list.response.suggestions.isEmpty)
        #expect(list.response.rules.map(\.id) == ["new-rule"])
        #expect(list.response.counts.total == 1)
    }

    @Test func detailModelHandlesFreshAuthPaginationAndOneTimeSecret() async {
        let sender = FakeRulesSender()
        let phoneDetail = RuleDetailModel(client: sender, ruleID: "triage", device: .phone)

        sender.enqueue(json: """
        {
          "id": "triage",
          "enabled": true,
          "enabled_hash": "h1",
          "current_hash": "h1",
          "held_steps": [
            {"step_run_id": "sr-1", "kind": "gate", "effect": "external_once", "state": "waiting_approval", "action": "send", "payload_sha256": "deadbeef"}
          ]
        }
        """)
        sender.enqueue(json: """
        {
          "runs": [{"run_id": "r1", "state": "succeeded", "has_result": false, "started_at": "2026-12-25T15:00:00Z"}],
          "total": 51,
          "limit": 50,
          "offset": 0
        }
        """)
        await phoneDetail.load()
        #expect(phoneDetail.heldSteps.count == 1)
        #expect(phoneDetail.runs.count == 1)
        #expect(phoneDetail.runsHasMore)
        #expect(phoneDetail.canRunNow)

        // Missing auth handler on phone fails closed without calling helper.
        let callsBefore = sender.calls.count
        let noAuth = await phoneDetail.decide(step: phoneDetail.heldSteps[0], decision: .allow, requireFreshAuth: nil)
        #expect(!noAuth)
        #expect(phoneDetail.problem == Copy.Rules.finishOnMac)
        #expect(sender.calls.count == callsBefore)

        // Declined Face ID blocks the allow call.
        let deniedAuth = await phoneDetail.decide(step: phoneDetail.heldSteps[0], decision: .allow) { false }
        #expect(!deniedAuth)
        #expect(sender.calls.count == callsBefore)

        // Passed Face ID sends payload_sha256 once.
        sender.enqueue(json: #"{"ok":true,"state":"succeeded"}"#)
        let allowed = await phoneDetail.decide(step: phoneDetail.heldSteps[0], decision: .allow) { true }
        #expect(allowed)
        #expect(sender.lastCall?.path == "/api/rules/triage/steps/sr-1/decide")
        #expect(sender.lastCall?.bodyJSON?["decision"] as? String == "allow")
        #expect(sender.lastCall?.bodyJSON?["payload_sha256"] as? String == "deadbeef")
        #expect(phoneDetail.heldSteps.isEmpty)

        // Phone cannot rotate webhook secrets.
        #expect(!(await phoneDetail.rotateHookSecret()))
        #expect(phoneDetail.problem == Copy.Rules.macOnlyHook)

        // Mac receives and clears one-time secrets cleanly.
        let macDetail = RuleDetailModel(client: sender, ruleID: "hook-rule", device: .mac)
        sender.enqueue(json: #"{"hook_id":"h1","hook_url":"https://relay.example/v1/hooks/r/h1","webhook_secret":"once-secret"}"#)
        #expect(await macDetail.rotateHookSecret())
        #expect(macDetail.oneTimeSecret?.secret == "once-secret")
        macDetail.clearOneTimeSecret()
        #expect(macDetail.oneTimeSecret == nil)

        // Pagination appends page 2.
        sender.enqueue(json: """
        {
          "runs": [{"run_id": "r2", "state": "succeeded", "has_result": true, "started_at": "2026-12-24T15:00:00Z"}],
          "total": 51,
          "limit": 50,
          "offset": 1
        }
        """)
        await phoneDetail.loadMoreRuns()
        #expect(phoneDetail.runs.map(\.runID) == ["r1", "r2"])

        // Paused rule disables Run now.
        let pausedDetail = RuleDetailModel(
            client: sender,
            ruleID: "paused-r",
            device: .mac,
            initialDetail: RuleDetail(id: "paused-r", enabled: false)
        )
        #expect(!pausedDetail.canRunNow)
        #expect(!pausedDetail.hasLoaded)

        // initialDetail still loads live state and history while preserving oneTimeSecret.
        let secretDetail = RuleDetailModel(
            client: sender,
            ruleID: "hook-1",
            device: .mac,
            initialDetail: RuleDetail(id: "hook-1", enabled: true),
            oneTimeSecret: RuleHookSecretBanner(hookURL: "https://relay.example/h", secret: "keep-me")
        )
        sender.enqueue(json: #"{"id":"hook-1","enabled":true,"held_steps":[{"step_run_id":"sr-9","kind":"gate","effect":"external_once","state":"waiting_approval","action":"send","payload_sha256":"abc"}]}"#)
        sender.enqueue(json: #"{"runs":[{"run_id":"r9","state":"succeeded","has_result":false,"started_at":"2026-12-25T15:00:00Z"}],"total":1,"limit":50,"offset":0}"#)
        await secretDetail.load()
        #expect(secretDetail.hasLoaded)
        #expect(secretDetail.runs.map(\.runID) == ["r9"])
        #expect(secretDetail.heldSteps.count == 1)
        #expect(secretDetail.oneTimeSecret?.secret == "keep-me")

        // ok: false keeps held step visible and surfaces server error.
        sender.enqueue(json: #"{"ok":false,"error":"Payload changed."}"#)
        let refused = await secretDetail.decide(step: secretDetail.heldSteps[0], decision: .allow)
        #expect(!refused)
        #expect(secretDetail.heldSteps.map(\.stepRunID) == ["sr-9"])
        #expect(secretDetail.problem == "Payload changed.")

        // isBusy stays true while waiting on fresh Face ID.
        let authDetail = RuleDetailModel(
            client: sender,
            ruleID: "hook-1",
            device: .phone,
            initialDetail: RuleDetail(
                id: "hook-1",
                enabled: true,
                heldSteps: [RuleStepRun(stepRunID: "sr-auth", kind: .gate, effect: .externalOnce, state: .waitingApproval, action: "send", payloadSHA256: "abc")]
            )
        )
        var authStarted = false
        var authStartedWaiter: CheckedContinuation<Void, Never>?
        var authContinuation: CheckedContinuation<Bool, Never>?
        let decideTask = Task {
            await authDetail.decide(step: authDetail.heldSteps[0], decision: .allow) {
                await withCheckedContinuation { continuation in
                    authContinuation = continuation
                    authStarted = true
                    authStartedWaiter?.resume()
                    authStartedWaiter = nil
                }
            }
        }
        if !authStarted {
            await withCheckedContinuation { authStartedWaiter = $0 }
        }
        #expect(authDetail.isBusy)
        authContinuation?.resume(returning: false)
        #expect(!(await decideTask.value))
        #expect(!authDetail.isBusy)
    }

    @Test func phoneEntryGuardsMissingRoutesPathsSuggestionsAndFreshAuth() async {
        // Row stays hidden until GET /api/rules succeeds.
        #expect(RulesPhoneEntry.homeSummary(isSupported: false, overview: nil) == nil)
        let activeOverview = RulesOverviewResponse(
            pausedAll: false,
            diskPaused: false,
            waiting: [RuleWaitingItem(id: "w1", ruleID: "r1", ruleName: "Triage", kind: .approval)],
            rules: [
                RuleSummary(id: "r1", name: "Triage", enabled: true),
                RuleSummary(id: "r2", name: "Watch", enabled: true),
            ]
        )
        #expect(RulesPhoneEntry.homeSummary(isSupported: false, overview: activeOverview) == nil)
        #expect(RulesPhoneEntry.homeSummary(isSupported: true, overview: nil) == nil)
        #expect(RulesPhoneEntry.homeSummary(isSupported: true, overview: activeOverview) == "2 on, 1 waiting")

        var stopped = activeOverview
        stopped.pausedAll = true
        #expect(RulesPhoneEntry.homeSummary(isSupported: true, overview: stopped) == "All stopped")

        var diskPaused = activeOverview
        diskPaused.diskPaused = true
        #expect(RulesPhoneEntry.homeSummary(isSupported: true, overview: diskPaused) == "All stopped")

        #expect(RulesPhoneEntry.homeSummary(isSupported: true, overview: RulesOverviewResponse()) == "None on")

        // Relative file paths strip project root safely and block traversal or prefix confusion.
        #expect(RulesPhoneEntry.relativeFilePath(".hypergravity/rules/triage.toml", projectPath: "/work/app") == ".hypergravity/rules/triage.toml")
        #expect(RulesPhoneEntry.relativeFilePath("/work/app/.hypergravity/rules/triage.toml", projectPath: "/work/app/") == ".hypergravity/rules/triage.toml")
        #expect(RulesPhoneEntry.relativeFilePath("/work/app2/.hypergravity/rules/triage.toml", projectPath: "/work/app") == nil)
        #expect(RulesPhoneEntry.relativeFilePath("../secret", projectPath: "/work/app") == nil)
        #expect(RulesPhoneEntry.relativeFilePath(".hypergravity/rules/../secret", projectPath: "/work/app") == nil)
        #expect(RulesPhoneEntry.relativeFilePath(".hypergravity\\rules\\triage.toml", projectPath: "/work/app") == nil)
        #expect(RulesPhoneEntry.relativeFilePath(".hypergravity/rules/", projectPath: "/work/app") == nil)
        #expect(RulesPhoneEntry.relativeFilePath("", projectPath: "/work/app") == nil)

        // Initial project path prefers explicit, then known projects, then fallback sessions.
        #expect(RulesPhoneEntry.initialProjectPath(explicit: " /work/one ", projectPaths: ["/work/two"], fallbackSessionProjectPaths: ["/work/three"]) == "/work/one")
        #expect(RulesPhoneEntry.initialProjectPath(explicit: "  ", projectPaths: ["/work/two"], fallbackSessionProjectPaths: ["/work/three"]) == "/work/two")
        #expect(RulesPhoneEntry.initialProjectPath(explicit: nil, projectPaths: [], fallbackSessionProjectPaths: ["/work/three"]) == "/work/three")
        #expect(RulesPhoneEntry.initialProjectPath(explicit: nil, projectPaths: [], fallbackSessionProjectPaths: []) == nil)

        // Rule suggestions prefill draft editor; AGENTS.md/CLAUDE.md stay Mac-only sheets.
        let ruleSug = RuleSuggestion(id: "s1", source: .agent, projectPath: "/work/app", target: .rule, sentence: "Check CI")
        #expect(RulesPhoneEntry.suggestionTap(for: ruleSug) == .openDraft(sentence: "Check CI", projectPath: "/work/app"))
        for target in [RuleSuggestionTarget.agentsMD, .claudeMD, .unknown] {
            let sug = RuleSuggestion(id: "s2", source: .correction, projectPath: "/work/app", target: target, sentence: "Use single quotes.")
            #expect(RulesPhoneEntry.suggestionTap(for: sug) == .showMacOnlySheet)
        }

        // Waiting Cancel acts directly on stepRunID when present and falls back to detail otherwise.
        let stepItem = RuleWaitingItem(id: "w1", ruleID: "r1", ruleName: "Triage", stepRunID: "sr-1", kind: .uncertain, effect: .externalOnce, payloadSHA256: "abc")
        #expect(
            RulesPhoneEntry.waitingCancelAction(for: stepItem)
                == .cancelStep(ruleID: "r1", stepRunID: "sr-1", effect: .externalOnce, isUncertain: true, payloadSHA256: "abc")
        )
        let detailItem = RuleWaitingItem(id: "w2", ruleID: "r2", ruleName: "Docs", stepRunID: nil, kind: .fileChanged)
        #expect(RulesPhoneEntry.waitingCancelAction(for: detailItem) == .openDetail(ruleID: "r2"))

        // Missing live /api/rules routes (404/405) keep the Home summary hidden and polling stopped.
        var support = RulesPhoneEntry.SupportState()
        #expect(!support.isSupported)
        #expect(!support.hasChecked)
        #expect(support.shouldPoll)
        #expect(support.summary == nil)

        // A transient failure leaves hasChecked false so live polling retries automatically.
        #expect(support.shouldPoll)
        support.apply(RulesOverviewResult(overview: activeOverview, isSupported: true))
        #expect(support.isSupported)
        #expect(support.hasChecked)
        #expect(support.shouldPoll)
        #expect(support.summary == "2 on, 1 waiting")

        // A definite 404/405 stops polling until reconnect.
        support.apply(RulesOverviewResult(overview: nil, isSupported: false))
        #expect(!support.isSupported)
        #expect(support.hasChecked)
        #expect(!support.shouldPoll)
        #expect(support.summary == nil)

        // Reconnect clears hasChecked so polling resumes while preserving any cached state.
        support.takeOverview(activeOverview)
        support.markDisconnectedForReconnect()
        #expect(support.isSupported)
        #expect(!support.hasChecked)
        #expect(support.shouldPoll)
        #expect(support.summary == "2 on, 1 waiting")

        support.reset()
        #expect(!support.isSupported)
        #expect(!support.hasChecked)
        #expect(support.shouldPoll)
        #expect(support.summary == nil)

        // Home visibility in EmptyHome and OfflineHome.
        #expect(RulesPhoneEntry.showsInEmptyHome(isSupported: true, overview: activeOverview))
        #expect(!RulesPhoneEntry.showsInEmptyHome(isSupported: false, overview: activeOverview))
        #expect(!RulesPhoneEntry.showsInEmptyHome(isSupported: true, overview: RulesOverviewResponse()))
        #expect(RulesPhoneEntry.showsInOfflineHome(overview: activeOverview))
        #expect(!RulesPhoneEntry.showsInOfflineHome(overview: RulesOverviewResponse()))
        #expect(!RulesPhoneEntry.showsInOfflineHome(overview: nil))

        // Duplicate slugs across two projects never guess another project's rule file.
        let alpha = RuleSummary(id: "triage", name: "Alpha triage", projectPath: "/work/alpha", filePath: ".hypergravity/rules/triage.toml")
        let beta = RuleSummary(id: "triage", name: "Beta triage", projectPath: "/work/beta", filePath: ".hypergravity/rules/triage.toml")
        let unique = RuleSummary(id: "docs", name: "Docs", projectPath: "/work/beta", filePath: ".hypergravity/rules/docs.toml")
        #expect(RulesPhoneEntry.uniqueProjectPath(forFilePath: ".hypergravity/rules/docs.toml", in: [alpha, beta, unique]) == "/work/beta")
        #expect(RulesPhoneEntry.uniqueProjectPath(forFilePath: ".hypergravity/rules/triage.toml", in: [alpha, beta]) == nil)
        #expect(RulesPhoneEntry.uniqueProjectPath(forFilePath: ".hypergravity/rules/triage.toml", in: [alpha, alpha]) == "/work/alpha")
        #expect(RulesPhoneEntry.uniqueProjectPath(forFilePath: ".hypergravity/rules/missing.toml", in: [alpha, beta]) == nil)

        // Detail reload ignores Face ID `.inactive` bounces and in-flight decisions.
        #expect(!RulesPhoneEntry.shouldReloadDetail(wasInBackground: false, isOnTop: true, isBusy: false))
        #expect(!RulesPhoneEntry.shouldReloadDetail(wasInBackground: true, isOnTop: true, isBusy: true))
        #expect(!RulesPhoneEntry.shouldReloadDetail(wasInBackground: true, isOnTop: false, isBusy: false))
        #expect(RulesPhoneEntry.shouldReloadDetail(wasInBackground: true, isOnTop: true, isBusy: false))

        // Offline read-only and empty project creation guards.
        #expect(RulesPhoneEntry.isOfflineReadOnly(isConnected: false, hasConnectionIssue: true))
        #expect(!RulesPhoneEntry.isOfflineReadOnly(isConnected: true, hasConnectionIssue: true))
        #expect(!RulesPhoneEntry.isOfflineReadOnly(isConnected: false, hasConnectionIssue: false))
        #expect(!RulesPhoneEntry.canCreateRule(projectPath: ""))
        #expect(!RulesPhoneEntry.canCreateRule(projectPath: "   "))
        #expect(RulesPhoneEntry.canCreateRule(projectPath: "/work/app"))

        // Non-cached approval FaceCheckGate re-prompts on consecutive external_once approvals and fails closed without passcode.
        let sender = FakeRulesSender()
        var prompts: [String] = []
        let gate = RulesPhoneEntry.makeApprovalAuthGate(
            canEvaluate: { true },
            evaluate: { prompt in
                prompts.append(prompt)
                return true
            }
        )
        #expect(!gate.cachesResult)
        let twoHolds = RuleDetailModel(
            client: sender,
            ruleID: "deploy",
            device: .phone,
            initialDetail: RuleDetail(
                id: "deploy",
                enabled: true,
                heldSteps: [
                    RuleStepRun(stepRunID: "sr-1", kind: .gate, effect: .externalOnce, state: .waitingApproval, action: "push", payloadSHA256: "h1"),
                    RuleStepRun(stepRunID: "sr-2", kind: .gate, effect: .externalOnce, state: .waitingApproval, action: "send", payloadSHA256: "h2"),
                ]
            )
        )
        sender.enqueue(json: #"{"ok":true,"state":"succeeded"}"#)
        sender.enqueue(json: #"{"ok":true,"state":"succeeded"}"#)
        let firstOK = await twoHolds.decide(step: twoHolds.heldSteps[0], decision: .allow) {
            (try? await gate.ask()) == true
        }
        let secondOK = await twoHolds.decide(step: twoHolds.heldSteps[0], decision: .allow) {
            (try? await gate.ask()) == true
        }
        #expect(firstOK)
        #expect(secondOK)
        #expect(!gate.isKnown)
        #expect(prompts == [NotificationCopy.faceReason, NotificationCopy.faceReason])

        var evaluatedWithoutPasscode = false
        let noPasscodeGate = RulesPhoneEntry.makeApprovalAuthGate(
            canEvaluate: { false },
            evaluate: { _ in
                evaluatedWithoutPasscode = true
                return true
            }
        )
        await #expect(throws: FaceCheckGate.NoPasscodeError(message: NotificationCopy.noPasscode)) {
            _ = try await noPasscodeGate.ask()
        }
        #expect(!evaluatedWithoutPasscode)

        // Missing live /api/rules routes (404/405) leave list, detail, and editor guarded.
        let list = RulesListModel(client: sender, device: .phone)
        sender.enqueue(error: APIError.serverError(statusCode: 404, message: "Not Found"))
        await list.load()
        #expect(!list.isSupported)
        #expect(RulesPhoneEntry.homeSummary(isSupported: list.isSupported, overview: list.response) == nil)
    }

    @Test func newDraftCopyFollowsVoiceRules() {
        let samples = [
            Copy.Rules.edit,
            Copy.Rules.delete,
            Copy.Rules.removeRuleFile,
            Copy.Rules.loadMore,
            Copy.Rules.hookAddress,
            Copy.Rules.hookSecret,
            Copy.Rules.copyOnceNote,
            Copy.Rules.copy,
            Copy.Rules.copied,
            Copy.Rules.wideningNote,
            Copy.Rules.filesSafeNote,
            Copy.Rules.stateChangedError,
            Copy.Rules.validationError,
            Copy.Rules.payloadHashLabel,
            Copy.Rules.payloadMissingError,
            Copy.Rules.macNotReachable,
            Copy.Rules.previewFallbackNote,
            Copy.Rules.emptyHistorySteps,
            Copy.Rules.commaSeparatedHint,
            Copy.Rules.clearSearch,
            Copy.Rules.askModeStepError,
            Copy.Rules.stepsLabel,
            Copy.Rules.stepPromptLabel,
            Copy.Rules.noProjectYet,
            Copy.Rules.selectProject,
            Copy.Rules.projectLabel,
        ]
        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
            #expect(!text.localizedCaseInsensitiveContains("webhook"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }
}

private final class FakeRulesSender: RulesSender, RulesHelper, @unchecked Sendable {
    struct Call: Sendable {
        let method: String
        let path: String
        let queryItems: [URLQueryItem]
        let bodyData: Data?

        var bodyJSON: [String: Any]? {
            guard let bodyData else { return nil }
            return try? JSONSerialization.jsonObject(with: bodyData) as? [String: Any]
        }
    }

    private let lock = NSLock()
    private var queue: [Result<Data, Error>] = []
    private var storedCalls: [Call] = []
    private var shouldSuspendNext = false
    private var isSuspended = false
    private var suspendedWaiter: CheckedContinuation<Void, Never>?
    private var responseContinuation: CheckedContinuation<Data, Error>?

    var calls: [Call] { lock.withLock { storedCalls } }
    var lastCall: Call? { lock.withLock { storedCalls.last } }

    func enqueue(json: String) {
        lock.withLock { queue.append(.success(Data(json.utf8))) }
    }

    func enqueue(error: Error) {
        lock.withLock { queue.append(.failure(error)) }
    }

    func suspendNext() {
        lock.withLock {
            shouldSuspendNext = true
            isSuspended = false
        }
    }

    func waitUntilSuspended() async {
        let already = lock.withLock { isSuspended }
        if already { return }
        await withCheckedContinuation { waiter in
            let resumeNow = lock.withLock { () -> Bool in
                if isSuspended { return true }
                suspendedWaiter = waiter
                return false
            }
            if resumeNow { waiter.resume() }
        }
    }

    func resumeSuspended(with result: Result<Data, Error>) {
        let continuation = lock.withLock { () -> CheckedContinuation<Data, Error>? in
            let current = responseContinuation
            responseContinuation = nil
            isSuspended = false
            return current
        }
        continuation?.resume(with: result)
    }

    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response {
        lock.withLock { storedCalls.append(Call(method: method, path: path, queryItems: queryItems, bodyData: nil)) }
        return try await nextResponse()
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        let data = try JSONEncoder().encode(body)
        lock.withLock { storedCalls.append(Call(method: method, path: path, queryItems: queryItems, bodyData: data)) }
        return try await nextResponse()
    }

    private func nextResponse<Response: Decodable>() async throws -> Response {
        let suspend = lock.withLock { () -> Bool in
            guard shouldSuspendNext else { return false }
            shouldSuspendNext = false
            return true
        }
        if suspend {
            let data = try await withCheckedThrowingContinuation { continuation in
                let waiter = lock.withLock { () -> CheckedContinuation<Void, Never>? in
                    responseContinuation = continuation
                    isSuspended = true
                    let pending = suspendedWaiter
                    suspendedWaiter = nil
                    return pending
                }
                waiter?.resume()
            }
            return try JSONDecoder().decode(Response.self, from: data)
        }
        let result = try lock.withLock { () -> Result<Data, Error> in
            guard !queue.isEmpty else {
                throw APIError.networkError("No stubbed response.")
            }
            return queue.removeFirst()
        }
        let data = try result.get()
        return try JSONDecoder().decode(Response.self, from: data)
    }
}
