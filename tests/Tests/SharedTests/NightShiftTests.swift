import Foundation
import Testing
@testable import Shared

struct NightShiftDecodingTests {

    @Test func theNightSaysWhetherItCanRunOrWhatIsMissing() {
        func state(_ power: NightPowerStatus) -> NightQueueState {
            NightQueueState.make(overview: NightOverviewResponse(power: power), hasLoaded: true)
        }
        let ready = state(NightPowerStatus(canStart: true, powerSource: .ac, onBattery: false, keepAwakeAllowed: true))
        #expect(ready.verdict == Copy.Night.canRun)
        #expect(!ready.cannotRun)
        let unplugged = state(NightPowerStatus(canStart: false, reason: "Mac unplugged.", powerSource: .battery, onBattery: true, keepAwakeAllowed: false))
        #expect(unplugged.verdict == "Mac unplugged.")
        #expect(unplugged.cannotRun)
    }

    @Test func correctionOfferKeepsTheHelperDestinationAndSources() throws {
        let data = Data(#"""
        {"id":"offer","source":"correction","target_file":"CLAUDE.md","target":"claude_md",
         "evidence":{"sources":[{"session_id":"one","title":"Build"},{"session_id":"two","title":"Tests"}]}}
        """#.utf8)
        let offer = try JSONDecoder().decode(RuleSuggestion.self, from: data)
        #expect(offer.targetPath == "CLAUDE.md")
        #expect(offer.evidence.compactMap(\.sessionID) == ["one", "two"])
        #expect(offer.isMacOnlyToAccept)
    }

    @Test func weekLinksOpenTheSessionsBehindEachCount() throws {
        let data = Data(#"""
        {"in_main":{"sessions":2},"waiting":{"for_you_seconds":21,"for_agents_seconds":9},
         "caught":{"checks":[{"check_name":"Lint"}],"guards":[{"line":"Removed"}]},
         "rework":{"agents":[{"agent_id":"one"}]},"spend":{"agents":[{"agent_id":"two"}]}}
        """#.utf8)
        let report = try JSONDecoder().decode(WeekReportResponse.self, from: data)
        let metrics = WeekMetric.allCases.flatMap { report.links(for: $0) }.map(\.metric)
        #expect(metrics == ["in_main", "waiting_you", "waiting_agents", "check:Lint", "guard", "rework:one", "spend:two"])
        #expect(report.links(for: .caughtByChecks).last?.line == "Removed")
    }


    @Test func decodesNightKeepAwakeWithOlderHelperDefaults() throws {
        let on = try Made.decode(NightKeepAwakeStatus.self, ["hostname": "Studio", "night_keep_awake": true])
        #expect(on.nightKeepAwake)

        let older = try Made.decode(NightKeepAwakeStatus.self, ["hostname": "Studio"])
        #expect(!older.nightKeepAwake)

        let malformed = try Made.decode(NightKeepAwakeStatus.self, ["night_keep_awake": "yes"])
        #expect(!malformed.nightKeepAwake)

        let rawMissing = Data(#"{"hostname":"Studio"}"#.utf8)
        #expect(!NightKeepAwakeStatus.decode(from: rawMissing))

        let rawTrue = Data(#"{"hostname":"Studio","night_keep_awake":true}"#.utf8)
        #expect(NightKeepAwakeStatus.decode(from: rawTrue))
    }

    @Test func decodesNightPlanContractSampleAndFailsSafe() throws {
        let json = """
        {"plan_hash": "c3f8a1", "morning_target": "2026-12-27T07:00:00-07:00", "fits_count": 3, "waits_count": 1,
         "not_touched": ["Merges into main", "Pushes and PR replies", "Secret files (.env)", "Folders without Git"],
         "items": [{"id": "nt-1", "position": 1, "project": "/work/harbor-api", "title": "Fix CSV header wrap",
           "assigned_agent": "local", "agent_name": "Qwen3 14B", "agent_mode": "agent", "sandbox_policy": "workspace",
           "auto_approve": true, "fit": "fits", "reason": "Free on this Mac"},
          {"id": "nt-4", "position": 4, "project": "/work/billing", "title": "Rename fee column",
           "assigned_agent": "codex", "agent_name": "Codex", "agent_mode": "agent", "sandbox_policy": "workspace",
           "auto_approve": true, "fit": "waits", "reason": "Codex limit resets Monday"},
          {"id": "nt-partial", "title": "Partial row", "fit_state": "fits", "defer_reason": "Legacy reason"},
          {"title": "Missing ID"}]}
        """
        let plan = try JSONDecoder().decode(NightPlanResponse.self, from: Data(json.utf8))
        #expect(plan.planHash == "c3f8a1")
        #expect(plan.hasPlanHash)
        #expect(plan.fitsCount == 3)
        #expect(plan.waitsCount == 1)
        #expect(plan.notTouched.count == 4)
        #expect(plan.items.count == 3)
        #expect(plan.items[0].projectName == "harbor-api")
        #expect(plan.items[0].fitLabel() == Copy.Night.fitsFree)
        #expect(plan.items[1].fitLabel() == "Codex limit resets Monday")
        #expect(plan.items[2].agentMode == .agent)
        #expect(plan.items[2].sandboxPolicy == .workspace)
        #expect(!plan.items[2].autoApprove)
        #expect(plan.items[2].fit == .fits)
        #expect(plan.items[2].reason == "Legacy reason")
    }

    @Test func decodesNightReportAndReusesDecisionQueue() throws {
        let json = """
        {"shift_id": "ns-1", "is_unread": true, "ended_at": "2026-12-27T05:12:00Z", "stop_reason": "Disk space fell to 4.8 GB, floor is 5.0 GB",
         "ready": [{"task_id": "nt-1", "session_id": "s-1", "title": "Fix CSV header wrap", "proof": "+18 -4, 14 checks passed, no clash"}],
         "needs_you": [{"task_id": "nt-3", "session_id": "s-3", "title": "Handle empty invoice", "question": "Which value for empty tax?", "why": "question"}],
         "not_done": [{"task_id": "nt-4", "session_id": null, "title": "Rename fee column", "reason": "Disk space fell to 4.8 GB, floor is 5.0 GB"}],
         "cost": {"duration_seconds": 6480, "local_tasks": 2, "estimated_usd": 0.42, "by_agent": [{"agent_id": "codex", "tasks": 1, "estimated_usd": 0.42}]}}
        """
        let report = try JSONDecoder().decode(NightReport.self, from: Data(json.utf8))
        #expect(report.shiftID == "ns-1")
        #expect(report.isUnread)
        #expect(report.countsLine == "1 ready, 1 needs you, 1 not done")
        #expect(report.reviewButtonTitle == "Review 1 decision")
        #expect(report.homeUnreadLine == "Last night: 1 ready, 1 needs you, Open report")
        #expect(report.cost.totalTimeLine == "Total time 1 h 48 min")
        #expect(report.cost.byAgent[0].line(displayName: "Codex") == "Codex, 1 task, about $0.42")
        #expect(Copy.Night.localCost(tasks: report.cost.localTasks) == "Model on this computer, 2 tasks, $0")

        let allDecisions = DecisionsResponse(items: [
            DecisionItem(sessionID: "s-3", title: "Handle empty invoice", why: "question", questionID: "q-3", options: ["0", "null"], canDecide: true),
            DecisionItem(sessionID: "s-other", title: "Unrelated session", why: "question", questionID: "q-9", options: ["Yes"], canDecide: true),
        ])
        let filtered = report.decisionQueue(from: allDecisions)
        #expect(filtered.count == 1)
        #expect(filtered.current?.sessionID == "s-3")

        let emptyReport = NightReport()
        #expect(emptyReport.decisionQueue(from: allDecisions).isEmpty)

        // needsYou entries without a sessionID stay visible but never advertise a dead review button.
        let unlinkedReport = NightReport(
            shiftID: "ns-2",
            isUnread: true,
            needsYou: [NightReportNeedsYouItem(taskID: "nt-u", sessionID: nil, title: "Orphaned", question: "Fix?", why: "error")]
        )
        #expect(unlinkedReport.countsLine == "1 needs you")
        #expect(unlinkedReport.reviewButtonTitle == nil)
        #expect(unlinkedReport.waitingSessionIDs.isEmpty)
        let unlinkedState = NightQueueState.make(overview: NightOverviewResponse(), plan: NightPlanResponse(), report: unlinkedReport)
        #expect(unlinkedState.needsYouSlice.items.count == 1)
        #expect(unlinkedState.primaryAction == .addFromIssues)

        // Full report decoded as compact summary for /api/night's `last_report`.
        let summary = try JSONDecoder().decode(NightReportSummary.self, from: Data(json.utf8))
        #expect(summary.isUnread)
        #expect(summary.readyCount == 1)
        #expect(summary.needsYouCount == 1)
        #expect(summary.notDoneCount == 1)
        #expect(summary.estimatedUSD == 0.42)

        // Non-shift mutation replies with id/state must not fabricate a NightShift.
        let taskReply = try Made.decode(NightMutationResponse.self, ["ok": true, "id": "nt-1", "state": "skipped"])
        #expect(taskReply.ok)
        #expect(taskReply.shift == nil)
        let flatShiftReply = try Made.decode(NightMutationResponse.self, ["id": "ns-1", "state": "running", "morning_hour": 7, "disk_floor_gb": 5.0])
        #expect(flatShiftReply.shift?.id == "ns-1")
        #expect(flatShiftReply.shift?.state == .running)
        let nestedShiftReply = try Made.decode(NightMutationResponse.self, ["ok": true, "shift": ["id": "ns-2", "state": "paused"]])
        #expect(nestedShiftReply.shift?.id == "ns-2")
        #expect(nestedShiftReply.shift?.state == .paused)
    }

    @Test func decodesOverviewWithRuleSuggestionsAndPowerStatus() throws {
        let overview = try Made.decode(NightOverviewResponse.self, [
            "shift": ["id": "ns-1", "state": "running", "morning_hour": 7, "disk_floor_gb": 5.0, "only_when_idle": false],
            "power": [
                "can_start": true,
                "can_start_local": true,
                "max_parallel": 2,
                "summary": "Disk space 42.1 GB free (floor 5.0 GB), plugged in, cool, idle 12 min",
                "disk_free_gb": 42.1,
                "disk_floor_gb": 5.0,
                "disk_readings": ["/work/harbor-api": 42.1, "/bad": "nope", "/none": NSNull()],
                "power_source": "ac",
                "on_battery": false,
                "keep_awake_allowed": true,
                "thermal_state": "nominal",
                "idle_seconds": 720,
            ],
            "night_keep_awake": true,
            "suggestions": [
                ["id": "sug-1", "source": "correction", "project_path": "/work/harbor-api", "target": "agents_md", "sentence": "Use our own Button component for actions."],
            ],
        ])

        #expect(overview.shift?.state == .running)
        #expect(overview.nightKeepAwake)
        let readings = try #require(overview.power?.diskReadings)
        #expect((readings["/work/harbor-api"] ?? nil) == 42.1)
        #expect(readings.keys.contains("/bad"))
        #expect((readings["/bad"] ?? nil) == nil)
        #expect(overview.suggestions.count == 1)
        #expect(overview.suggestions[0].displayTargetFile == "AGENTS.md")

        let older = try Made.decode(NightOverviewResponse.self, [:])
        #expect(older.shift == nil)
        #expect(older.power == nil)
        #expect(!older.nightKeepAwake)
        #expect(older.settings.morningHour == 7)
        #expect(older.settings.diskFloorGB == 5.0)
        #expect(older.suggestions.isEmpty)

        let event = try Made.decode(NightEvent.self, ["type": "night_updated"])
        #expect(event == .nightUpdated)
        let offerEvent = try Made.decode(NightEvent.self, ["type": "rule_offer_updated"])
        #expect(offerEvent == .ruleOfferUpdated)
    }

    @Test func decodesWeekReportAndDrilldownKindly() throws {
        let report = try Made.decode(WeekReportResponse.self, [
            "days": 7,
            "in_main": ["sessions": 12, "lines_verified": 410, "branch": "main", "session_ids": ["s1", "s2"]],
            "waiting": [
                "sessions_waited_seconds": 11400,
                "user_waited_seconds": 7440,
                "user_median_wait_seconds": 660,
                "top_insight": [
                    "command": "npm test",
                    "project": "harbor-api",
                    "project_path": "/work/harbor-api",
                    "seconds": 11400,
                    "count": 4,
                ],
            ],
            "caught_by_checks": [
                ["check_name": "pytest", "failures": 5, "sessions": 4, "removed_tests_stopped": 1],
            ],
            "rework_by_agent": [
                ["agent_id": "codex", "agent_name": "Codex", "in_main": 7, "follow_up_fixes": 2, "undone": 1],
            ],
            "spent": [
                ["agent_id": "claude", "agent_name": "Claude Code", "tokens_in": 1_100_000, "tokens_cached": 902_000, "estimated_usd": 12.4],
                ["agent_id": "local", "agent_name": "This Mac", "tokens_in": 540_000, "is_local": true],
            ],
        ])

        #expect(!report.isEmpty)
        #expect(report.inMain.line == "12 sessions reached main, 410 lines verified")
        #expect(report.waiting.topBlockerLine == "Sessions waited 3 h 10 min for you, mostly for `npm test`. Always allow it in harbor-api?")
        #expect(report.waiting.userWaitLine == "You waited 2 h 04 min for agents, 11 min median")
        #expect(report.caughtByChecks[0].line == "pytest caught 5 failures in 4 sessions, 1 test removal stopped")
        #expect(report.reworkByAgent[0].line == "Codex: 7 in main, 2 needed fixes, 1 undone")
        #expect(report.spent[0].line == "Claude Code: 1.1M read, 82% cached, about $12.40")
        #expect(report.spent[1].line == "This Mac: 540K read, $0")

        let legacyDrilldown = try Made.decode(WeekItemsResponse.self, [
            "metric": "in_main",
            "sessions": [
                ["session_id": "s1", "title": "Fix CSV wrap"],
                ["title": "Removed", "deleted": true],
            ],
        ])
        #expect(legacyDrilldown.items.count == 2)
        #expect(legacyDrilldown.items[0].title == "Fix CSV wrap")
        #expect(legacyDrilldown.items[1].title == Copy.Workers.deletedSession)
    }
}

struct NightShiftLogicTests {
    @Test func nightPowerPolicyGuardsBatteryPauseAndUnknownPower() {
        #expect(NightPowerPolicy.shouldHoldAwake(isOnACPower: true, hasActiveWork: true, nightKeepAwake: false))
        #expect(NightPowerPolicy.shouldHoldAwake(isOnACPower: true, hasActiveWork: false, nightKeepAwake: true))
        #expect(NightPowerPolicy.shouldHoldAwake(isOnACPower: true, hasActiveWork: false, nightKeepAwake: true, shiftState: .running))
        #expect(!NightPowerPolicy.shouldHoldAwake(isOnACPower: true, hasActiveWork: false, nightKeepAwake: true, shiftState: .paused))
        #expect(!NightPowerPolicy.shouldHoldAwake(isOnACPower: true, hasActiveWork: false, nightKeepAwake: true, shiftState: .stopped))
        #expect(!NightPowerPolicy.shouldHoldAwake(isOnACPower: false, hasActiveWork: true, nightKeepAwake: true, shiftState: .running))
        #expect(!NightPowerPolicy.shouldHoldAwake(isOnACPower: true, hasActiveWork: false, nightKeepAwake: false))

        let acPower = NightPowerStatus(canStart: true, powerSource: .ac, onBattery: false, keepAwakeAllowed: true)
        let battPower = NightPowerStatus(canStart: false, powerSource: .battery, onBattery: true, batteryPercent: 72, keepAwakeAllowed: false)
        #expect(NightPowerPolicy.shouldHoldAwake(power: acPower, hasActiveWork: false, nightKeepAwake: true, shiftState: .running))
        #expect(!NightPowerPolicy.shouldHoldAwake(power: battPower, hasActiveWork: true, nightKeepAwake: true, shiftState: .running))
        #expect(!NightPowerPolicy.shouldHoldAwake(power: nil, hasActiveWork: true, nightKeepAwake: true, shiftState: .running))
    }

    @Test func nightQueueStateHandlesTwoHundredRowsStatesAndReorder() {
        let items = (1...200).map { idx in
            NightPlanItem(id: "nt-\(idx)", position: idx, project: "/work/harbor-api", title: "Task \(idx)", fit: .fits)
        }
        let plan = NightPlanResponse(planHash: "abc123", morningTarget: "2026-12-27T07:00:00-07:00", items: items)
        let power = NightPowerStatus(
            canStart: true,
            summary: "Disk space 42.1 GB free (floor 5.0 GB), plugged in, cool, idle 12 min",
            powerSource: .ac,
            onBattery: false,
            keepAwakeAllowed: true
        )
        let overview = NightOverviewResponse(
            shift: NightShift(id: "ns-1", state: .draft),
            power: power,
            nightKeepAwake: false,
            queuedCount: 200
        )

        let collapsed = NightQueueState.make(overview: overview, plan: plan, device: .mac)
        #expect(collapsed.queueSlice.items.count == 20)
        #expect(collapsed.queueSlice.hiddenCount == 180)
        #expect(collapsed.queueSlice.toggleTitle == "Show all 200")
        #expect(collapsed.statusLine == "Tonight, 200 tasks queued, morning target 7:00 AM")
        #expect(collapsed.canStart)
        #expect(collapsed.primaryAction == .startNight(taskCount: 200, isEnabled: true))
        #expect(collapsed.canEditMacSettings)
        #expect(collapsed.macOnlyNote == nil)

        let expanded = NightQueueState.make(overview: overview, plan: plan, queueExpanded: true)
        #expect(expanded.queueSlice.items.count == 200)
        #expect(expanded.queueSlice.toggleTitle == "Show fewer")

        let phone = NightQueueState.make(overview: overview, plan: plan, device: .phone)
        #expect(!phone.canEditMacSettings)
        #expect(phone.macOnlyNote == Copy.Night.changeOnMac)

        let offline = NightQueueState.make(overview: overview, plan: plan, isReachable: false, asOf: "6:10 AM")
        #expect(offline.cachedDimmed)
        #expect(offline.asOfLine == "As of 6:10 AM")
        #expect(offline.primaryAction == .tryAgain)

        let moved = NightQueueState.moveItem(in: Array(items.prefix(3)), fromID: "nt-2", offset: -1)
        #expect(moved == ["nt-2", "nt-1", "nt-3"])

        let paused = NightQueueState.make(
            overview: NightOverviewResponse(shift: NightShift(id: "ns-1", state: .paused), power: power, nightKeepAwake: true),
            plan: plan
        )
        #expect(paused.primaryAction == .resume)
        #expect(!paused.canStart)
        #expect(!paused.shouldHoldAwake)

        for state in [NightShiftState.stopped, .completed] {
            let ended = NightQueueState.make(
                overview: NightOverviewResponse(shift: NightShift(id: "ns-1", state: state), power: power),
                plan: plan
            )
            #expect(!ended.canStart)
            #expect(!ended.isPrimaryEnabled)
        }
        let unknownShift = NightQueueState.make(
            overview: NightOverviewResponse(shift: NightShift(id: "ns-1", state: .unknown), power: power),
            plan: plan
        )
        #expect(!unknownShift.canStart)
        #expect(!unknownShift.isPrimaryEnabled)

        let loadingWithCachedReport = NightQueueState.make(
            overview: NightOverviewResponse(lastReport: NightReportSummary(shiftID: "ns-0", isUnread: true, readyCount: 2, needsYouCount: 1)),
            plan: nil,
            hasLoaded: false
        )
        #expect(loadingWithCachedReport.contentState == .loading)
        #expect(loadingWithCachedReport.statusLine == Copy.Night.buildingPlan)
        #expect(!loadingWithCachedReport.isPrimaryEnabled)

        let missingPlanWithQueued = NightQueueState.make(
            overview: NightOverviewResponse(shift: NightShift(id: "ns-1", state: .draft), power: power, queuedCount: 3),
            plan: nil,
            hasLoaded: true
        )
        #expect(missingPlanWithQueued.contentState != .empty)
        #expect(missingPlanWithQueued.statusLine == "Tonight, 3 tasks queued, morning target 7:00 AM")
        #expect(!missingPlanWithQueued.canStart)
        #expect(!missingPlanWithQueued.isPrimaryEnabled)

        // Extreme durations and cache ratios must clamp instead of trapping on Int conversion.
        #expect(!NightFormatting.duration(seconds: 1e20).isEmpty)
        #expect(WeekSpentItem(agentID: "claude", tokensIn: 1, tokensCached: Int.max).cacheSharePercent == 100)
        #expect(WeekSpentItem(agentID: "claude", tokensIn: 100, tokensCached: 200).cacheSharePercent == 100)
        #expect(WeekSpentItem(agentID: "claude", tokensIn: 100, tokensCached: 0).cacheSharePercent == nil)

        let emptyWithWaiting = NightQueueState.make(
            overview: NightOverviewResponse(lastReport: NightReportSummary(shiftID: "ns-0", isUnread: true, readyCount: 2, needsYouCount: 1)),
            plan: NightPlanResponse()
        )
        #expect(emptyWithWaiting.primaryAction == .reviewDecisions(count: 1))
        #expect(emptyWithWaiting.homeUnreadLine == "Last night: 2 ready, 1 needs you, Open report")
        #expect(emptyWithWaiting.contentState == .empty)

        let unsupported = NightQueueState.make(overview: NightOverviewResponse(), isSupported: false)
        #expect(unsupported.statusLine == Copy.Night.olderHelper)
        #expect(!unsupported.canStart)
        #expect(!unsupported.isPrimaryEnabled)

        var badSettings = NightSettings(morningHour: 24, diskFloorGB: 0.5)
        #expect(badSettings.validationErrors() == [.morningHour, .diskFloorGB])
        badSettings = NightSettings(morningHour: 7, diskFloorGB: 5.0)
        #expect(badSettings.isValid)
        badSettings.diskFloorGB = .nan
        #expect(!badSettings.isValid)
    }

    @Test func weekSummaryStateFoldsTwoHundredRowsAndKeepsNoFilledButtons() {
        let caught = (1...200).map { idx in
            WeekCaughtItem(checkName: "check-\(idx)", failures: idx, sessions: 1)
        }
        let drilldown = (1...200).map { idx in
            WeekDrilldownItem(sessionID: "s-\(idx)", title: "Session \(idx)")
        }
        let report = WeekReportResponse(
            days: 7,
            inMain: WeekInMain(sessions: 200, linesVerified: 1400),
            caughtByChecks: caught
        )
        let folded = WeekSummaryState.make(report: report, drilldown: drilldown)
        #expect(!folded.showsFilledButton)
        #expect(folded.contentState == .content)
        #expect(folded.caughtSlice.items.count == 20)
        #expect(folded.caughtSlice.hiddenCount == 180)
        #expect(folded.caughtSlice.toggleTitle == "Show all 200")
        #expect(folded.drilldownSlice.items.count == 20)
        #expect(folded.drilldownSlice.toggleTitle == "Show all 200")

        let expanded = WeekSummaryState.make(
            report: report,
            drilldown: drilldown,
            caughtExpanded: true,
            drilldownExpanded: true
        )
        #expect(expanded.caughtSlice.items.count == 200)
        #expect(expanded.caughtSlice.toggleTitle == "Show fewer")
        #expect(expanded.drilldownSlice.items.count == 200)

        let empty = WeekSummaryState.make(report: WeekReportResponse())
        #expect(empty.contentState == .empty)
    }

    @Test func draftCopyFollowsVoiceRules() {
        let samples = [
            Copy.Night.title,
            Copy.Night.lastNight,
            Copy.Night.queueForTonight,
            Copy.Night.emptyQueue,
            Copy.Night.buildingPlan,
            Copy.Night.planHeading,
            Copy.Night.notTouchedNote,
            Copy.Night.nonGitRefusal,
            Copy.Night.changeOnMac,
            Copy.Night.olderHelper,
            Copy.Night.resumedAfterRestart,
            Copy.Night.fitsFree,
            Copy.Night.fitsLeft(71),
            Copy.Night.waitsLimitTight,
            Copy.Night.diskLow(free: 4.8, floor: 5.0),
            Copy.Night.diskLow(free: 4.9, floor: 4.96),
            Copy.Night.onBattery(percent: 72),
            Copy.Night.tooWarm,
            Copy.Night.lowMemory,
            Copy.Night.tonightSummary(tasks: 1, target: "7:00 AM"),
            Copy.Night.homeUnreadStrip(ready: 2, needsYou: 1),
            Copy.Night.reviewDecisions(1),
            Copy.Night.reviewDecisions(3),
            Copy.Week.title,
            Copy.Week.empty,
            Copy.Week.counting,
            Copy.Week.inMainLine(sessions: 12, lines: 410),
            Copy.Week.waitForYou(duration: "3 h 10 min", command: "npm test", project: "harbor-api"),
            Copy.Week.youWaited(duration: "2 h 04 min", median: "11 min"),
            Copy.Week.caughtLine(check: "pytest", failures: 5, sessions: 4, removedTests: 1),
            Copy.Week.reworkLine(agent: "Codex", inMain: 7, followUps: 2, undone: 1),
            Copy.Week.spentLine(agent: "Claude Code", read: "1.1M", cachePercent: 82, usd: "$12.40"),
            Copy.Week.localSpentLine(agent: "This Mac", read: "540K"),
        ]
        #expect(Copy.Night.diskLow(free: 4.9, floor: 4.96) == "Free disk space fell to 4.9 GB, minimum is 4.96 GB.")
        #expect(Copy.Night.diskLow(free: 4.96, floor: 5.0) == "Free disk space fell to 4.9 GB, minimum is 5.0 GB.")
        #expect(Copy.Night.diskLow(free: 99.96, floor: 100.0) == "Free disk space fell to 99.9 GB, minimum is 100 GB.")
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
            #expect(!text.localizedCaseInsensitiveContains("worktree"))
            #expect(!text.localizedCaseInsensitiveContains("please"))
            #expect(!text.localizedCaseInsensitiveContains("successfully"))
        }
    }

    @Test func anyHourCanEndTheWorkAndTheWordsFollowIt() {
        #expect(NightSettings(morningHour: 18, diskFloorGB: 5).isValid)
        #expect(Copy.Night.tonightSummary(tasks: 2, target: "7:00 AM", hour: 7) == "Tonight, 2 tasks queued, morning target 7:00 AM")
        #expect(Copy.Night.tonightSummary(tasks: 2, target: "6:00 PM", hour: 18) == "2 tasks queued, done by 6:00 PM")
    }
}

struct NightCallsTests {
    @MainActor @Test func phoneQueuesOnceAndOnlyClearsAfterAcceptance() async throws {
        let (client, log) = makeNightClient(port: 19712) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            return (200, Data(#"{"id":"nt-1","state":"queued"}"#.utf8))
        }
        let night = NightComposer()
        var accepted = 0
        func submit(_ text: String, attached: Bool = false, project: String? = "/repo") {
            night.queue(text, project: project, worker: nil, attached: attached, keys: KeyWatch(), client: client) {
                accepted += 1
            }
        }
        #expect(NightComposer.marked("fix") == "/tonight fix")
        #expect(NightComposer.marked("/tonight fix") == "/tonight fix")
        #expect(!NightComposer.matches("/tonightly"))
        let text = "  /tonight\n fix the tests "
        #expect(NightComposer.matches(text))
        submit("/tonight ")
        submit(text, attached: true)
        submit(text, project: nil)
        #expect(night.notice == Copy.Night.nonGitRefusal)
        #expect(!night.saving)
        submit(text)
        submit(text)
        #expect(accepted == 0)
        while night.saving { try await Task.sleep(for: .milliseconds(10)) }
        #expect(accepted == 1)
        #expect(night.notice == Copy.Night.addedToTonight)
        let requests = log.snapshot().filter { $0.method == "POST" }
        #expect(requests.count == 1)
        #expect(requests.first?.path == "/api/night/tasks")
        #expect(requests.first?.jsonBody?["prompt"] as? String == "fix the tests")
        #expect(requests.first?.jsonBody?["project"] as? String == "/repo")

        let (old, _) = makeNightClient(port: 19713) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Old","version":"0.9"}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not Found"}"#.utf8))
        }
        night.queue(text, project: "/repo", worker: nil, attached: false, keys: KeyWatch(), client: old) {
            accepted += 1
        }
        while night.saving { try await Task.sleep(for: .milliseconds(10)) }
        #expect(accepted == 1)
        #expect(night.failed)
        #expect(night.notice == Copy.Night.olderHelper)
    }


    @Test func nightAndWeekCallsHitContractRoutesAndHandleOlderHelpers() async throws {
        let port = 19701
        let (client, log) = makeNightClient(port: port) { request in
            let method = request.httpMethod ?? "GET"
            let path = request.url?.path ?? ""
            switch (method, path) {
            case ("GET", "/health"):
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            case ("GET", "/api/status"):
                return (200, Data(#"{"hostname":"Test","night_keep_awake":true}"#.utf8))
            case ("GET", "/api/night"):
                return (200, Data(#"{"shift":{"id":"ns-1","state":"draft"},"night_keep_awake":true}"#.utf8))
            case ("GET", "/api/night/plan"):
                return (200, Data(#"{"plan_hash":"h1","items":[]}"#.utf8))
            case ("POST", "/api/night/tasks"):
                return (200, Data(#"{"id":"nt-1","state":"queued"}"#.utf8))
            case ("DELETE", "/api/night/tasks/nt-1"):
                return (200, Data(#"{"ok":true}"#.utf8))
            case ("POST", "/api/night/plan/reorder"):
                return (200, Data(#"{"ok":true}"#.utf8))
            case ("PATCH", "/api/night/settings"):
                return (200, Data(#"{"morning_hour":8,"disk_floor_gb":10.0,"only_when_idle":true}"#.utf8))
            case ("POST", "/api/night/start"), ("POST", "/api/night/pause"), ("POST", "/api/night/stop"):
                return (200, Data(#"{"ok":true}"#.utf8))
            case ("GET", "/api/night/report"):
                return (200, Data(#"{"shift_id":"ns-1","is_unread":false,"ready":[],"needs_you":[],"not_done":[],"cost":{}}"#.utf8))
            case ("POST", "/api/night/report/seen"):
                return (200, Data(#"{"ok":true,"is_unread":false}"#.utf8))
            case ("GET", "/api/week"):
                return (200, Data(#"{"days":7,"in_main":{"sessions":1,"lines_verified":10}}"#.utf8))
            case ("GET", "/api/week/items"):
                return (200, Data(#"{"metric":"in_main","items":[{"session_id":"s1","title":"One"}]}"#.utf8))
            case ("PATCH", "/api/project"):
                return (200, Data(#"{"path":"/work/app","name":"app","has_git":true,"always_allowed":["npm test"]}"#.utf8))
            default:
                return (404, Data(#"{"detail":"Not Found"}"#.utf8))
            }
        }
        defer { NightStubURLProtocol.unregister(port: port) }

        #expect(try await client.fetchNightKeepAwake())
        let overview = try await client.fetchNightOverview()
        #expect(overview.shift?.id == "ns-1")
        #expect(try await client.fetchNightPlan().planHash == "h1")
        #expect(try await client.addNightTask(NightTaskCreateRequest(project: "/work/app", prompt: "Fix test")).id == "nt-1")
        #expect(try await client.removeNightTask(id: "nt-1").ok)
        #expect(try await client.reorderNightPlan(ids: ["nt-1"]).ok)
        let saved = try await client.updateNightSettings(NightSettingsUpdate(morningHour: 8, diskFloorGB: 10, onlyWhenIdle: true))
        #expect(saved.morningHour == 8)
        #expect(try await client.startNight(planHash: "h1").ok)
        #expect(try await client.pauseNight().ok)
        #expect(try await client.stopNight().ok)
        #expect(try await client.fetchNightReport(shiftID: "ns-1").shiftID == "ns-1")
        #expect(try await client.markNightReportSeen().ok)
        #expect(try await client.markNightReportSeen(shiftID: "ns-1").ok)
        let before = log.snapshot().count
        #expect(try await client.markDisplayedReportSeen(.init(shiftID: "read")))
        #expect(try await client.markDisplayedReportSeen(.init(isUnread: true)) == false)
        #expect(log.snapshot().count == before)
        #expect(try await client.markDisplayedReportSeen(.init(shiftID: "ns-1", isUnread: true)))
        #expect(log.snapshot().count == before + 1)
        let stale = try JSONDecoder().decode(NightReportSeenResponse.self, from: Data(#"{"seen":false}"#.utf8))
        #expect(!stale.ok)
        #expect(try await client.fetchWeek(days: 7, path: "/work/app").inMain.sessions == 1)
        #expect(try await client.fetchWeekItems(metric: "in_main", path: "/work/app").items.count == 1)
        try await client.addAlwaysAllowedCommand("npm test", projectPath: "/work/app")

        let recorded = log.snapshot()
        let addTask = try #require(recorded.first { $0.method == "POST" && $0.path == "/api/night/tasks" })
        #expect(addTask.jsonBody?["project"] as? String == "/work/app")
        #expect(addTask.jsonBody?["prompt"] as? String == "Fix test")
        #expect(addTask.jsonBody?["source"] as? String == "composer")
        #expect(addTask.jsonBody?["agent_mode"] as? String == "agent")
        #expect(addTask.jsonBody?["sandbox_policy"] as? String == "workspace")
        #expect(addTask.jsonBody?["auto_approve"] as? Bool == true)

        let reorder = try #require(recorded.first { $0.method == "POST" && $0.path == "/api/night/plan/reorder" })
        #expect(reorder.jsonBody?["ids"] as? [String] == ["nt-1"])

        let patchSettings = try #require(recorded.first { $0.method == "PATCH" && $0.path == "/api/night/settings" })
        #expect(patchSettings.jsonBody?["morning_hour"] as? Int == 8)
        #expect(patchSettings.jsonBody?["disk_floor_gb"] as? Double == 10.0)
        #expect(patchSettings.jsonBody?["only_when_idle"] as? Bool == true)

        let reportGet = try #require(recorded.first { $0.method == "GET" && $0.path == "/api/night/report" })
        #expect(reportGet.queryItems["shift_id"] == "ns-1")
        let seen = try #require(recorded.last { $0.path == "/api/night/report/seen" })
        #expect(seen.queryItems["shift_id"] == "ns-1")

        let weekGet = try #require(recorded.first { $0.method == "GET" && $0.path == "/api/week" })
        #expect(weekGet.queryItems["days"] == "7")
        #expect(weekGet.queryItems["path"] == "/work/app")

        let weekItemsGet = try #require(recorded.first { $0.method == "GET" && $0.path == "/api/week/items" })
        #expect(weekItemsGet.queryItems["metric"] == "in_main")
        #expect(weekItemsGet.queryItems["path"] == "/work/app")

        let patchProject = try #require(recorded.first { $0.method == "PATCH" && $0.path == "/api/project" })
        #expect(patchProject.queryItems["path"] == "/work/app")
        #expect(patchProject.jsonBody?["add_always_allowed"] as? [String] == ["npm test"])
        let startPost = try #require(recorded.first { $0.method == "POST" && $0.path == "/api/night/start" })
        #expect(startPost.jsonBody?["plan_hash"] as? String == "h1")

        let missingRoute = APIError.serverError(statusCode: 404, message: "Not Found")
        let missingTask = APIError.serverError(statusCode: 404, message: "Task not found")
        #expect(NightSupport.isRouteMissing(missingRoute))
        #expect(!NightSupport.isRouteMissing(missingTask))
        #expect(NightSupport.errorMessage(for: missingRoute) == Copy.Night.olderHelper)
        #expect(NightSupport.errorMessage(for: APIError.forbidden(""), macOnly: true) == Copy.Night.changeOnMac)

        for bad in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) {
                try NightPath.segment(bad)
            }
        }
    }

    @Test func olderHelper404ReturnsNilIgnoresSeenAndRejectsIgnoredAlwaysAllow() async throws {
        let port = 19702
        let (client, log) = makeNightClient(port: port) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Old","version":"0.9"}"#.utf8))
            }
            if request.url?.path == "/api/status" {
                return (200, Data(#"{"hostname":"Old"}"#.utf8))
            }
            if request.httpMethod == "PATCH", request.url?.path == "/api/project" {
                return (200, Data(#"{"path":"/work/app","name":"app","has_git":true,"always_allowed":[]}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not Found"}"#.utf8))
        }
        defer { NightStubURLProtocol.unregister(port: port) }

        #expect(try await client.fetchNightKeepAwake() == false)
        #expect(try await client.fetchNightOverviewIfSupported() == nil)
        #expect(try await client.fetchWeekIfSupported() == nil)
        try await client.markNightReportSeenSafely()
        #expect(log.snapshot().contains { $0.method == "POST" && $0.path == "/api/night/report/seen" })

        do {
            try await client.addAlwaysAllowedCommand("npm test", projectPath: "/work/app")
            Issue.record("Expected error when older helper ignores add_always_allowed")
        } catch let error as APIError {
            #expect(error.statusCode == 501)
            #expect(error.errorDescription == Copy.Night.olderHelper)
        }

        let authPort = 19703
        let (authClient, _) = makeNightClient(port: authPort) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Auth","version":"1.0"}"#.utf8))
            }
            return (401, Data(#"{"detail":"Unauthorized"}"#.utf8))
        }
        defer { NightStubURLProtocol.unregister(port: authPort) }

        do {
            try await authClient.markNightReportSeenSafely()
            Issue.record("Expected unauthorized error from markNightReportSeenSafely")
        } catch APIError.unauthorized {
            // Expected.
        }
    }
}

// MARK: - Test doubles

private struct NightRecordedRequest: Sendable {
    let method: String
    let path: String
    let query: String?
    let body: Data

    var queryItems: [String: String] {
        guard let query, !query.isEmpty,
              let components = URLComponents(string: "http://localhost?\(query)") else {
            return [:]
        }
        var result: [String: String] = [:]
        for item in components.queryItems ?? [] {
            if let value = item.value { result[item.name] = value }
        }
        return result
    }

    var jsonBody: [String: Any]? {
        guard !body.isEmpty else { return nil }
        return try? JSONSerialization.jsonObject(with: body) as? [String: Any]
    }
}

private final class NightRequestLog: @unchecked Sendable {
    private let lock = NSLock()
    private var requests: [NightRecordedRequest] = []

    func record(_ request: URLRequest) {
        let body: Data
        if let httpBody = request.httpBody {
            body = httpBody
        } else if let stream = request.httpBodyStream {
            body = Self.read(stream)
        } else {
            body = Data()
        }
        lock.withLock {
            requests.append(NightRecordedRequest(
                method: request.httpMethod ?? "GET",
                path: request.url?.path ?? "",
                query: request.url?.query,
                body: body
            ))
        }
    }

    func snapshot() -> [NightRecordedRequest] {
        lock.withLock { requests }
    }

    private static func read(_ stream: InputStream) -> Data {
        stream.open()
        defer { stream.close() }
        var data = Data()
        let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: 4096)
        defer { buffer.deallocate() }
        while stream.hasBytesAvailable {
            let count = stream.read(buffer, maxLength: 4096)
            if count > 0 { data.append(buffer, count: count) } else { break }
        }
        return data
    }
}

private final class NightStubURLProtocol: URLProtocol {
    typealias Handler = @Sendable (URLRequest) -> (Int, Data)

    private static let lock = NSLock()
    private static var handlers: [Int: (Handler, NightRequestLog)] = [:]

    static func register(port: Int, log: NightRequestLog, handler: @escaping Handler) {
        lock.withLock { handlers[port] = (handler, log) }
    }

    static func unregister(port: Int) {
        lock.withLock { handlers.removeValue(forKey: port) }
    }

    override class func canInit(with request: URLRequest) -> Bool {
        guard let port = request.url?.port else { return false }
        return lock.withLock { handlers[port] != nil }
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let port = request.url?.port,
              let entry = Self.lock.withLock({ Self.handlers[port] }) else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        entry.1.record(request)
        let (status, data) = entry.0(request)
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: status,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

private func makeNightClient(port: Int, handler: @escaping NightStubURLProtocol.Handler) -> (APIClient, NightRequestLog) {
    let log = NightRequestLog()
    NightStubURLProtocol.register(port: port, log: log, handler: handler)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [NightStubURLProtocol.self]
    let client = APIClient(
        config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"),
        urlSessionConfiguration: config
    )
    return (client, log)

}
