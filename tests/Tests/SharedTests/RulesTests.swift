import Foundation
import Testing
@testable import Shared

struct RulesDecodingTests {
    @Test func decodesOlderHelperOverviewAndDefaultsKindly() throws {
        let overview = try Made.decode(RulesOverviewResponse.self, [
            "rules": [
                ["id": "nightly-audit", "name": "Nightly docs audit", "enabled": false, "paused_reason": "failed_three_times"],
                ["id": "triage", "name": "Triage new issues", "enabled": true, "last_run": "Today 8:00 AM, drafted fix for issue 91"],
                ["id": "bad-name", "name": 42],
                ["name": "No ID"],
            ],
            "waiting": [
                ["rule_id": "triage", "rule_name": "Triage new issues", "kind": "approval", "summary": "Waiting to post comment on issue 91"],
                ["kind": "approval", "summary": "No IDs at all"],
            ],
        ])

        #expect(!overview.pausedAll)
        #expect(!overview.diskPaused)
        #expect(overview.rules.count == 3)
        #expect(overview.counts == RuleCounts(active: 1, paused: 2, waiting: 1, suggestions: 0, total: 3))
        #expect(overview.rules[0].filePath == ".hypergravity/rules/nightly-audit.toml")
        #expect(overview.rules[0].isFailedThreeTimes)
        #expect(overview.rules[1].lastRun?.summary == "Today 8:00 AM, drafted fix for issue 91")
        #expect(overview.rules[2].name == "bad-name")
        #expect(overview.waiting.count == 1)
        #expect(overview.waiting[0].id == "triage:approval:Waiting to post comment on issue 91")
        #expect(overview.waiting[0].effect == .unknown)
        #expect(overview.waiting[0].requiresFreshAuth)
    }

