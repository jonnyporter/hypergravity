import Foundation
import Testing
@testable import Shared

struct LimitsTests {
    // MARK: - Work decoding

    @Test func workDecodesGuardHandoverRaceGroupAndNewActions() throws {
        let work = try Made.work("needs_you", "guard", "Stopped at 2:14 AM, same error 4 times, files are saved", [
            "next": ["do": "go_on", "title": "Continue"],
            "also": [
                ["do": "go_back", "title": "Undo changes"],
                ["do": "clean_switch", "title": "Clean hand-over", "agent": "codex"],
            ],
            "guard": [
                "kind": "same_error",
                "count": 4,
                "at": "2026-12-25T02:14:00Z",
                "file": NSNull(),
                "saved": true,
                "line": "Stopped at 2:14 AM, same error 4 times, files are saved",
            ],
            "handover": [
                "from_agent": "claude",
                "to_agent": "codex",
                "step": "step 4 of 6",
                "kept_attempts": 3,
                "clean": false,
                "auto": false,
                "at": "2026-12-25T23:12:00Z",
            ],
            "race": [
                "id": "race-9f1c",
                "recommended": true,
                "kept": false,
            ],
            "group": [
                "id": "grp-4a2b",
                "title": "Search rewrite",
                "part": 2,
                "of": 4,
                "waits_for": "Parse input",
            ],
        ])

        #expect(work.reason == .guard)
        #expect(work.guard?.knownKind == .sameError)
        #expect(work.guard?.count == 4)
        #expect(work.guard?.saved == true)
        #expect(work.guard?.file == nil)
        #expect(work.handover == Work.Handover(
            fromAgent: "claude",
            toAgent: "codex",
            step: "step 4 of 6",
            keptAttempts: 3,
            clean: false,
            auto: false,
            at: "2026-12-25T23:12:00Z"
        ))
        #expect(work.race == Work.Race(id: "race-9f1c", recommended: true, kept: false))
        #expect(work.group == Work.Group(id: "grp-4a2b", title: "Search rewrite", part: 2, of: 4, waitsFor: "Parse input"))
        #expect(work.also.compactMap(\.action) == [.goBack, .cleanSwitch])
        #expect(work.also[1].agentID == "codex")
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(work)) == work)

        let rawActions: [(String, Work.Action, Bool)] = [
            ("clean_switch", .cleanSwitch, true),
            ("keep_race", .keepRace, false),
            ("remove_loser", .removeLoser, false),
            ("split_plan", .splitPlan, false),
            ("start_group", .startGroup, false),
            ("land_group", .landGroup, false),
        ]
        for (raw, expected, writes) in rawActions {
            #expect(Work.Action(rawValue: raw) == expected)
            #expect(expected.startsWriting == writes)
        }
    }

    @Test func workDecodesMissingAndMalformedLimitFieldsKindly() throws {
        let older = try Made.work("ready", "checked", "34 checks passed")
        #expect(older.guard == nil)
        #expect(older.handover == nil)
        #expect(older.race == nil)
        #expect(older.group == nil)

        let damaged = try Made.work("needs_you", "guard", "Stopped", [
            "guard": ["kind": "future_kind", "count": "four", "saved": "yes", "line": "Stopped safely"],
            "handover": "not_an_object",
            "race": ["recommended": true],
            "group": ["id": ""],
        ])
        #expect(damaged.reason == .guard)
        #expect(damaged.guard?.kind == "future_kind")
        #expect(damaged.guard?.knownKind == nil)
        #expect(damaged.guard?.count == 0)
        #expect(damaged.guard?.saved == false)
        #expect(damaged.handover == nil)
        #expect(damaged.race == nil)
        #expect(damaged.group == nil)

        let emptyRace = try Made.work("ready", "checked", "Ready", ["race": ["id": ""]])
        #expect(emptyRace.race == nil)
    }

    // MARK: - Asked

    @Test func askedDecodesHandOverAndClean() throws {
        let clean = try Made.decode(Asked.self, ["do": "hand_over", "clean": true])
        #expect(clean.step == Asked.handOver)
        #expect(clean.isHandOver)
        #expect(clean.clean)
        #expect(clean.line == Copy.Asked.handOverClean)
        #expect(try JSONDecoder().decode(Asked.self, from: JSONEncoder().encode(clean)) == clean)

        let normal = try Made.decode(Asked.self, ["do": "hand_over"])
        #expect(normal.isHandOver)
        #expect(!normal.clean)
        #expect(normal.line == Copy.Asked.handOver)

        let older = try Made.decode(Asked.self, ["do": "fix_checks"])
        #expect(!older.isHandOver)
        #expect(!older.clean)

        var msg = ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "brief")
        msg.asked = clean
        #expect(msg.wasAsked?.line == Copy.Asked.handOverClean)

        let plain = ChatMessage(id: "m2", sessionID: "s1", role: .user, content: "Please hand over the login task.")
        #expect(plain.wasAsked == nil)

        #expect(Copy.Asked.handOver(to: "Codex", step: "step 4 of 6", keptAttempts: 3)
            == "Handed over to Codex at step 4 of 6, kept goal and 3 failed attempts")
        #expect(Copy.Asked.handOverClean(to: "Codex") == "Started clean with Codex, kept agreed goal")
    }

    // MARK: - Workers, pacing, race, and group models

    @Test func workersResponseMatchesContractJSON() throws {
        let now = Date(timeIntervalSince1970: 1_798_066_800)
        let response = try Made.decode(WorkersResponse.self, [
            "agents": [[
                "id": "claude",
                "name": "Claude Code",
                "state": "ready",
                "plan": "Max",
                "usage": [
                    ["name": "5 hours", "used": 0.92, "resets_at": 1_798_081_200],
                    ["name": "Week", "used": 0.60, "resets_at": 1_798_498_800],
                ],
                "outlook": [
                    "left": 0.40,
                    "resets_at": 1_798_498_800,
                    "to_come": 0.714,
                    "used_up_until": NSNull(),
                    "runs_out_at": 1_798_354_800,
                    "seen_at": 1_798_066_740,
                ],
                "record": [
                    "sessions": 14,
                    "landed": 12,
                    "median_minutes": 14,
                    "median_rounds": 2,
                    "undone": 1,
                ],
                "cost": [
                    "tokens_in": 1_200_000,
                    "tokens_cached": 1_008_000,
                    "tokens_out": 84_000,
                    "estimated_usd": 14.2,
                    "is_estimate": true,
                    "by_day": [["day": "2026-12-25", "tokens_in": 180_000, "estimated_usd": 2.1]],
                ],
            ]],
            "advice": [
                "worker": "local",
                "others": ["codex", "claude"],
                "because": "saving",
                "plan": "claude",
                "until": 1_798_256_880,
                "line": "Small fixes suggest Qwen3 14B while Claude Code catches up",
            ],
            "settings": [
                "hand_over_auto": false,
                "suggest_local_when_low": true,
                "fallback_order": ["codex", "antigravity", "local"],
                "guards": [
                    "same_error_limit": 4,
                    "no_progress_turns": 7,
                    "no_progress_share": 0.05,
                    "stall_seconds": 180,
                    "emptied_min_lines": 200,
                    "emptied_min_bytes": 8192,
                    "min_free_disk_gb": 2.0,
                    "max_run_disk_drop_gb": 5.0,
                ],
            ],
        ])

        let claude = try #require(response.agents.first)
        #expect(claude.outlook?.left == 0.40)
        #expect(claude.outlook?.toCome == 0.714)
        #expect(claude.outlook?.runsOutAt == 1_798_354_800)
        #expect(claude.outlook?.seenAt == 1_798_066_740)
        #expect(claude.outlook?.isBehindPace() == true)
        #expect(claude.outlook?.paceLine(now: now) == Copy.Workers.aheadOfPace)
        #expect(claude.record?.line(projectName: "harbor-api") == "In harbor-api, 12 of 14 reached main, 14 min median, 2 rounds")
        #expect(claude.cost?.line(isLocal: false) == "1.2M read, 84% cached, about $14.20 if billed by API")
        #expect(claude.usageLine(now: now)?.hasPrefix("8% of 5 hours left, resets ") == true)

        #expect(response.advice?.worker == "local")
        #expect(response.advice?.others == ["codex", "claude"])
        #expect(response.advice?.reason == .saving)
        #expect(response.advice?.plan == "claude")
        #expect(response.advice?.until == 1_798_256_880)

        #expect(response.settings.handOverAuto == false)
        #expect(response.settings.suggestLocalWhenLow == true)
        #expect(response.settings.guards.isValid)
        #expect(response.settings.guards.summaryLine == "Same error 4 times, 7 turns without progress, emptied file, under 2 GB free")
    }

    @Test func pacingAdviceCostRecordAndBoundsHandleEdgeCases() throws {
        let usedUp = try Made.decode(WorkerAdvice.self, ["worker": "codex", "because": "used up", "plan": "claude", "until": 2_000_000_000])
        #expect(usedUp.reason == .usedUp)

        let unknown = try Made.decode(WorkerAdvice.self, ["because": "future_reason", "line": "Keep going"])
        #expect(unknown.reason == nil)
        #expect(unknown.line == "Keep going")

        let tight = WorkerOutlook(left: 0.45, resetsAt: 1_900_000_000, toCome: 0.50, seenAt: 1_800_000_000)
        #expect(!tight.isBehindPace())
        #expect(tight.paceLine(now: Date(timeIntervalSince1970: 1_800_000_000)) == Copy.Workers.paceTight)

        let plenty = WorkerOutlook(left: 0.80, resetsAt: 1_900_000_000, toCome: 0.50, seenAt: 1_800_000_000)
        #expect(plenty.paceLine(now: Date(timeIntervalSince1970: 1_800_000_000)) == Copy.Workers.roomForLongWork)

        let earlyBehind = WorkerOutlook(left: 0.40, resetsAt: 1_900_000_000, toCome: 0.92, seenAt: 1_800_000_000)
        #expect(earlyBehind.isBehindPace())
        #expect(earlyBehind.paceLine(now: Date(timeIntervalSince1970: 1_800_000_000)) == Copy.Workers.aheadOfPace)

        let earlyTight = WorkerOutlook(left: 0.85, resetsAt: 1_900_000_000, toCome: 0.92, seenAt: 1_800_000_000)
        #expect(!earlyTight.isBehindPace())
        #expect(earlyTight.paceLine(now: Date(timeIntervalSince1970: 1_800_000_000)) == Copy.Workers.paceTight)

        let clamped = try Made.decode(WorkerOutlook.self, ["left": 1.8, "to_come": -0.2, "seen_at": 100])
        #expect(clamped.left == 1.0)
        #expect(clamped.toCome == 0.0)

        #expect(WorkerRecord().line(projectName: "harbor-api") == Copy.Workers.noFinishedSessions)
        #expect(WorkerCost(tokensIn: 420_000, estimatedUSD: 0).line(isLocal: true) == "420K read, $0")
        #expect(WorkerCost().line(isLocal: false) == Copy.Workers.noCostReported)

        let defaultSettings = try Made.decode(WorkerSettings.self, [:])
        #expect(defaultSettings.handOverAuto == false)
        #expect(defaultSettings.suggestLocalWhenLow == true)
        #expect(defaultSettings.guards.isValid)

        var badGuards = GuardSettings()
        badGuards.sameErrorLimit = 1
        #expect(!badGuards.isValid)
        badGuards = GuardSettings()
        badGuards.minFreeDiskGB = 51.0
        #expect(!badGuards.isValid)

        let deletedRun = try Made.decode(WorkerRun.self, ["agent_id": "codex", "title": "Old", "deleted": true])
        #expect(deletedRun.displayTitle == Copy.Workers.deletedSession)
    }

    @Test func raceComparisonAndGroupSummaryDecodeAndMerge() throws {
        let race = try Made.decode(RaceComparison.self, [
            "id": "race-9f1c",
            "project": "/work/harbor-api",
            "base_commit": "a1b2c3d4",
            "kept_session_id": NSNull(),
            "recommended_session_id": "s-codex",
            "why_recommended": "Passed all 34 checks with fewer changed lines",
            "entries": [[
                "session_id": "s-codex",
                "agent_id": "codex",
                "model_id": "default",
                "checks_passed": 34,
                "checks_failed": 0,
                "added": 48,
                "removed": 12,
                "files": 3,
                "seconds": 250,
                "estimated_usd": 0.42,
                "limit_share": 0.03,
                "copy_removed": false,
            ]],
        ])
        #expect(!race.isDecided)
        #expect(race.recommendedEntry?.checksLine == "34 passed")
        #expect(race.recommendedEntry?.diffLine == "+48 -12")
        #expect(race.recommendedEntry?.durationLine == "4 min 10 s")
        #expect(race.recommendedEntry?.costLine == "$0.42 est.")

        let partialRace = try Made.decode(RaceComparison.self, [
            "id": "race-9f1c",
            "kept_session_id": "s-codex",
            "recommended_session_id": "s-codex",
        ])
        let mergedRace = race.merging(partialRace)
        #expect(mergedRace.isDecided)
        #expect(mergedRace.project == "/work/harbor-api")
        #expect(mergedRace.entries.count == 1)

        let group = try Made.decode(GroupSummary.self, [
            "id": "grp-4a2b",
            "project": "/work/harbor-api",
            "title": "Search rewrite",
            "target": "main",
            "integration_branch": "hyg/group-4a2b",
            "state": "working",
            "line": "3 working, 1 waiting for Parse input",
            "parts": [[
                "id": "p1",
                "session_id": "s1",
                "title": "Parse input",
                "prompt": "Parse query syntax",
                "agent_id": "codex",
                "model_id": "default",
                "touches": ["parser.py"],
                "after": [],
                "stage": "working",
            ]],
        ])
        #expect(group.workState == .working)
        #expect(group.parts.first?.touches == ["parser.py"])

        let partialGroup = try Made.decode(GroupSummary.self, [
            "id": "grp-4a2b",
            "state": "ready",
            "line": "4 ready",
        ])
        let mergedGroup = group.merging(partialGroup)
        #expect(mergedGroup.state == "ready")
        #expect(mergedGroup.line == "4 ready")
        #expect(mergedGroup.title == "Search rewrite")
        #expect(mergedGroup.parts.count == 1)

        let trunkGroup = try Made.decode(GroupSummary.self, [
            "id": "grp-trunk",
            "project": "/work/harbor-api",
            "title": "Trunk split",
            "target": "trunk",
            "state": "working",
            "parts": [["id": "p1", "title": "One"]],
        ])
        let partialWithProject = try Made.decode(GroupSummary.self, [
            "id": "grp-trunk",
            "project": "/work/harbor-api",
            "state": "ready",
            "line": "4 ready",
        ])
        let mergedTrunk = trunkGroup.merging(partialWithProject)
        #expect(mergedTrunk.target == "trunk")
        #expect(mergedTrunk.displayTarget == "trunk")
        #expect(mergedTrunk.state == "ready")

        let explicitMain = try Made.decode(GroupSummary.self, [
            "id": "grp-trunk",
            "target": "main",
        ])
        #expect(mergedTrunk.merging(explicitMain).target == "main")

        let omittedTarget = try Made.decode(GroupSummary.self, ["id": "grp-default"])
        #expect(omittedTarget.target.isEmpty)
        #expect(omittedTarget.displayTarget == "main")
        let roundTrippedPartial = try JSONDecoder().decode(GroupSummary.self, from: JSONEncoder().encode(partialWithProject))
        #expect(roundTrippedPartial.target.isEmpty)
    }

    // MARK: - SessionGroups folding and WorkRow guard rules

    @Test func sessionGroupsFoldSplitPlanPartsUnderWorstState() throws {
        func part(_ id: String, state: String, num: Int, of total: Int = 4, waitsFor: String? = nil) throws -> SessionSummary {
            var groupFields: [String: Any] = ["id": "grp-4a2b", "title": "Search rewrite", "part": num, "of": total]
            if let waitsFor { groupFields["waits_for"] = waitsFor }
            let why = state == "done" ? "in_main" : (state == "needs_you" ? "guard" : "writing")
            let work = try Made.work(state, why, "Part \(num)", ["group": groupFields])
            return try Made.session(id, work: work, updated: "2026-12-25T12:0\(num):00Z")
        }

        let standalone = try Made.session("solo", work: Made.work("checked"))
        let grouped = SessionGroups([
            try part("p1", state: "working", num: 1),
            try part("p2", state: "needs_you", num: 2),
            try part("p3", state: "working", num: 3),
            try part("p4", state: "working", num: 4, waitsFor: "Parse input"),
            standalone,
        ])

        let roof = try #require(grouped.planRoof(id: "grp-4a2b"))
        #expect(roof.state == .needsYou)
        #expect(roof.sessions.map(\.id) == ["p1", "p2", "p3", "p4"])
        #expect(roof.summary == "2 working, 1 waiting for Parse input, 1 needs you")

        let needsYouGroup = try #require(grouped.groups.first { $0.kind == .state(.needsYou) })
        let workingGroup = try #require(grouped.groups.first { $0.kind == .state(.working) })
        let readyGroup = try #require(grouped.groups.first { $0.kind == .state(.ready) })

        #expect(grouped.entries(in: needsYouGroup) == [.plan(roof)])
        #expect(grouped.entries(in: workingGroup).isEmpty)
        #expect(grouped.entries(in: readyGroup) == [.session(standalone)])
        #expect(grouped.visibleGroups.map(\.kind) == [.state(.needsYou), .state(.ready)])

        let staleWaitsSummary = SessionGroups.planSummary(for: [
            try part("s-wait-needs", state: "needs_you", num: 1, waitsFor: "Parse input"),
            try part("s-wait-done", state: "done", num: 2, waitsFor: "Parse input"),
            try part("s-wait-work", state: "working", num: 3, waitsFor: "Parse input"),
        ])
        #expect(staleWaitsSummary == "1 waiting for Parse input, 1 needs you, 1 done")

        let doneGrouped = SessionGroups([
            try part("d1", state: "done", num: 1),
            try part("d2", state: "done", num: 2),
            try part("d3", state: "done", num: 3),
            try part("d4", state: "done", num: 4),
            try Made.session("solo-1", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T11:01:00Z"),
            try Made.session("solo-2", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T11:02:00Z"),
        ])
        let doneGroup = try #require(doneGrouped.visibleGroups.first { $0.kind == .state(.done) })
        #expect(doneGrouped.entries(in: doneGroup).count == 3)
        #expect(!doneGrouped.hidesEntries(in: doneGroup))

        let overflowingDone = SessionGroups([
            try part("d1", state: "done", num: 1),
            try part("d2", state: "done", num: 2),
            try part("d3", state: "done", num: 3),
            try part("d4", state: "done", num: 4),
            try Made.session("solo-1", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:11:00Z"),
            try Made.session("solo-2", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:12:00Z"),
            try Made.session("solo-3", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:13:00Z"),
            try Made.session("solo-4", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:14:00Z"),
            try Made.session("solo-5", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:15:00Z"),
        ])
        let overflowingGroup = try #require(overflowingDone.visibleGroups.first { $0.kind == .state(.done) })
        #expect(overflowingDone.entries(in: overflowingGroup).count == 5)
        #expect(overflowingDone.hidesEntries(in: overflowingGroup))
        #expect(overflowingDone.entries(in: overflowingGroup, with: "d1").count == 6)
    }

    @Test func workRowHidesUndoChangesWhenGuardHasNoSnapshot() throws {
        let unsaved = try Made.work("needs_you", "guard", "Stopped before emptying router.ts", [
            "next": ["do": "go_on", "title": "Continue"],
            "also": [["do": "go_back", "title": "Undo changes"]],
            "guard": ["kind": "file_emptied", "file": "router.ts", "saved": false, "at": "2026-12-25T02:14:00Z"],
        ])
        let unsavedRow = try #require(WorkRow(unsaved, now: .init(run: Made.ending())))
        #expect(unsavedRow.actions == [.goOn])
        #expect(unsavedRow.note == Copy.Workers.noSnapshotNote)
        #expect(unsavedRow.when == TimestampFormatter.short("2026-12-25T02:14:00Z"))

        let saved = try Made.work("needs_you", "guard", "Stopped at 2:14 AM, same error 4 times, files are saved", [
            "next": ["do": "go_on", "title": "Continue"],
            "also": [["do": "go_back", "title": "Undo changes"]],
            "guard": ["kind": "same_error", "count": 4, "saved": true, "at": "2026-12-25T02:14:00Z"],
        ])
        let savedRow = try #require(WorkRow(saved, now: .init(run: Made.ending())))
        #expect(savedRow.actions == [.goOn, .goBack])
        #expect(savedRow.note == nil)

        let missingGuard = try Made.work("needs_you", "guard", "Stopped", [
            "next": ["do": "go_on", "title": "Continue"],
            "also": [["do": "go_back", "title": "Undo changes"]],
        ])
        let missingGuardRow = try #require(WorkRow(missingGuard, now: .init(run: Made.ending())))
        #expect(missingGuardRow.actions == [.goOn])
        #expect(missingGuardRow.note == Copy.Workers.noSnapshotNote)

        let malformedGuard = try Made.work("needs_you", "guard", "Stopped", [
            "next": ["do": "go_back", "title": "Undo changes", "note": "Reverts edits"],
            "guard": "bad",
        ])
        let malformedGuardRow = try #require(WorkRow(malformedGuard, now: .init(run: Made.ending())))
        #expect(malformedGuardRow.next == nil)
        #expect(malformedGuardRow.actions.isEmpty)
        #expect(malformedGuardRow.note == Copy.Workers.noSnapshotNote)

        let badTimestamp = try Made.work("needs_you", "guard", "Stopped", [
            "next": ["do": "go_on", "title": "Continue"],
            "guard": ["kind": "same_error", "saved": true, "at": "bad"],
        ])
        let badTimestampRow = try #require(WorkRow(badTimestamp, now: .init(run: Made.ending())))
        #expect(badTimestampRow.when == TimestampFormatter.short("2026-12-25T12:00:00Z"))

        let limitWithClean = try Made.work("needs_you", "limit", "Claude Code limit resets at 4:00 PM, Codex has 71% left", [
            "next": ["do": "switch", "title": "Use Codex", "agent": "codex"],
            "also": [
                ["do": "wait", "title": "Resume at 4:00 PM"],
                ["do": "clean_switch", "title": "Clean hand-over", "agent": "codex"],
            ],
        ])
        let limitRow = try #require(WorkRow(limitWithClean, now: .init(run: Made.ending())))
        #expect(limitRow.filled?.action == .switch)
        #expect(limitRow.also.compactMap(\.action) == [.wait, .cleanSwitch])
    }

    // MARK: - APIClient probe before sending agent/clean

    @Test func apiClientProbesWorkersBeforeSendingAgentOrClean() async throws {
        let portSupported = 19401
        let (clientSupported, logSupported) = makeClient(port: portSupported) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if request.url?.path == "/api/workers" {
                return (200, Data(#"{"agents":[],"settings":{}}"#.utf8))
            }
            return (200, Data(#"{"state":"working","why":"writing","line":"Handing over"}"#.utf8))
        }
        defer { StubURLProtocol.unregister(port: portSupported) }

        let shown = try Made.work("needs_you", "limit", "Limit reached", [
            "next": ["do": "switch", "title": "Use Codex", "agent": "codex"],
        ])
        _ = try await clientSupported.carryOutStep(.cleanSwitch, sessionID: "s1", shown: shown, agent: "codex", clean: true)
        _ = try await clientSupported.carryOutStep(.switch, sessionID: "s1", shown: shown, agent: "codex", clean: false)

        let requestsSupported = logSupported.snapshot()
        #expect(requestsSupported.map { "\($0.method) \($0.path)" } == [
            "GET /health",
            "GET /api/workers",
            "POST /api/sessions/s1/do",
            "POST /api/sessions/s1/do",
        ])
        let firstBody = try #require(requestsSupported[2].jsonBody)
        #expect(firstBody["do"] as? String == "switch")
        #expect(firstBody["why"] as? String == "limit")
        #expect(firstBody["agent"] as? String == "codex")
        #expect(firstBody["clean"] as? Bool == true)

        let secondBody = try #require(requestsSupported[3].jsonBody)
        #expect(secondBody["agent"] as? String == "codex")
        #expect(!secondBody.keys.contains("clean"))

        // Older helper returning 404 refuses clean_switch and omits `agent` on non-clean switch.
        let portOld = 19402
        let (clientOld, logOld) = makeClient(port: portOld) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if request.url?.path == "/api/workers" {
                return (404, Data(#"{"detail":"Not found"}"#.utf8))
            }
            return (200, Data(#"{"state":"working","why":"writing","line":"Handing over"}"#.utf8))
        }
        defer { StubURLProtocol.unregister(port: portOld) }

        do {
            _ = try await clientOld.carryOutStep(.cleanSwitch, sessionID: "s1", shown: shown, agent: "codex", clean: true)
            Issue.record("Expected clean hand-over to fail when /api/workers returns 404")
        } catch let error as APIError {
            #expect(error.statusCode == 501)
        }
        #expect(logOld.snapshot().filter { $0.method == "POST" }.isEmpty)

        _ = try await clientOld.carryOutStep(.switch, sessionID: "s1", shown: shown, agent: "codex", clean: false)
        let oldPosts = logOld.snapshot().filter { $0.method == "POST" }
        #expect(oldPosts.count == 1)
        let oldBody = try #require(oldPosts[0].jsonBody)
        #expect(oldBody["do"] as? String == "switch")
        #expect(!oldBody.keys.contains("agent"))
        #expect(!oldBody.keys.contains("clean"))

        // Transient 500 refuses clean_switch and non-clean switch with an explicit agent without caching false.
        let portTransient = 19403
        let workerAttempts = Counter()
        let (clientTransient, logTransient) = makeClient(port: portTransient) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if request.url?.path == "/api/workers" {
                let n = workerAttempts.next()
                return n <= 2
                    ? (500, Data(#"{"detail":"Busy"}"#.utf8))
                    : (200, Data(#"{"agents":[],"settings":{}}"#.utf8))
            }
            return (200, Data(#"{"state":"working","why":"writing","line":"Handing over"}"#.utf8))
        }
        defer { StubURLProtocol.unregister(port: portTransient) }

        do {
            _ = try await clientTransient.carryOutStep(.cleanSwitch, sessionID: "s1", shown: shown, agent: "codex", clean: true)
            Issue.record("Expected clean hand-over to fail when /api/workers returns 500")
        } catch let error as APIError {
            #expect(error.statusCode == 503)
        }
        do {
            _ = try await clientTransient.carryOutStep(.switch, sessionID: "s1", shown: shown, agent: "codex", clean: false)
            Issue.record("Expected explicit-agent switch to fail when /api/workers returns 500")
        } catch let error as APIError {
            #expect(error.statusCode == 503)
        }
        #expect(logTransient.snapshot().filter { $0.method == "POST" }.isEmpty)

        _ = try await clientTransient.carryOutStep(.switch, sessionID: "s1", shown: shown, agent: "codex", clean: false)
        let transientPosts = logTransient.snapshot().filter { $0.method == "POST" }
        #expect(transientPosts.count == 1)
        let transientBody = try #require(transientPosts[0].jsonBody)
        #expect(transientBody["agent"] as? String == "codex")
        #expect(!transientBody.keys.contains("clean"))

        // Updating token invalidates the cached probe.
        await clientSupported.updateConfig(ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(portSupported)", token: "new-token"))
        #expect(await clientSupported.probeWorkersSupport() == true)
        #expect(logSupported.snapshot().filter { $0.path == "/api/workers" }.count == 2)
    }

    @Test func apiClientIgnoresStaleWorkersProbeAfterUpdateConfig() async throws {
        let portA = 19405
        let portB = 19406
        let entered = Gate()
        let release = Gate()
        let (client, _) = makeClient(port: portA) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"A","version":"1.0"}"#.utf8))
            }
            entered.open()
            release.wait(timeout: 5)
            return (200, Data(#"{"agents":[],"settings":{}}"#.utf8))
        }
        let logB = RequestLog()
        StubURLProtocol.register(port: portB, log: logB) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"B","version":"1.0"}"#.utf8))
            }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        defer {
            release.open()
            StubURLProtocol.unregister(port: portA)
            StubURLProtocol.unregister(port: portB)
        }

        let probeTask = Task { await client.probeWorkers() }
        for _ in 0..<200 where !entered.isOpened {
            try await Task.sleep(for: .milliseconds(5))
        }
        #expect(entered.isOpened)

        await client.updateConfig(ConnectionConfig(macName: "B", lanURL: "http://127.0.0.1:\(portB)", token: "t2"))
        release.open()

        let staleResult = await probeTask.value
        #expect(staleResult == .unavailable)
        #expect(await client.probeWorkers() == .unsupported)
        #expect(logB.snapshot().contains { $0.path == "/api/workers" })
    }

    @Test func apiClientLimitsRoutesUseContractPathsAndRejectTraversal() async throws {
        let port = 19404
        let (client, log) = makeClient(port: port) { request in
            switch (request.httpMethod ?? "", request.url?.path ?? "") {
            case ("GET", "/health"):
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            case ("GET", "/api/workers"):
                return (200, Data(#"{"agents":[],"settings":{}}"#.utf8))
            case ("PATCH", "/api/workers/settings"):
                return (200, Data(#"{"hand_over_auto":true,"suggest_local_when_low":true,"fallback_order":["codex"],"guards":{}}"#.utf8))
            case ("POST", "/api/races"), ("GET", "/api/races/race-1"), ("POST", "/api/races/race-1/keep"), ("POST", "/api/races/race-1/remove-loser"):
                return (200, Data(#"{"id":"race-1","project":"/p","entries":[]}"#.utf8))
            case ("GET", "/api/groups"):
                return (200, Data(#"{"groups":[{"id":"grp-1","title":"Split","state":"working","line":"1 working","parts":[]}]}"#.utf8))
            case ("POST", "/api/groups/propose"), ("POST", "/api/groups/grp-1/start"), ("POST", "/api/groups/grp-1/land"):
                return (200, Data(#"{"id":"grp-1","title":"Split","state":"working","line":"1 working","parts":[]}"#.utf8))
            default:
                return (404, Data(#"{"detail":"Unexpected"}"#.utf8))
            }
        }
        defer { StubURLProtocol.unregister(port: port) }

        _ = try await client.fetchWorkers(path: "/work/harbor-api", days: 7)
        let saved = try await client.updateWorkerSettings(WorkerSettingsUpdate(handOverAuto: true))
        #expect(saved.handOverAuto == true)
        _ = try await client.createRace(CreateRaceRequest(project: "/p", prompt: "Fix", agents: [.init(agentID: "codex"), .init(agentID: "claude")]))
        _ = try await client.fetchRace(id: "race-1")
        _ = try await client.keepRace(id: "race-1", sessionID: "s1")
        _ = try await client.removeRaceLoser(id: "race-1", confirm: true)
        let groups = try await client.fetchGroups()
        #expect(groups.map(\.id) == ["grp-1"])
        _ = try await client.proposeGroup(GroupProposeRequest(sessionID: "s1"))
        _ = try await client.startGroup(id: "grp-1")
        _ = try await client.landGroup(id: "grp-1")

        let paths = log.snapshot().map { "\($0.method) \($0.path)" }
        #expect(paths.contains("PATCH /api/workers/settings"))
        #expect(paths.contains("POST /api/races/race-1/remove-loser"))
        #expect(paths.contains("POST /api/groups/grp-1/land"))

        for bad in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) {
                try APIClient.safePathSegment(bad, under: "/api/races")
            }
        }
    }

    // MARK: - /ws/events polling fallback

    @MainActor
    @Test func eventsSocketFallsBackToPollingOn404AndMergesEvents() async throws {
        let helper = FakeEventsHelper()
        helper.transportError = APIError.serverError(statusCode: 404, message: "Not found")
        helper.groups = [
            GroupSummary(
                id: "grp-4a2b",
                project: "/work/harbor-api",
                title: "Search rewrite",
                target: "main",
                integrationBranch: "hyg/group-4a2b",
                state: "working",
                line: "3 working",
                parts: [.init(id: "p1", sessionID: "s1", title: "Parse input")]
            ),
        ]
        helper.races["race-9f1c"] = RaceComparison(
            id: "race-9f1c",
            project: "/work/harbor-api",
            recommendedSessionID: "s-codex",
            entries: [.init(sessionID: "s-codex", agentID: "codex", checksPassed: 34)]
        )

        let socket = EventsSocket(client: helper, pollInterval: .milliseconds(25))
        socket.openRaceID = "race-9f1c"
        var groupEvents: [GroupSummary] = []
        var raceEvents: [RaceComparison] = []
        socket.onGroupUpdated = { groupEvents.append($0) }
        socket.onRaceUpdated = { raceEvents.append($0) }

        socket.start()
        for _ in 0..<200 where socket.mode != .polling || socket.groups.isEmpty || socket.races.isEmpty {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(socket.mode == .polling)
        #expect(socket.groups.map(\.id) == ["grp-4a2b"])
        #expect(socket.races["race-9f1c"]?.entries.count == 1)
        #expect(groupEvents.count == 1)
        #expect(raceEvents.count == 1)

        // Partial socket events keep fields omitted by /ws/events payloads.
        socket.handleEventData(Data(#"{"type":"group_updated","group":{"id":"grp-4a2b","state":"ready","line":"4 ready"}}"#.utf8))
        socket.handleEventData(Data(#"{"type":"race_updated","race":{"id":"race-9f1c","kept_session_id":"s-codex","recommended_session_id":"s-codex"}}"#.utf8))
        #expect(socket.groups[0].state == "ready")
        #expect(socket.groups[0].line == "4 ready")
        #expect(socket.groups[0].title == "Search rewrite")
        #expect(socket.groups[0].parts.count == 1)
        #expect(socket.races["race-9f1c"]?.keptSessionID == "s-codex")
        #expect(socket.races["race-9f1c"]?.entries.count == 1)
        socket.stop()
    }

    @MainActor
    @Test func eventsSocketStopsCleanlyOn404EverywhereOr401() async {
        let oldHelper = FakeEventsHelper()
        oldHelper.transportError = APIError.serverError(statusCode: 404, message: "Not found")
        oldHelper.groupsError = APIError.serverError(statusCode: 404, message: "Not found")
        let oldSocket = EventsSocket(client: oldHelper, pollInterval: .milliseconds(20))
        oldSocket.start()
        for _ in 0..<200 where !oldSocket.isUnsupported {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(oldSocket.isUnsupported)
        #expect(oldSocket.mode == .disconnected)
        oldSocket.stop()

        let authHelper = FakeEventsHelper()
        authHelper.transportError = APIError.unauthorized
        let authSocket = EventsSocket(client: authHelper, pollInterval: .milliseconds(20))
        authSocket.start()
        for _ in 0..<200 where authSocket.mode != .disconnected {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(authSocket.mode == .disconnected)
        #expect(authHelper.groupsFetchCount == 0)
        authSocket.stop()
    }

    @MainActor
    @Test func eventsSocketStopsPollingOn401And403AndRestartsWithCallbacks() async {
        let group = GroupSummary(
            id: "grp-4a2b",
            project: "/work/harbor-api",
            title: "Search rewrite",
            target: "main",
            state: "working",
            line: "2 working"
        )

        // 401 during polling stops further fetches and start() resumes with callbacks intact.
        let pollAuthHelper = FakeEventsHelper()
        pollAuthHelper.transportError = APIError.serverError(statusCode: 404, message: "Not found")
        pollAuthHelper.groupsError = APIError.unauthorized
        let pollAuthSocket = EventsSocket(client: pollAuthHelper, pollInterval: .milliseconds(15))
        var received: [GroupSummary] = []
        pollAuthSocket.onGroupUpdated = { received.append($0) }

        pollAuthSocket.start()
        for _ in 0..<200 where pollAuthSocket.mode != .disconnected || pollAuthHelper.groupsFetchCount == 0 {
            try? await Task.sleep(for: .milliseconds(5))
        }
        let fetchesAtAuthStop = pollAuthHelper.groupsFetchCount
        #expect(pollAuthSocket.mode == .disconnected)
        #expect(fetchesAtAuthStop >= 1)
        try? await Task.sleep(for: .milliseconds(70))
        #expect(pollAuthHelper.groupsFetchCount == fetchesAtAuthStop)

        pollAuthHelper.groupsError = nil
        pollAuthHelper.groups = [group]
        pollAuthSocket.start()
        for _ in 0..<200 where pollAuthSocket.mode != .polling || received.isEmpty {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(pollAuthSocket.mode == .polling)
        #expect(received.map(\.id) == ["grp-4a2b"])

        // stop() preserves callbacks so a later start() keeps delivering updates.
        received.removeAll()
        pollAuthSocket.stop()
        pollAuthSocket.seed(groups: [])
        pollAuthSocket.start()
        for _ in 0..<200 where pollAuthSocket.mode != .polling || received.isEmpty {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(received.map(\.id) == ["grp-4a2b"])
        pollAuthSocket.stop()

        // 403 on fetchRace stops polling as well.
        let raceAuthHelper = FakeEventsHelper()
        raceAuthHelper.transportError = APIError.serverError(statusCode: 404, message: "Not found")
        raceAuthHelper.groups = [group]
        raceAuthHelper.raceError = APIError.forbidden("No")
        let raceAuthSocket = EventsSocket(client: raceAuthHelper, pollInterval: .milliseconds(15))
        raceAuthSocket.openRaceID = "race-1"
        raceAuthSocket.start()
        for _ in 0..<200 where raceAuthSocket.mode != .disconnected || raceAuthHelper.groupsFetchCount == 0 {
            try? await Task.sleep(for: .milliseconds(5))
        }
        let raceStopCount = raceAuthHelper.groupsFetchCount
        #expect(raceAuthSocket.mode == .disconnected)
        try? await Task.sleep(for: .milliseconds(70))
        #expect(raceAuthHelper.groupsFetchCount == raceStopCount)

        // Restarting after 404 everywhere resets isUnsupported and keeps callbacks.
        let retryHelper = FakeEventsHelper()
        retryHelper.transportError = APIError.serverError(statusCode: 404, message: "Not found")
        retryHelper.groupsError = APIError.serverError(statusCode: 404, message: "Not found")
        let retrySocket = EventsSocket(client: retryHelper, pollInterval: .milliseconds(15))
        var retryReceived: [GroupSummary] = []
        retrySocket.onGroupUpdated = { retryReceived.append($0) }
        retrySocket.start()
        for _ in 0..<200 where !retrySocket.isUnsupported {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(retrySocket.isUnsupported)
        #expect(retrySocket.mode == .disconnected)

        retryHelper.groupsError = nil
        retryHelper.groups = [group]
        retrySocket.start()
        for _ in 0..<200 where retrySocket.mode != .polling || retryReceived.isEmpty {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(!retrySocket.isUnsupported)
        #expect(retryReceived.map(\.id) == ["grp-4a2b"])
        retrySocket.stop()

        // Transient transport errors schedule reconnect instead of pinning to polling.
        let transientHelper = FakeEventsHelper()
        transientHelper.transportError = APIError.networkError("offline")
        let transientSocket = EventsSocket(client: transientHelper, pollInterval: .milliseconds(15))
        transientSocket.start()
        try? await Task.sleep(for: .milliseconds(60))
        #expect(transientSocket.mode == .connecting)
        #expect(transientHelper.groupsFetchCount == 0)
        transientSocket.stop()
    }
}

// MARK: - Test doubles

private struct RecordedRequest: Sendable {
    let method: String
    let path: String
    let body: Data

    var jsonBody: [String: Any]? {
        guard !body.isEmpty else { return nil }
        return try? JSONSerialization.jsonObject(with: body) as? [String: Any]
    }
}

private final class RequestLog: @unchecked Sendable {
    private let lock = NSLock()
    private var requests: [RecordedRequest] = []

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
            requests.append(RecordedRequest(
                method: request.httpMethod ?? "GET",
                path: request.url?.path ?? "",
                body: body
            ))
        }
    }

    func snapshot() -> [RecordedRequest] {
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

private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var value = 0

    func next() -> Int {
        lock.withLock {
            value += 1
            return value
        }
    }
}

private final class Gate: @unchecked Sendable {
    private let condition = NSCondition()
    private var opened = false

    var isOpened: Bool {
        condition.lock()
        defer { condition.unlock() }
        return opened
    }

    func open() {
        condition.lock()
        opened = true
        condition.broadcast()
        condition.unlock()
    }

    func wait(timeout: TimeInterval) {
        let deadline = Date().addingTimeInterval(timeout)
        condition.lock()
        defer { condition.unlock() }
        while !opened && deadline.timeIntervalSinceNow > 0 {
            _ = condition.wait(until: deadline)
        }
    }
}

private final class StubURLProtocol: URLProtocol {
    typealias Handler = @Sendable (URLRequest) -> (Int, Data)

    private static let lock = NSLock()
    private static var handlers: [Int: (Handler, RequestLog)] = [:]

    static func register(port: Int, log: RequestLog, handler: @escaping Handler) {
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

private func makeClient(port: Int, handler: @escaping StubURLProtocol.Handler) -> (APIClient, RequestLog) {
    let log = RequestLog()
    StubURLProtocol.register(port: port, log: log, handler: handler)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [StubURLProtocol.self]
    let client = APIClient(
        config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"),
        urlSessionConfiguration: config
    )
    return (client, log)
}

private final class FakeEventsHelper: EventsHelper, @unchecked Sendable {
    var transportError: Error?
    var groupsError: Error?
    var raceError: Error?
    var groups: [GroupSummary] = []
    var races: [String: RaceComparison] = [:]
    private(set) var groupsFetchCount = 0

    func fetchGroups() async throws -> [GroupSummary] {
        groupsFetchCount += 1
        if let groupsError { throw groupsError }
        return groups
    }

    func fetchRace(id: String) async throws -> RaceComparison {
        if let raceError { throw raceError }
        guard let race = races[id] else { throw APIError.serverError(statusCode: 404, message: "Missing") }
        return race
    }

    func sessionFailoverRoutes(preferStandardOrder: Bool) async -> [ActiveRoute] { [.lan] }

    func prepareTransport(for route: ActiveRoute, path: String, timeout: TimeInterval) async throws -> SessionTransportTarget? {
        if let transportError { throw transportError }
        return nil
    }
}
