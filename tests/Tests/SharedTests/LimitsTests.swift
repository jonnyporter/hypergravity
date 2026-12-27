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
                ["do": "clean_switch", "title": "Clean handover", "agent": "codex"],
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
                "line": "Suggesting Qwen3 14B for small fixes while Claude Code catches up",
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
        let expired = WorkerEntry(id: "c", name: "Claude", outlook: WorkerOutlook(seenAt: 1))
        #expect(expired.usageLines(now: now) == ["Week: limit reset, not checked yet"])
        let lines = claude.usageLines(now: now)
        #expect(lines.count == 2)
        #expect(lines.last?.hasPrefix("5 hours: 92% used, resets ") == true)
        #expect(lines.first?.hasPrefix("Week: 60% used, resets ") == true)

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
                ["do": "clean_switch", "title": "Clean handover", "agent": "codex"],
            ],
        ])
        let limitRow = try #require(WorkRow(limitWithClean, now: .init(run: Made.ending())))
        #expect(limitRow.filled?.action == .switch)
        #expect(limitRow.also.compactMap(\.action) == [.wait, .cleanSwitch])
    }

    @Test func hookAnswersWithoutAnOpenChatPinTheReviewedFile() async throws {
        let port = 19489
        let (client, log) = makeClient(port: port) { request in
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            return (200, Data(#"{"state":"working","why":"writing","line":"Working"}"#.utf8))
        }
        defer { StubURLProtocol.unregister(port: port) }
        let hook = ApprovalRequest(id: "a7", sessionID: "s1", toolCallID: "t7", toolName: "git_hook",
                                   summary: "Review", argumentsJSON: "{}", hookName: "pre-commit", hookSHA256: "abc")
        try await client.submitDecision(.approve, for: hook)
        try await client.submitDecision(.approveHook, for: hook)
        try await client.submitDecision(.reject, for: hook)
        let requests = log.snapshot().filter { $0.method == "POST" }
        #expect(requests.compactMap { $0.jsonBody?["do"] as? String } == ["allow", "always_allow", "refuse"])
        for request in requests {
            #expect(request.path == "/api/sessions/s1/do")
            #expect(request.jsonBody?["hook_sha256"] as? String == "abc")
            #expect(request.jsonBody?["asks"] as? String == "a7")
        }
    }

    @Test func diskNoticeClearsOnlyAfterTheSessionListRecovers() async throws {
        let port = 19490
        let (client, _) = makeClient(port: port) { request in
            switch request.url?.path {
            case "/health":
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            case "/api/sessions":
                return (200, Data(#"{"sessions":[]}"#.utf8))
            default:
                return (507, Data(#"{"detail":"Only 42 MB free."}"#.utf8))
            }
        }
        defer { StubURLProtocol.unregister(port: port) }
        for _ in 0..<2 {
            do {
                _ = try await client.fetchWorkers()
                Issue.record("Unexpected success")
            } catch let error as APIError {
                #expect(error.statusCode == 507)
            }
        }
        #expect(await client.diskLine == "Only 42 MB free.")
        let _: HealthResponse = try await client.send(method: "GET", path: "/health")
        #expect(await client.diskLine == "Only 42 MB free.")
        _ = try await client.fetchSessions()
        #expect(await client.diskLine == nil)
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

    @Test func outboxDoesNotFollowAnotherMacDuringRouteSelection() async throws {
        let entered = Gate(), release = Gate()
        let (client, _) = makeClient(port: 19427) { _ in
            entered.open()
            release.wait(timeout: 5)
            return (503, Data())
        }
        let log = RequestLog()
        StubURLProtocol.register(port: 19428, log: log) { _ in
            (200, Data(#"{"status":"ok","app":"Hypergravity","server_id":"B","hostname":"B","version":"1"}"#.utf8))
        }
        defer {
            release.open()
            StubURLProtocol.unregister(port: 19427)
            StubURLProtocol.unregister(port: 19428)
        }
        let first = "http://127.0.0.1:19427"
        await client.updateConfig(.init(macName: "A", lanURL: first, tailscaleURL: first, token: "a", serverID: "A"))
        let body = WaitingMessage.Request(id: UUID().uuidString, serverID: "A", stamp: "one",
                                          lastID: nil, afterID: nil, writtenAt: 1, content: "For A only")
        let sending = Task { try? await client.deliver(sessionID: "s", request: body) }
        for _ in 0..<500 where !entered.isOpened { try await Task.sleep(for: .milliseconds(5)) }
        #expect(entered.isOpened)
        await client.updateConfig(.init(macName: "B", lanURL: "http://127.0.0.1:19428", token: "b", serverID: "B"))
        release.open()
        _ = await sending.value
        #expect(log.snapshot().allSatisfy { $0.method == "GET" })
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
        for _ in 0..<5_000 where !entered.isOpened {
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

    @MainActor
    @Test func sessionChangeSubscriptionEndsWithTheSocket() {
        let socket = EventsSocket(client: FakeEventsHelper())
        var changes = 0
        socket.onSessionsChanged = { changes += 1 }
        socket.handleEventData(Data(#"{"type":"pong"}"#.utf8))
        #expect(!socket.watchesSessions)
        socket.handleEventData(Data(#"{"type":"sessions_changed"}"#.utf8))
        #expect(socket.watchesSessions)
        #expect(changes == 1)
        socket.stop()
        #expect(!socket.watchesSessions)
        #expect(changes == 2)
        socket.clearCallbacks()
        #expect(socket.onSessionsChanged == nil)
    }

    @MainActor
    @Test func progressReadersResumeTogetherAndCanLeaveWhilePaused() async {
        let readers = ProgressReaders()
        readers.paused = true
        var reads = 0
        let first = Task { await readers.wait(); reads += 1 }
        let second = Task { await readers.wait(); reads += 1 }
        let third = Task { await readers.wait() }
        await Task.yield()
        third.cancel()
        await third.value
        #expect(reads == 0)
        readers.paused = false
        await first.value
        await second.value
        #expect(reads == 2)
        let waiting = Task { await waitForCancellation() }
        waiting.cancel()
        await waiting.value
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
        for _ in 0..<5_000 where socket.mode != .polling || socket.groups.isEmpty || socket.races.isEmpty {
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
        for _ in 0..<5_000 where !oldSocket.isUnsupported {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(oldSocket.isUnsupported)
        #expect(oldSocket.mode == .disconnected)
        oldSocket.stop()

        let authHelper = FakeEventsHelper()
        authHelper.transportError = APIError.unauthorized
        let authSocket = EventsSocket(client: authHelper, pollInterval: .milliseconds(20))
        authSocket.start()
        for _ in 0..<5_000 where authSocket.mode != .disconnected {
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
        for _ in 0..<5_000 where pollAuthSocket.mode != .disconnected || pollAuthHelper.groupsFetchCount == 0 {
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
        for _ in 0..<5_000 where pollAuthSocket.mode != .polling || received.isEmpty {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(pollAuthSocket.mode == .polling)
        #expect(received.map(\.id) == ["grp-4a2b"])

        // stop() preserves callbacks so a later start() keeps delivering updates.
        received.removeAll()
        pollAuthSocket.stop()
        pollAuthSocket.seed(groups: [])
        pollAuthSocket.start()
        for _ in 0..<5_000 where pollAuthSocket.mode != .polling || received.isEmpty {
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
        for _ in 0..<5_000 where raceAuthSocket.mode != .disconnected || raceAuthHelper.groupsFetchCount == 0 {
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
        for _ in 0..<5_000 where !retrySocket.isUnsupported {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(retrySocket.isUnsupported)
        #expect(retrySocket.mode == .disconnected)

        retryHelper.groupsError = nil
        retryHelper.groups = [group]
        retrySocket.start()
        for _ in 0..<5_000 where retrySocket.mode != .polling || retryReceived.isEmpty {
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

    // MARK: - iPhone UI state helpers

    @Test func workersScreenStateHandlesUnsupportedAndAdvice() {
        #expect(WorkersScreenState.displayMode(isSupported: nil, hasAgents: false) == .checking)
        #expect(WorkersScreenState.displayMode(isSupported: nil, hasAgents: true) == .agentsOnly)
        #expect(WorkersScreenState.displayMode(isSupported: false, hasAgents: false) == .agentsOnly)
        #expect(WorkersScreenState.displayMode(isSupported: true, hasAgents: true) == .limits)
        #expect(WorkersScreenState.showsUsageSection(support: nil, isLoading: true))
        #expect(!WorkersScreenState.showsUsageSection(support: nil, isLoading: false))
        #expect(!WorkersScreenState.showsUsageSection(support: false, isLoading: true))
        #expect(WorkersScreenState.showsUsageSection(support: true, isLoading: false))

        #expect(WorkersScreenState.costSectionState(isLoading: true, agents: []) == .loading)
        let emptyAgent = WorkerEntry(id: "claude", name: "Claude Code")
        #expect(WorkersScreenState.costSectionState(isLoading: false, agents: [emptyAgent]) == .empty)
        let usedAgent = WorkerEntry(
            id: "codex",
            name: "Codex",
            cost: WorkerCost(tokensIn: 1000, estimatedUSD: 0.25)
        )
        #expect(WorkersScreenState.costSectionState(isLoading: false, agents: [emptyAgent, usedAgent]) == .rows)

        let localAgent = WorkerEntry(id: Worker.local, name: "Your Mac")
        let advice = WorkerAdvice(worker: Worker.local, because: "saving", plan: "claude", line: "Small fixes suggest Qwen3 14B")
        #expect(WorkersScreenState.adviceLine(for: emptyAgent, advice: advice, suggestLocalWhenLow: true) == "Small fixes suggest Qwen3 14B")
        #expect(WorkersScreenState.adviceLine(for: usedAgent, advice: advice, suggestLocalWhenLow: true) == nil)
        #expect(WorkersScreenState.adviceLine(for: emptyAgent, advice: advice, suggestLocalWhenLow: false) == nil)
        let planlessAdvice = WorkerAdvice(worker: Worker.local, because: "saving", line: "Use local model")
        #expect(WorkersScreenState.adviceLine(for: localAgent, advice: planlessAdvice, suggestLocalWhenLow: true) == "Use local model")
        #expect(WorkersScreenState.adviceLine(for: emptyAgent, advice: planlessAdvice, suggestLocalWhenLow: true) == nil)
    }

    @Test func automaticHandOverExplainsTheLimitWithoutReusingAnotherTurn() {
        var message = ChatMessage(id: "m", sessionID: "s", role: .user, content: "brief")
        message.asked = Asked(step: Asked.handOver, auto: true)
        var handover = Work.Handover(fromAgent: "claude", toAgent: "codex", auto: true)
        let line = HandOverTranscriptLine.line(for: message, handover: handover, isLatestHandOver: true, agents: [])
        #expect(line == "Claude Code limit reached. Handed over to Codex, kept agreed goal")
        #expect(HandOverTranscriptLine.line(for: message, handover: nil, isLatestHandOver: false, agents: []) == Copy.Asked.afterLimit)
        handover.auto = false
        #expect(HandOverTranscriptLine.line(for: message, handover: handover, isLatestHandOver: true, agents: []) == Copy.Asked.afterLimit)
    }

    @Test func handOverTranscriptLineSelectsLatestMatchingDetails() throws {
        var first = ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "first brief")
        first.asked = Asked(step: Asked.handOver, clean: false)
        var second = ChatMessage(id: "m2", sessionID: "s1", role: .user, content: "second brief")
        second.asked = Asked(step: Asked.handOver, clean: false)
        var cleanMsg = ChatMessage(id: "m3", sessionID: "s1", role: .user, content: "clean brief")
        cleanMsg.asked = Asked(step: Asked.handOver, clean: true)
        let plain = ChatMessage(id: "m4", sessionID: "s1", role: .user, content: "Hello")

        let agents = [AgentInfo(id: "codex", name: "Codex")]
        let handover = Work.Handover(fromAgent: "claude", toAgent: "codex", step: "step 4 of 6", keptAttempts: 3, clean: false)

        #expect(HandOverTranscriptLine.latestHandOverMessageID(in: [first, second, plain]) == "m2")
        #expect(HandOverTranscriptLine.line(for: first, handover: handover, isLatestHandOver: false, agents: agents, device: .phone) == Copy.Asked.handOver)
        #expect(HandOverTranscriptLine.line(for: second, handover: handover, isLatestHandOver: true, agents: agents, device: .phone) == "Handed over to Codex at step 4 of 6, kept goal and 3 failed attempts")
        #expect(HandOverTranscriptLine.line(for: cleanMsg, handover: handover, isLatestHandOver: true, agents: agents, device: .phone) == Copy.Asked.handOverClean)
        #expect(!HandOverTranscriptLine.shouldShowStandaloneBanner(messages: [first, second], handover: handover))
        #expect(HandOverTranscriptLine.shouldShowStandaloneBanner(messages: [plain], handover: handover))

        let localHandover = Work.Handover(fromAgent: "claude", toAgent: Worker.local, clean: true)
        #expect(HandOverTranscriptLine.bannerLine(handover: localHandover, agents: agents, device: .phone) == "Started clean with Your Mac, kept agreed goal")
        let emptyTarget = Work.Handover(fromAgent: "claude", toAgent: "")
        #expect(HandOverTranscriptLine.bannerLine(handover: emptyTarget, agents: agents, device: .phone) == Copy.Asked.handOver)

        let dualOfferWork = try Made.work("ready", "checked", "Ready", [
            "handover": ["from_agent": "claude", "to_agent": "codex", "step": "step 2 of 6", "clean": false],
            "next": ["do": "switch", "agent": "codex", "title": "Hand over"],
            "also": [["do": "clean_switch", "agent": Worker.local, "title": "Clean handover"]],
        ])
        #expect(HandOverTranscriptLine.activeTargetAgentID(running: .cleanSwitch, work: dualOfferWork) == Worker.local)
        #expect(HandOverTranscriptLine.activeTargetAgentID(running: .switch, work: dualOfferWork) == "codex")
        #expect(HandOverTranscriptLine.activeStep(running: .cleanSwitch, work: dualOfferWork) == nil)
        #expect(HandOverTranscriptLine.activeStep(running: .switch, work: dualOfferWork) == nil)
    }

    @Test func workersGroupEntriesExpandsAllFoldedDoneRowsAndUsesLiveSummary() throws {
        func donePart(_ id: String, num: Int) throws -> SessionSummary {
            let work = try Made.work("done", "in_main", "Part \(num)", [
                "group": ["id": "grp-done", "title": "Cleanup", "part": num, "of": 2],
            ])
            return try Made.session(id, work: work, updated: "2026-12-25T12:0\(num):00Z")
        }
        let sessions = [
            try donePart("g1", num: 1),
            try donePart("g2", num: 2),
            try Made.session("s1", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:11:00Z"),
            try Made.session("s2", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:12:00Z"),
            try Made.session("s3", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:13:00Z"),
            try Made.session("s4", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:14:00Z"),
            try Made.session("s5", work: Made.work("done", "in_main", "In main"), updated: "2026-12-25T12:15:00Z"),
        ]
        let grouped = SessionGroups(sessions)
        let doneGroup = try #require(grouped.visibleGroups.first { $0.kind == .state(.done) })
        let collapsed = WorkersGroupEntries.entries(in: doneGroup, from: grouped, showsAll: false)
        let expanded = WorkersGroupEntries.entries(in: doneGroup, from: grouped, showsAll: true)
        #expect(collapsed.count == 5)
        #expect(expanded.count == 6)

        let roof = try #require(grouped.planRoof(id: "grp-done"))
        let live = GroupSummary(id: "grp-done", state: "done", line: "2 done, merged")
        #expect(WorkersGroupEntries.planRowSubtitle(roof: roof, liveGroup: live) == "2 done, merged")
        #expect(WorkersGroupEntries.planRowSubtitle(roof: roof, liveGroup: GroupSummary(id: "other", line: "Ignored")) == roof.summary)
        #expect(Copy.Workers.planTitle("Cleanup", parts: 1) == "Cleanup")
        #expect(Copy.Workers.planTitle("Cleanup", parts: 4) == "Cleanup (4 parts)")
    }

    @Test func raceGroupAndNavActionDecisionsGuardOfflineAndUnsupported() throws {
        let undecided = RaceComparison(
            id: "r1",
            recommendedSessionID: "s-codex",
            entries: [
                .init(sessionID: "s-claude", agentID: "claude", checksPassed: 32, checksFailed: 2),
                .init(sessionID: "s-codex", agentID: "codex", checksPassed: 34, checksFailed: 0),
            ]
        )
        #expect(RaceViewState.primaryKeepEntry(in: undecided)?.sessionID == "s-codex")
        #expect(RaceViewState.secondaryKeepEntries(in: undecided).map(\.sessionID) == ["s-claude"])
        #expect(RaceViewState.removableLoser(in: undecided) == nil)
        #expect(!RaceViewState.shouldStackColumns(entryCount: 2, isAccessibilitySize: false))
        #expect(RaceViewState.shouldStackColumns(entryCount: 2, isAccessibilitySize: true))
        #expect(RaceViewState.shouldStackColumns(entryCount: 3, isAccessibilitySize: false))

        var decided = undecided
        decided.keptSessionID = "s-codex"
        #expect(RaceViewState.primaryKeepEntry(in: decided) == nil)
        #expect(RaceViewState.removableLoser(in: decided)?.sessionID == "s-claude")
        decided.entries[0].copyRemoved = true
        #expect(RaceViewState.removableLoser(in: decided) == nil)

        #expect(RaceViewState.startValidationError(isGitRepo: true, isSupported: false, prompt: "Fix", firstAgentID: "codex", secondAgentID: "claude") == Copy.Workers.racesUnavailable)
        #expect(RaceViewState.startValidationError(isGitRepo: false, isSupported: true, prompt: "Fix", firstAgentID: "codex", secondAgentID: "claude") == Copy.Workers.raceNeedsGit)
        #expect(RaceViewState.startValidationError(isGitRepo: true, isSupported: true, prompt: "Fix", firstAgentID: "codex", secondAgentID: "codex") == Copy.Workers.raceNeedTwoAgents)
        #expect(RaceViewState.startValidationError(isGitRepo: true, isSupported: true, prompt: "   ", firstAgentID: "codex", secondAgentID: "claude") == Copy.Workers.racePromptRequired)
        #expect(RaceViewState.startValidationError(isGitRepo: true, isSupported: true, prompt: "Fix", firstAgentID: "codex", secondAgentID: "claude") == nil)
        #expect(RaceViewState.startValidationError(
            isGitRepo: true,
            isSupported: true,
            prompt: "Fix",
            firstAgentID: "claude",
            secondAgentID: "codex",
            availableAgentIDs: ["codex", "antigravity"]
        ) == Copy.Workers.raceNeedTwoAgents)
        #expect(RaceViewState.startValidationError(
            isGitRepo: true,
            isSupported: true,
            prompt: "Fix",
            firstAgentID: "codex",
            secondAgentID: "antigravity",
            availableAgentIDs: ["codex", "antigravity"]
        ) == nil)
        let reseeded = RaceViewState.reconciledSelection(
            first: "claude",
            second: "codex",
            defaultAgentID: "claude",
            availableIDs: ["codex", "antigravity"]
        )
        #expect(reseeded.first == "codex")
        #expect(reseeded.second == "antigravity")
        let keptValid = RaceViewState.reconciledSelection(
            first: "antigravity",
            second: "codex",
            defaultAgentID: "claude",
            availableIDs: ["codex", "antigravity"]
        )
        #expect(keptValid.first == "antigravity")
        #expect(keptValid.second == "codex")
        let displayAgents = [AgentInfo(id: "codex", name: "Codex")]
        #expect(RaceViewState.displayName(for: Worker.local, in: displayAgents, device: .phone) == "Your Mac")
        #expect(RaceViewState.displayName(for: Worker.local, in: displayAgents, device: .mac) == "This Mac")
        #expect(RaceViewState.displayName(for: "codex", in: displayAgents, device: .phone) == "Codex")

        let draft = GroupSummary(id: "g1", state: "draft", parts: [.init(id: "p1", title: "Parse"), .init(id: "p2", title: "Wire", after: ["p1"])])
        #expect(GroupViewState.isDraft(draft))
        #expect(GroupViewState.canStart(draft, isConnected: true))
        #expect(!GroupViewState.canStart(draft, isConnected: false))
        #expect(!GroupViewState.canMerge(draft, isConnected: true))
        #expect(GroupViewState.dependencyTitles(for: draft.parts[1], in: draft.parts) == ["Parse"])

        let ready = GroupSummary(id: "g1", state: "ready", parts: draft.parts)
        #expect(GroupViewState.canMerge(ready, isConnected: true))
        #expect(!GroupViewState.canMerge(ready, isConnected: false))
        let landed = GroupSummary(id: "g1", state: "landed", parts: draft.parts)
        #expect(!GroupViewState.canMerge(landed, isConnected: true))

        #expect(!GroupViewState.canSplitPlan(isWorkersSupported: false, hasGroup: false, planStepCount: 3, isGitRepo: true))
        #expect(!GroupViewState.canSplitPlan(isWorkersSupported: true, hasGroup: true, planStepCount: 3, isGitRepo: true))
        #expect(!GroupViewState.canSplitPlan(isWorkersSupported: true, hasGroup: false, planStepCount: 1, isGitRepo: true))
        #expect(!GroupViewState.canSplitPlan(isWorkersSupported: true, hasGroup: false, planStepCount: 3, isGitRepo: nil))
        #expect(!GroupViewState.canSplitPlan(isWorkersSupported: true, hasGroup: false, planStepCount: 3, isGitRepo: false))
        #expect(GroupViewState.canSplitPlan(isWorkersSupported: true, hasGroup: false, planStepCount: 3, isGitRepo: true))
        #expect(GroupViewState.inferredIsGitRepo(changesIsGitRepo: false, isInCopy: true, hasMain: true) == false)
        #expect(GroupViewState.inferredIsGitRepo(changesIsGitRepo: true, isInCopy: false, hasMain: false) == true)
        #expect(GroupViewState.inferredIsGitRepo(changesIsGitRepo: nil, isInCopy: true, hasMain: false) == true)
        #expect(GroupViewState.inferredIsGitRepo(changesIsGitRepo: nil, isInCopy: false, hasMain: true) == true)
        #expect(GroupViewState.inferredIsGitRepo(changesIsGitRepo: nil, isInCopy: false, hasMain: false) == nil)

        let workWithLinks = try Made.work("ready", "checked", "Ready", [
            "race": ["id": "race-9f1c"],
            "group": ["id": "grp-4a2b", "title": "Search", "part": 1, "of": 2],
        ])
        #expect(WorkersNavAction.route(for: .keepRace, work: workWithLinks) == .race("race-9f1c"))
        #expect(WorkersNavAction.route(for: .removeLoser, work: workWithLinks) == .race("race-9f1c"))
        #expect(WorkersNavAction.route(for: .startGroup, work: workWithLinks) == .group("grp-4a2b"))
        #expect(WorkersNavAction.route(for: .landGroup, work: workWithLinks) == .group("grp-4a2b"))
        #expect(WorkersNavAction.route(for: .splitPlan, work: workWithLinks) == .splitPlan)
        #expect(WorkersNavAction.route(for: .cleanSwitch, work: workWithLinks) == nil)
        #expect(WorkersNavAction.route(for: .keepRace, work: nil) == nil)
        #expect(WorkersNavAction.takePlan(for: .keepRace, work: nil) == .blocked)
        #expect(WorkersNavAction.takePlan(for: .removeLoser, work: nil) == .blocked)
        #expect(WorkersNavAction.takePlan(for: .startGroup, work: nil) == .blocked)
        #expect(WorkersNavAction.takePlan(for: .landGroup, work: nil) == .blocked)
        #expect(WorkersNavAction.takePlan(for: .keepRace, work: workWithLinks) == .open(.race("race-9f1c")))
        #expect(WorkersNavAction.takePlan(for: .splitPlan, work: nil) == .open(.splitPlan))
        #expect(WorkersNavAction.takePlan(for: .cleanSwitch, work: workWithLinks) == .passthrough)

        #expect(Copy.Workers.partProgress(2, of: 4) == "Part 2 of 4")
        #expect(Copy.Workers.partProgress(0, of: 4) == "")
        #expect(Copy.Workers.groupWaitsFor("Parse input") == "Waiting for Parse input")
        #expect(Copy.Workers.stageLabel("done") == "Done")
        #expect(Copy.Workers.stageLabel("merged") == "Merged")
        #expect(Copy.Workers.stageLabel("landed") == "In main")
        #expect(Copy.Workers.raceBadge(recommended: true, kept: false) == Copy.Workers.recommended)
        #expect(Copy.Workers.raceBadge(recommended: true, kept: true) == Copy.Workers.kept)
        #expect(Copy.Workers.raceBadge(recommended: false, kept: false) == nil)
    }

    @Test func partialSocketUpdatesPreserveInitialLoadsAndMutationReplies() {
        let partialRace = RaceComparison(
            id: "r1",
            project: "/work/harbor-api",
            keptSessionID: "s-codex",
            recommendedSessionID: "s-codex"
        )
        let raceDuringLoad = RaceViewState.applySocketUpdate(
            partialRace,
            current: nil,
            isLoading: true,
            isBusy: false,
            isUnsupported: false,
            hasProblem: false
        )
        #expect(raceDuringLoad.race == nil)
        #expect(!raceDuringLoad.shouldReload)
        #expect(!raceDuringLoad.cancelsInFlightLoad)

        let fullRace = RaceComparison(
            id: "r1",
            project: "/work/harbor-api",
            baseCommit: "abc",
            keptSessionID: nil,
            recommendedSessionID: "s-codex",
            whyRecommended: "Passed all checks.",
            entries: [
                .init(sessionID: "s-codex", agentID: "codex", checksPassed: 34),
                .init(sessionID: "s-claude", agentID: "claude", checksPassed: 32, checksFailed: 2),
            ]
        )
        let loadedRace = RaceViewState.resolveReply(fullRace, live: partialRace)
        #expect(loadedRace.race.entries.count == 2)
        #expect(loadedRace.race.keptSessionID == "s-codex")
        #expect(loadedRace.race.whyRecommended == "Passed all checks.")
        #expect(loadedRace.shouldReload)

        var removedRace = fullRace
        removedRace.keptSessionID = "s-codex"
        removedRace.entries[1].copyRemoved = true
        let raceDuringRemove = RaceViewState.applySocketUpdate(
            partialRace,
            current: RaceComparison(
                id: "r1",
                project: "/work/harbor-api",
                keptSessionID: "s-codex",
                recommendedSessionID: "s-codex",
                entries: fullRace.entries
            ),
            isLoading: false,
            isBusy: true,
            isUnsupported: false,
            hasProblem: false
        )
        #expect(!raceDuringRemove.cancelsInFlightLoad)
        #expect(!raceDuringRemove.shouldReload)
        let afterRemove = RaceViewState.resolveReply(removedRace, live: partialRace)
        #expect(afterRemove.race.entries[1].copyRemoved)
        #expect(!afterRemove.shouldReload)
        let sparseRaceEvent = RaceComparison(id: "r1", project: "/work/harbor-api")
        let afterSparse = RaceViewState.resolveReply(removedRace, live: sparseRaceEvent)
        #expect(afterSparse.race.keptSessionID == "s-codex")
        #expect(!afterSparse.shouldReload)

        let partialGroup = GroupSummary(
            id: "g1",
            project: "",
            title: "",
            target: "",
            state: "ready",
            line: "2 merged"
        )
        let groupDuringLoad = GroupViewState.applySocketUpdate(
            partialGroup,
            current: nil,
            isLoading: true,
            isBusy: false,
            isUnsupported: false,
            hasProblem: false
        )
        #expect(groupDuringLoad.group == nil)
        #expect(!groupDuringLoad.shouldReload)
        #expect(!groupDuringLoad.cancelsInFlightLoad)

        let fullGroup = GroupSummary(
            id: "g1",
            project: "/work/harbor-api",
            title: "Search rewrite",
            target: "trunk",
            integrationBranch: "hyg/group-g1",
            state: "working",
            line: "1 working, 1 merged",
            parts: [
                .init(id: "p1", sessionID: "s1", title: "Parse", stage: "merged"),
                .init(id: "p2", sessionID: "s2", title: "Wire", stage: "working"),
            ]
        )
        let loadedGroup = GroupViewState.resolveReply(fullGroup, live: partialGroup)
        #expect(loadedGroup.group.title == "Search rewrite")
        #expect(loadedGroup.group.displayTarget == "trunk")
        #expect(loadedGroup.group.parts.count == 2)
        #expect(loadedGroup.group.state == "ready")
        #expect(loadedGroup.group.line == "2 merged")
        #expect(loadedGroup.shouldReload)

        let landedGroup = GroupSummary(
            id: "g1",
            project: "/work/harbor-api",
            title: "Search rewrite",
            target: "main",
            integrationBranch: "hyg/group-g1",
            state: "landed",
            line: "Merged",
            parts: [
                .init(id: "p1", sessionID: "s1", title: "Parse", stage: "landed"),
                .init(id: "p2", sessionID: "s2", title: "Wire", stage: "landed"),
            ]
        )
        let staleLanding = GroupSummary(id: "g1", state: "landing", line: "Merging")
        let afterLand = GroupViewState.resolveReply(landedGroup, live: staleLanding)
        #expect(afterLand.group.state == "landed")
        #expect(afterLand.group.line == "Merged")
        #expect(afterLand.group.parts.allSatisfy { $0.stage == "landed" })
        #expect(!afterLand.shouldReload)

        let staleDraft = GroupSummary(id: "g1", state: "draft", line: "2 parts")
        let afterStart = GroupViewState.resolveReply(fullGroup, live: staleDraft)
        #expect(afterStart.group.state == "working")
        #expect(afterStart.group.parts.allSatisfy { $0.sessionID != nil })
        #expect(!afterStart.shouldReload)
    }

    @Test func groupCanMergeAllowsRetryingFailedWhenAllPartsMerged() {
        let mergedParts = [
            GroupSummary.Part(id: "p1", sessionID: "s1", title: "Parse", stage: "merged"),
            GroupSummary.Part(id: "p2", sessionID: "s2", title: "Wire", stage: "merged"),
        ]
        let failedAllMerged = GroupSummary(id: "g1", state: "failed", parts: mergedParts)
        #expect(GroupViewState.canMerge(failedAllMerged, isConnected: true))
        #expect(!GroupViewState.canMerge(failedAllMerged, isConnected: false))

        let failedIncomplete = GroupSummary(
            id: "g1",
            state: "failed",
            parts: [mergedParts[0], .init(id: "p2", sessionID: "s2", title: "Wire", stage: "failed")]
        )
        #expect(!GroupViewState.canMerge(failedIncomplete, isConnected: true))
        #expect(!GroupViewState.canMerge(GroupSummary(id: "g1", state: "failed", parts: []), isConnected: true))
    }

    @Test func workersRefreshAndDoneCountReflectActualState() throws {
        let checking = AgentInfo(id: "claude", name: "Claude Code", state: .checking)
        let ready = AgentInfo(id: "claude", name: "Claude Code", state: .ready)
        let readyWithUsage = AgentInfo(
            id: "claude",
            name: "Claude Code",
            state: .ready,
            usage: [.init(name: "5 hours", used: 0.4, resetsAt: nil)]
        )
        #expect(WorkersScreenState.shouldRefreshWorkers(previousAgents: [checking], updatedAgents: [ready]))
        #expect(WorkersScreenState.shouldRefreshWorkers(previousAgents: [ready], updatedAgents: [readyWithUsage]))
        #expect(!WorkersScreenState.shouldRefreshWorkers(previousAgents: [ready], updatedAgents: [ready]))
        #expect(!WorkersScreenState.shouldRefreshWorkers(previousAgents: [], updatedAgents: [ready]))
        #expect(WorkersScreenState.shouldRefreshWorkers(
            previousAgents: [],
            updatedAgents: [ready],
            workersAgents: [WorkerEntry(id: "claude", name: "Claude Code", state: .checking)]
        ))

        func part(_ id: String, state: String, num: Int) throws -> SessionSummary {
            let work = try Made.work(state, state == "done" ? "in_main" : "writing", "Part \(num)", [
                "group": ["id": "grp-mixed", "title": "Mixed", "part": num, "of": 2],
            ])
            return try Made.session(id, work: work, updated: "2026-12-25T12:0\(num):00Z")
        }
        var sessions = [
            try part("m1", state: "working", num: 1),
            try part("m2", state: "done", num: 2),
        ]
        for idx in 1...6 {
            sessions.append(try Made.session(
                "solo-\(idx)",
                work: Made.work("done", "in_main", "In main"),
                updated: "2026-12-25T11:0\(idx):00Z"
            ))
        }
        let grouped = SessionGroups(sessions)
        let doneGroup = try #require(grouped.visibleGroups.first { $0.kind == .state(.done) })
        #expect(doneGroup.sessions.count == 7)
        #expect(grouped.hidesEntries(in: doneGroup))
        #expect(WorkersGroupEntries.expandedEntryCount(in: doneGroup, from: grouped) == 6)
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