    @Test func handlesEmptyIDsErrorPayloadsLossyArraysAndLastRunStrings() throws {
        let waiting = try Made.decode(RulesOverviewResponse.self, [
            "waiting": [
                ["id": "", "step_run_id": "sr-1", "rule_id": "r1", "kind": "approval", "summary": "Held 1"],
                ["rule_id": "r1", "kind": "approval", "summary": "Approve A"],
                ["rule_id": "r1", "kind": "question", "summary": "Question B"],
            ],
        ]).waiting
        #expect(waiting.count == 3)
        #expect(waiting[0].id == "sr-1")
        #expect(Set(waiting.map(\.id)).count == 3)

        let detail = try Made.decode(RuleDetail.self, ["id": "", "spec": ["id": "real-rule"]])
        #expect(detail.id == "real-rule")

        #expect((try? Made.decode(RuleMutationResponse.self, [:])) == nil)
        #expect((try? Made.decode(RuleMutationResponse.self, ["error": "conflict"])) == nil)

        let bare = try JSONDecoder().decode(
            RuleSuggestionsResponse.self,
            from: Data(#"[{"id":"s1","sentence":"Good"},{"sentence":"Missing id"}]"#.utf8)
        )
        #expect(bare.suggestions.map(\.id) == ["s1"])

        let lossyEvidence = try Made.decode(RuleSuggestion.self, [
            "id": "s2",
            "evidence_json": #"[{"title":"Fix A"},null]"#,
        ])
        #expect(lossyEvidence.evidence.map(\.title) == ["Fix A"])

        let quiet = try JSONDecoder().decode(RuleLastRun.self, from: Data(#""Nothing to do""#.utf8))
        #expect(quiet.state == .succeeded)
        #expect(!quiet.hasResult)
        #expect(quiet.isQuiet)

        let failed = try JSONDecoder().decode(RuleLastRun.self, from: Data(#""Failed: timed out""#.utf8))
        #expect(failed.state == .unknown)
        #expect(!failed.hasResult)
        #expect(failed.summary == "Failed: timed out")
    }

    @Test func decodesPreviewContractExcerptAndRoundTripsSpec() throws {
        let json = """
        {"parts": {"name": "Triage new issues", "when": {"kind": "schedule", "days": ["mon","tue","wed","thu","fri"], "time": "08:00", "zone": "America/Denver", "missed_policy": "once"}, "where": {"project_path": "/work/harbor-api", "session": "new", "copy": true}, "who": {"agent": "codex", "model": "default"}, "may_do": {"mode": "agent", "commands": ["pytest"]}, "stop": {"max_minutes": 15, "max_tokens": 100000, "max_runs_per_day": 6}}, "last_three_runs": ["2026-12-23T15:00:00Z", "2026-12-24T15:00:00Z", "2026-12-25T15:00:00Z"], "dst_note": null, "source": "parser"}
        """
        let preview = try JSONDecoder().decode(RulePreviewResponse.self, from: Data(json.utf8))
        guard let parts = preview.parts else {
            Issue.record("expected preview parts")
            return
        }

        #expect(parts.name == "Triage new issues")
        #expect(parts.when.days == RuleDay.weekdays)
        #expect(parts.when.zone == "America/Denver")
        #expect(parts.place.projectRel == ".")
        #expect(parts.place.projectPath == "/work/harbor-api")
        #expect(parts.who.isExternalAgent)
        #expect(parts.mayDo.mode == .agent)
        #expect(parts.mayDo.commands == ["pytest"])
        #expect(parts.stop.maxConsecutiveFailures == 3)
        #expect(preview.dstNote == nil)
        #expect(preview.source == "parser")

        let encoded = try JSONEncoder().encode(parts)
        #expect(try JSONDecoder().decode(RuleSpec.self, from: encoded) == parts)
    }

    @Test func unknownPermissionAndStepEffectStayFailClosed() throws {
        let spec = try Made.decode(RuleSpec.self, [
            "id": "future",
            "name": "Future rule",
            "may_do": ["mode": "auto"],
            "steps": [["id": "s1", "kind": "beam", "effect": "warp"]],
        ])
        #expect(spec.mayDo.mode == .unknown)
        #expect(spec.steps[0].kind == .unknown)
        #expect(spec.steps[0].effect == .unknown)
        #expect(spec.steps[0].effect.requiresFreshAuth)
        #expect(RuleDraftValidation.validate(spec).contains { $0.field == .mayDo })
    }

    @Test func decodesSharedRuleSuggestionAndEvidenceFormats() throws {
        let suggestion = try Made.decode(RuleSuggestion.self, [
            "id": "sug-1",
            "source": "correction",
            "project_path": "/work/harbor-api",
            "fingerprint": "single-quotes",
            "target": "agents_md",
            "sentence": "Use single quotes in tests.",
            "draft_content": "- Use single quotes in tests.\n",
            "evidence_json": #"[{"session_id":"s1","title":"Add export dialog","at":"2026-12-21T12:00:00Z"},{"session_id":"s2","title":"Checkout fix","at":"2026-12-23T12:00:00Z"},{"session_id":"s3","title":"Settings","at":"2026-12-25T12:00:00Z"}]"#,
            "current_hash": "abc123",
            "diff_preview": "+ - Use single quotes in tests.",
        ])
        let utc = TimeZone(secondsFromGMT: 0)!
        #expect(suggestion.source == .correction)
        #expect(suggestion.projectName == "harbor-api")
        #expect(suggestion.displayTargetFile == "AGENTS.md")
        #expect(suggestion.isMacOnlyToAccept)
        #expect(suggestion.sessionCount == 3)
        #expect(suggestion.sourcesLine(timeZone: utc) == "From: Add export dialog (Dec 21), Checkout fix (Dec 23), Settings (Dec 25)")

        let bareList = try JSONDecoder().decode(
            RuleSuggestionsResponse.self,
            from: Data(#"[{"id":"sug-2","source":"agent","target":"rule","sentence":"Watch main checks","evidence":["Nightly run"]}]"#.utf8)
        )
        #expect(bareList.suggestions.count == 1)
        #expect(!bareList.suggestions[0].isMacOnlyToAccept)
        #expect(bareList.suggestions[0].sourcesLine(timeZone: utc) == "From: Nightly run")
    }

    @Test func redactsWebhookSecretsAndDecodesDetailAndHistory() throws {
        let rotated = try Made.decode(RuleHookRotateResponse.self, [
            "hook_id": "h1",
            "hook_url": "https://relay.example/v1/hooks/room/h1",
            "webhook_secret": "super-secret-value",
        ])
        #expect(!String(describing: rotated).contains("super-secret-value"))
        #expect(!String(reflecting: rotated).contains("super-secret-value"))
        var dumpedRotated = ""
        dump(rotated, to: &dumpedRotated)
        #expect(!dumpedRotated.contains("super-secret-value"))

        let mutated = try Made.decode(RuleMutationResponse.self, [
            "id": "hook-rule",
            "state": ["enabled": true, "enabled_hash": "h-old", "paused_reason": "file_changed"],
            "diff": "- old\n+ new",
            "webhook_secret": "another-secret",
        ])
        #expect(mutated.rule.enabled)
        #expect(mutated.rule.isFileChanged)
        #expect(mutated.rule.fileChangedDiff == "- old\n+ new")
        #expect(!String(describing: mutated).contains("another-secret"))
        var dumpedMutated = ""
        dump(mutated, to: &dumpedMutated)
        #expect(!dumpedMutated.contains("another-secret"))
        let encodedRule = String(decoding: try JSONEncoder().encode(mutated.rule), as: UTF8.self)
        #expect(!encodedRule.contains("another-secret"))
        #expect(!encodedRule.contains("webhook_secret"))

        let runs = try Made.decode(RuleRunsResponse.self, [
            "runs": [
                ["run_id": "r1", "state": "succeeded", "has_result": false, "started_at": "2026-12-25T15:00:00Z"],
                ["run_id": "r2", "state": "waiting", "steps": [["step_run_id": "sr1", "effect": "external_once", "state": "uncertain", "payload_sha256": "deadbeef"]]],
            ],
            "total": 120,
            "offset": 0,
        ])
        #expect(runs.limit == 50)
        #expect(runs.hasMore)
        #expect(runs.runs[0].isQuiet)
        #expect(runs.runs[1].steps[0].isUncertain)
        #expect(runs.runs[1].steps[0].requiresFreshAuth)
    }
}

struct RulesWorkTests {
    @Test func sortsFiltersAndFoldsTwoHundredRules() {
        var rules: [RuleSummary] = []
        for idx in 0..<150 {
            rules.append(RuleSummary(
                id: "active-\(idx)",
                name: String(format: "Rule %03d", idx),
                summary: idx == 142 ? "harbor-api webhook" : "harbor-api schedule",
                projectPath: "/work/harbor-api",
                enabled: true,
                enabledHash: "ok",
                currentHash: "ok",
                nextDueAt: idx == 12 ? "2026-12-26T14:00:00Z" : "2026-12-26T15:00:00Z",
                waitingCount: idx == 99 ? 1 : 0
            ))
        }
        for idx in 0..<50 {
            rules.append(RuleSummary(
                id: "paused-\(idx)",
                name: String(format: "Paused %02d", idx),
                projectPath: "/work/harbor-api",
                enabled: idx == 40,
                pausedReason: idx == 40 ? "file_changed" : (idx == 30 ? "failed_three_times" : "manual")
            ))
        }

        let overview = RulesOverview.make(response: RulesOverviewResponse(rules: rules))
        #expect(overview.sections.showsSearch)
        #expect(overview.sections.active.items.count == 20)
        #expect(overview.sections.active.hiddenCount == 130)
        #expect(overview.sections.active.toggleTitle == "Show all 150")
        #expect(overview.sections.active.items[0].id == "active-99")
        #expect(overview.sections.active.items[1].id == "active-12")
        #expect(overview.sections.paused.items.count == 5)
        #expect(overview.sections.paused.hiddenCount == 45)
        #expect(overview.sections.paused.toggleTitle == "Show all 50")
        #expect(overview.sections.paused.items[0].id == "paused-40")
        #expect(overview.sections.paused.items[1].id == "paused-30")

        let expanded = RulesList.sections(rules: rules, activeExpanded: true, pausedExpanded: true)
        #expect(expanded.active.items.count == 150)
        #expect(expanded.active.toggleTitle == "Show fewer")
        #expect(expanded.paused.items.count == 50)

        let filtered = RulesList.sections(rules: rules, query: "webhook")
        #expect(filtered.active.items.map(\.id) == ["active-142"])
        #expect(!filtered.active.showsToggle)

        let noMatch = RulesList.sections(rules: rules, query: "does-not-exist")
        #expect(noMatch.isNoMatch)

        let eight = RulesList.sections(rules: Array(rules.prefix(8)))
        #expect(!eight.showsSearch)
        let one = RulesList.sections(rules: [rules[0]])
        #expect(!one.showsSearch)
        #expect(!one.active.showsToggle)
        let ghPaused = RuleSummary(
            id: "gh-watch",
            name: "GitHub watch",
            enabled: true,
            enabledHash: "h1",
            currentHash: "h1",
            pausedReason: "gh_signed_out",
            lastError: "Run gh auth login.",
            lastRun: RuleLastRun(state: .succeeded, hasResult: true, summary: "Checked 3 issues")
        )
        #expect(!ghPaused.isActive)
        #expect(ghPaused.mark == .failed)
        #expect(ghPaused.statusLine == "Run gh auth login.")
        #expect(!ghPaused.isApprovedForPhone)

        let ghMissing = RuleSummary(id: "gh-missing", enabled: true, pausedReason: "gh_missing")
        let pausedAll = RuleSummary(id: "pa", enabled: true, pausedReason: "paused_all")
        let manual = RuleSummary(id: "man", enabled: true, pausedReason: "manual")
        let unknownPaused = RuleSummary(id: "unk", enabled: true, pausedReason: "policy_blocked")
        let blankFail = RuleSummary(id: "bf", enabled: false, pausedReason: "failed_three_times", lastError: "   ")
        #expect(!ghMissing.isActive && ghMissing.mark == .failed)
        #expect(!pausedAll.isActive && pausedAll.mark == .unfinished && pausedAll.statusLine == Copy.Rules.stoppedBanner)
        #expect(!manual.isActive && manual.mark == .done)
        #expect(!unknownPaused.isActive && unknownPaused.mark == .unfinished && !unknownPaused.isApprovedForPhone)
        #expect(blankFail.statusLine == Copy.Rules.failedThree)

        let diskOverview = RulesOverview.make(
            response: RulesOverviewResponse(pausedAll: false, diskPaused: true, rules: [rules[0]])
        )
        #expect(diskOverview.summaryLine == "All stopped")
        #expect(diskOverview.diskLowBanner == Copy.Rules.diskLow)
    }

    @Test func validatesBudgetsSlugsSchedulesAndWidening() {
        var spec = RuleSpec(
            id: RuleDraftValidation.slug(from: "Triage new issues!"),
            name: "Triage new issues",
            when: RuleWhen(kind: .schedule, days: RuleDay.weekdays, time: "08:00", zone: "America/Denver"),
            who: RuleWho(agent: "codex"),
            mayDo: RuleMayDo(mode: .agent, commands: ["pytest"], paths: ["src/"]),
            stop: RuleStop(maxMinutes: 15, maxTokens: 100_000, maxRunsPerDay: 6, maxConsecutiveFailures: 3)
        )
        #expect(spec.id == "triage-new-issues")
        #expect(RuleDraftValidation.isValidSlug("triage-new-issues"))
        #expect(!RuleDraftValidation.isValidSlug("Bad_Slug"))
        #expect(RuleDraftValidation.validate(spec).isEmpty)

        spec.stop = RuleStop(maxMinutes: 0, maxTokens: 500, maxRunsPerDay: 49, maxConsecutiveFailures: 4)
        let budgetFields = Set(RuleDraftValidation.validateBudgets(spec.stop).map(\.field))
        #expect(budgetFields == [.maxMinutes, .maxTokens, .maxRunsPerDay, .maxConsecutiveFailures])
        #expect(RuleDraftValidation.validateBudgets(spec.stop).allSatisfy { !$0.message.localizedCaseInsensitiveContains("token") })

        spec.stop = RuleStop()
        spec.when.time = "25:00"
        spec.when.zone = "Mars/Olympus"
        spec.when.days = []
        let scheduleFields = Set(RuleDraftValidation.validate(spec).map(\.field))
        #expect(scheduleFields == [.time, .zone, .days])

        let emptyCron = RuleSpec(name: "Cron", when: RuleWhen(kind: .schedule, days: [], time: nil, zone: "America/Denver", minute: ""))
        #expect(RuleDraftValidation.validate(emptyCron).contains { $0.message == Copy.Rules.cronInvalidError })
        let validCron = RuleSpec(name: "Cron", when: RuleWhen(kind: .schedule, days: [], time: nil, zone: "America/Denver", minute: "0", hour: "8", dow: "mon-fri"))
        #expect(RuleDraftValidation.validate(validCron).isEmpty)

        let badWebhook = RuleSpec(
            name: "Hook",
            when: RuleWhen(kind: .webhook, format: .unknown, filters: [RuleFilter(key: "", op: .unknown, value: "x")])
        )
        let hookMessages = Set(RuleDraftValidation.validate(badWebhook).map(\.message))
        #expect(hookMessages.contains(Copy.Rules.webhookFormatInvalidError))
        #expect(hookMessages.contains(Copy.Rules.filterInvalidError))

        let badSteps = RuleSpec(name: "Steps", steps: [
            RuleStep(id: "s1", kind: .unknown, effect: .unknown),
            RuleStep(id: "s2", kind: .command, effect: .localCopy, command: nil),
        ])
        let stepMessages = Set(RuleDraftValidation.validate(badSteps).map(\.message))
        #expect(stepMessages.contains(Copy.Rules.stepKindError))
        #expect(stepMessages.contains(Copy.Rules.stepContentError))

        let base = RuleSpec(id: "r1", name: "R1", mayDo: RuleMayDo(mode: .agent, commands: ["pytest"], paths: ["src/"]))
        var widened = base
        widened.stop.maxMinutes = 30
        #expect(RuleDraftValidation.widensPermissions(from: base, to: widened))
        var narrowed = base
        narrowed.stop.maxMinutes = 10
        #expect(!RuleDraftValidation.widensPermissions(from: base, to: narrowed))

        var gated = base
        gated.steps = [RuleStep(id: "g1", kind: .gate, effect: .externalOnce, action: "push")]
        var droppedGate = gated
        droppedGate.steps = []
        #expect(RuleDraftValidation.widensPermissions(from: gated, to: droppedGate))

        var readStep = base
        readStep.steps = [RuleStep(id: "s1", kind: .agent, effect: .readOnly, prompt: "Read")]
        var writeStep = readStep
        writeStep.steps[0].effect = .localCopy
        #expect(RuleDraftValidation.widensPermissions(from: readStep, to: writeStep))
        var unknownKindStep = readStep
        unknownKindStep.steps[0].kind = .unknown
        #expect(RuleDraftValidation.widensPermissions(from: readStep, to: unknownKindStep))

        var unknownMode = base
        unknownMode.mayDo.mode = .unknown
        #expect(RuleDraftValidation.widensPermissions(from: unknownMode, to: base))

        var cmdA = base
        cmdA.steps = [RuleStep(id: "a:b", kind: .command, effect: .localCopy, command: "c", when: .onFailure, retries: 1, timeoutSeconds: 60)]
        var cmdCollision = cmdA
        cmdCollision.steps = [RuleStep(id: "a", kind: .command, effect: .localCopy, command: "b:c", when: .onFailure, retries: 1, timeoutSeconds: 60)]
        #expect(RuleDraftValidation.widensPermissions(from: cmdA, to: cmdCollision))
        var cmdWhen = cmdA
        cmdWhen.steps[0].when = .always
        #expect(RuleDraftValidation.widensPermissions(from: cmdA, to: cmdWhen))
        var cmdRetries = cmdA
        cmdRetries.steps[0].retries = 2
        #expect(RuleDraftValidation.widensPermissions(from: cmdA, to: cmdRetries))
        var cmdNarrow = cmdA
        cmdNarrow.steps[0].retries = 0
        #expect(!RuleDraftValidation.widensPermissions(from: cmdA, to: cmdNarrow))

        var pathA = base
        pathA.place.projectPath = "/work/a"
        var pathB = base
        pathB.place.projectPath = "/work/b"
        #expect(RuleDraftValidation.widensPermissions(from: pathA, to: pathB))
    }

    @Test func formatsLastThreeRunsDSTNotesAndPhoneCapabilities() {
        let formatted = RuleFormatting.lastThreeRuns(
            ["2026-12-23T15:00:00Z", "2026-12-24T15:00:00Z", "2026-12-25T15:00:00Z"],
            zoneIdentifier: "America/Denver"
        )
        #expect(formatted == "Would have run: Wed Dec 23 at 8:00 AM, Thu Dec 24 at 8:00 AM, Fri Dec 25 at 8:00 AM")

        #expect(RuleFormatting.dstNote(for: "gap") == Copy.Rules.dstGapNote)
        #expect(RuleFormatting.dstNote(for: "fold") == Copy.Rules.dstFoldNote)
        #expect(RuleFormatting.dstNote(for: nil) == nil)
        #expect(RuleFormatting.dstNote(for: "Custom note.") == "Custom note.")

        let jan2026 = TimestampFormatter.parse("2026-01-01T00:00:00Z")!
        #expect(RuleFormatting.dstNote(days: RuleDay.allCases, time: "02:30", zoneIdentifier: "America/Denver", referenceDate: jan2026) == Copy.Rules.dstGapNote)
        #expect(RuleFormatting.dstNote(days: RuleDay.allCases, time: "01:30", zoneIdentifier: "America/Denver", referenceDate: jan2026) == Copy.Rules.dstFoldNote)
        #expect(RuleFormatting.dstNote(days: RuleDay.weekdays, time: "02:30", zoneIdentifier: "America/Denver", referenceDate: jan2026) == nil)
        #expect(RuleFormatting.dstNote(days: RuleDay.allCases, time: "02:30", zoneIdentifier: "UTC", referenceDate: jan2026) == nil)
        #expect(RuleFormatting.dstTransitionNote(startSeconds: 84_600, startWeekday: .sat, shift: 3600, scheduledSeconds: 900, daySet: [.sun]) == Copy.Rules.dstGapNote)
        #expect(RuleFormatting.dstTransitionNote(startSeconds: 84_600, startWeekday: .sat, shift: 3600, scheduledSeconds: 900, daySet: [.sat]) == nil)
        let casablanca = RuleFormatting.dstNote(days: RuleDay.allCases, time: "02:30", zoneIdentifier: "Africa/Casablanca", referenceDate: jan2026)
        #expect(casablanca == Copy.Rules.dstFoldNote || casablanca == Copy.Rules.dstGapNote)

        let phone = RulesCapabilities.forDevice(.phone)
        #expect(phone.canPauseAll)
        #expect(!phone.canEnableUnapprovedOrChanged)
        #expect(!phone.canManageWebhookSecrets)
        #expect(!phone.canAcceptAgentsMD)
        #expect(phone.requiresFaceIDForExternalOnce)
        #expect(phone.macOnlyNote == Copy.Rules.finishOnMac)

        let approved = RuleSummary(id: "a", enabledHash: "h1", currentHash: "h1")
        let changed = RuleSummary(id: "b", enabledHash: "h1", currentHash: "h2", pausedReason: "file_changed")
        let missingHash = RuleSummary(id: "c", enabledHash: "h1", currentHash: nil)
        let emptyHash = RuleSummary(id: "d", enabledHash: "h1", currentHash: "")
        let unknownReason = RuleSummary(id: "e", enabledHash: "h1", currentHash: "h1", pausedReason: "policy_blocked")
        #expect(phone.canEnable(approved))
        #expect(!phone.canEnable(changed))
        #expect(!phone.canEnable(missingHash))
        #expect(!phone.canEnable(emptyHash))
        #expect(!phone.canEnable(unknownReason))
        #expect(RulesCapabilities.forDevice(.mac).canEnable(changed))
    }

    @Test func draftCopyFollowsVoiceRules() {
        #expect(Copy.Rules.summary(2, 1) == "2 on, 1 waiting")
        #expect(Copy.Rules.summary(0, 0) == "None on")
        #expect(Copy.Rules.summary(2, 1, pausedAll: true) == "All stopped")
        #expect(Copy.Rules.deleteAsk("Triage new issues") == "Delete “Triage new issues”?")
        #expect(Copy.Rules.moreEvents(1) == "and 1 more event")
        #expect(Copy.Rules.moreEvents(4) == "and 4 more events")

        let samples = [
            Copy.Rules.title,
            Copy.Rules.newRule,
            Copy.Rules.previewRule,
            Copy.Rules.allRules,
            Copy.Rules.stoppedBanner,
            Copy.Rules.empty,
            Copy.Rules.dstGapNote,
            Copy.Rules.dstFoldNote,
            Copy.Rules.limitsNote,
            Copy.Rules.failedThree,
            Copy.Rules.fileChanged,
            Copy.Rules.diskLow,
            Copy.Rules.uncertain,
            Copy.Rules.relayMissing,
            Copy.Rules.macOnlyHook,
            Copy.Rules.externalBudget,
            Copy.Rules.updateMac,
            Copy.Rules.agentRefused,
            Copy.Rules.keyUnavailable,
            Copy.Rules.deleteNote,
            Copy.Rules.offerHeading("harbor-api"),
            Copy.Rules.addToFile("AGENTS.md"),
            Copy.Rules.moreEvents(4),
            Copy.Rules.budgetMinutesError,
            Copy.Rules.budgetWorkError,
            Copy.Rules.budgetRunsError,
            Copy.Rules.budgetFailuresError,
            Copy.Rules.nameRequiredError,
            Copy.Rules.slugInvalidError,
            Copy.Rules.zoneInvalidError,
            Copy.Rules.cronInvalidError,
            Copy.Rules.timeInvalidError,
            Copy.Rules.timeRequiredError,
            Copy.Rules.daysRequiredError,
            Copy.Rules.localEventInvalidError,
            Copy.Rules.githubEventInvalidError,
            Copy.Rules.intervalInvalidError,
            Copy.Rules.webhookFormatInvalidError,
            Copy.Rules.filtersLimitError,
            Copy.Rules.filterInvalidError,
            Copy.Rules.triggerInvalidError,
            Copy.Rules.mayDoInvalidError,
            Copy.Rules.stepsLimitError,
            Copy.Rules.stepsRequiredError,
            Copy.Rules.stepIDError,
            Copy.Rules.stepKindError,
            Copy.Rules.stepContentError,
            Copy.Rules.stepTimingError,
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

extension RulesDecodingTests {
    @Test func savesOnlyFieldsAcceptedForEachTrigger() throws {
        func fields(_ trigger: RuleWhen) throws -> [String: Any] {
            let data = try JSONEncoder().encode(trigger)
            return try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        }
        let schedule = try fields(RuleWhen())
        #expect(Set(schedule.keys) == ["kind", "days", "time", "zone", "missed_policy"])
        let cron = try fields(RuleWhen(minute: "0", hour: "*"))
        #expect(Set(cron.keys) == ["kind", "zone", "missed_policy", "minute", "hour"])
        let local = try fields(Made.decode(RuleWhen.self, ["kind": "local", "event": "limit_reset", "agent": "codex"]))
        #expect(Set(local.keys) == ["kind", "event", "agent"])
        #expect(local["agent"] as? String == "codex")
        let github = try fields(RuleWhen(kind: .github, events: ["issue_opened"], labels: ["bug"]))
        #expect(Set(github.keys) == ["kind", "event", "labels"])
        #expect(github["event"] as? String == "issue_opened")
        for key in ["scheme", "format"] {
            let hook = try fields(Made.decode(RuleWhen.self, ["kind": "webhook", key: "github"]))
            #expect(Set(hook.keys) == ["kind", "scheme", "filters", "accept_queued"])
            #expect(hook["scheme"] as? String == "github")
        }
    }
}
