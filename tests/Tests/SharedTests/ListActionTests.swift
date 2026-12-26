import Foundation
import Testing
@testable import Shared

struct ListActionTests {
    private func session(
        _ id: String,
        state: String? = nil,
        why: String = "checked",
        line: String = "",
        order: Int = 0,
        asks: [String: Any]? = nil,
        next: [String: Any]? = nil,
        also: [[String: Any]] = [],
        more: [String: Any] = [:]
    ) throws -> SessionSummary {
        var work: Work?
        if let state {
            var fields: [String: Any] = ["order": order]
            if let asks { fields["asks"] = asks }
            if let next { fields["next"] = next }
            if !also.isEmpty { fields["also"] = also }
            work = try Made.work(state, why, line, fields)
        }
        return try Made.session(id, work: work, with: more)
    }

    // MARK: - Inline approval eligibility

    @Test func rejectsUnsandboxedLongMultilineAndHiddenCommands() throws {
        let s = try session(
            "s1",
            state: "needs_you",
            why: "approval",
            line: "Waiting to run a command",
            asks: ["kind": "approval", "id": "a1"],
            next: ["do": "allow", "title": "Allow"],
            also: [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]]
        )
        let peers = [PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix")]

        let cases: [ApprovalRequest] = [
            Made.command("npm test", id: "a1", sandboxed: false),
            Made.command("npm test", id: "a1", sandboxed: nil),
            Made.command(String(repeating: "a", count: 81), id: "a1", sandboxed: true),
            Made.command("echo ok\nrm -rf dist", id: "a1", sandboxed: true),
            Made.command("echo\tok", id: "a1", sandboxed: true),
            Made.command("   ", id: "a1", sandboxed: true),
            Made.command("npm\u{200B}test", id: "a1", sandboxed: true),
            Made.command("npm\u{202E}tset", id: "a1", sandboxed: true),
            Made.command("npm\u{0008}test", id: "a1", sandboxed: true),
        ]

        for approval in cases {
            let resolved = ListRowActions.resolve(for: s, approval: approval, sameInProject: peers)
            guard case let .approval(plan) = resolved else {
                Issue.record("Expected approval plan for \(approval.command ?? "")")
                continue
            }
            #expect(!plan.canApproveInline)
            #expect(plan.allowTitle == Copy.Row.look)
            #expect(plan.alwaysTitle == nil)
            #expect(plan.alsoAsks.isEmpty)
            #expect(plan.sameCommandNote == nil)
            #expect(plan.exactCommand == nil)
        }
    }

    @Test func allowsExactLengthSandboxedCommandAndFileEditWithoutBatchingEdits() throws {
        let s = try session(
            "s1",
            state: "needs_you",
            why: "approval",
            line: "Waiting to run a command",
            asks: ["kind": "approval", "id": "a1"],
            next: ["do": "allow", "title": "Allow"],
            also: [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]]
        )
        let exact80 = String(repeating: "x", count: 80)
        let cmd = Made.command(exact80, id: "a1", sandboxed: true)
        let cmdAction = ListRowActions.resolve(for: s, approval: cmd, lineReason: "Waiting to run a command")
        guard case let .approval(cmdPlan) = cmdAction else {
            Issue.record("Expected approval plan")
            return
        }
        #expect(cmdPlan.canApproveInline)
        #expect(cmdPlan.exactCommand == exact80)
        #expect(cmdPlan.alwaysTitle == "Always here")

        let edit = Made.edit("router.ts", id: "a1", lines: 2)
        let peers = [PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Other")]
        let editAction = ListRowActions.resolve(for: s, approval: edit, sameInProject: peers)
        guard case let .approval(editPlan) = editAction else {
            Issue.record("Expected approval plan for file edit")
            return
        }
        #expect(editPlan.canApproveInline)
        #expect(editPlan.alwaysTitle == nil)
        #expect(editPlan.alsoAsks.isEmpty)
        #expect(editPlan.sameCommandNote == nil)
        #expect(editPlan.exactCommand == nil)
    }

    @Test func hidesInlineControlsForSecretsAndMissingApprovalPayload() throws {
        let secret = try session("s-secret", state: "needs_you", why: "secret", line: "Needs API_KEY")
        #expect(ListRowActions.resolve(for: secret) == .secret)

        let waitingApproval = try session(
            "s-wait",
            state: "needs_you",
            why: "approval",
            line: "Waiting to run `npm test`",
            asks: ["kind": "approval", "id": "a1"],
            next: ["do": "allow", "title": "Allow"]
        )
        #expect(ListRowActions.resolve(for: waitingApproval, approval: nil) == .none)
    }

    // MARK: - Question allowCustom rules

    @Test func neverOffersOtherWhenAllowCustomIsFalse() throws {
        let s = try session("s1", state: "needs_you", why: "question", asks: ["kind": "question", "id": "q1"])

        let shortFixed = UserQuestion(
            id: "q1",
            sessionID: "s1",
            toolCallID: "t1",
            question: "Date format?",
            options: ["ISO", "Day first"],
            allowCustom: false
        )
        guard case let .question(shortPlan) = ListRowActions.resolve(for: s, question: shortFixed) else {
            Issue.record("Expected question plan")
            return
        }
        #expect(shortPlan.layout == .pills(["ISO", "Day first"], offersOther: false))
        #expect(!shortPlan.offersOther)
        #expect(!shortPlan.allowsCustomInput)

        let longFixed = UserQuestion(
            id: "q1",
            sessionID: "s1",
            toolCallID: "t1",
            question: "Pick a mode",
            options: ["Run every single check in the workspace", "Skip checks"],
            allowCustom: false
        )
        guard case let .question(longPlan) = ListRowActions.resolve(for: s, question: longFixed) else {
            Issue.record("Expected stacked question plan")
            return
        }
        #expect(longPlan.layout == .stacked(["Run every single check in the workspace", "Skip checks"], offersOther: false))
        #expect(!longPlan.offersOther)
        #expect(!longPlan.allowsCustomInput)

        let manyFixed = UserQuestion(
            id: "q1",
            sessionID: "s1",
            toolCallID: "t1",
            question: "Pick one",
            options: ["One", "Two", "Three", "Four", "Five"],
            allowCustom: false
        )
        guard case let .question(manyPlan) = ListRowActions.resolve(for: s, question: manyFixed) else {
            Issue.record("Expected openForm question plan")
            return
        }
        #expect(manyPlan.layout == .openForm(title: Copy.Row.answer))
        #expect(!manyPlan.offersOther)
        #expect(!manyPlan.allowsCustomInput)
    }

    // MARK: - First-filled-button eligibility

    @Test func workRowMarksOnlyPrimaryNonQuietNonStopStepsAsFilled() throws {
        let actionable = try session(
            "s1",
            state: "ready",
            why: "checked",
            line: "34 checks passed",
            next: ["do": "land", "title": "Merge into main"]
        )
        let stopOnly = try session(
            "s2",
            state: "working",
            why: "writing",
            line: "Writing importer.py",
            next: ["do": "stop", "title": "Stop"]
        )
        let quietNext = try session(
            "s3",
            state: "done",
            why: "in_main",
            line: "All 55 lines in main",
            next: ["do": "clean_up", "title": "Remove copy", "quiet": true]
        )

        let actionableRow = WorkRow(actionable.work, now: WorkRow.Now(run: .fresh, approval: nil, question: nil))
        let stopRow = WorkRow(stopOnly.work, now: WorkRow.Now(run: .working(words: "Writing importer.py", since: nil), approval: nil, question: nil))
        let quietRow = WorkRow(quietNext.work, now: WorkRow.Now(run: .fresh, approval: nil, question: nil))
        #expect(actionableRow?.filled?.action == .land)
        #expect(stopRow != nil)
        #expect(stopRow?.filled == nil)
        #expect(quietRow != nil)
        #expect(quietRow?.filled == nil)

        // Approval without inline payload leaves no button to fill until the payload arrives.
        let waitingSecret = try session("s4", state: "needs_you", why: "secret", line: "Needs KEY")
        #expect(ListRowActions.resolve(for: waitingSecret) == .secret)
    }

    // MARK: - Deferred kept/note on delete and undo

    @Test func deleteUndoDefersKeptAndNoteUntilExpiryOrDismissalAndDiscardsWhenUndone() throws {
        let t0 = Date(timeIntervalSince1970: 5_000)
        var undo = ListUndo()

        // Undone within 6 seconds: deferred kept/note are discarded.
        undo.push(
            sessionID: "s1",
            title: "Draft",
            action: .delete(kept: "Copy kept at /tmp/copy", note: "Uncommitted changes remain."),
            now: t0,
            serverDeadline: t0.addingTimeInterval(10)
        )
        let earlyExpiry = undo.expire(at: t0.addingTimeInterval(2))
        #expect(earlyExpiry == nil)
        let beginResult = undo.beginUndo(at: t0.addingTimeInterval(2))
        let started = try #require(beginResult)
        let pausedExpiry = undo.expire(at: t0.addingTimeInterval(9))
        #expect(pausedExpiry == nil)
        undo.finishUndo(started.token)
        #expect(!undo.isActive(at: t0.addingTimeInterval(9)))
        let afterFinishExpiry = undo.expire(at: t0.addingTimeInterval(9))
        #expect(afterFinishExpiry == nil)

        // Not undone: kept/note flush once the 6-second window expires.
        undo.push(
            sessionID: "s2",
            title: "Old",
            action: .delete(kept: "Kept on disk", note: "Moved copy to Trash."),
            now: t0,
            serverDeadline: t0.addingTimeInterval(10)
        )
        let beforeExpiry = undo.expire(at: t0.addingTimeInterval(5.9))
        #expect(beforeExpiry == nil)
        let flushed = undo.expire(at: t0.addingTimeInterval(6.0))
        #expect(flushed == ListUndo.Outcome(kept: "Kept on disk", note: "Moved copy to Trash."))

        // Dismissing early flushes the deferred delete notice immediately.
        undo.push(
            sessionID: "s3",
            title: "Removed",
            action: .delete(kept: "Kept copy", note: nil),
            now: t0
        )
        let dismissed = undo.dismiss()
        #expect(dismissed == ListUndo.Outcome(kept: "Kept copy", note: nil))
        #expect(undo.current == nil)
    }

    // MARK: - Offline and older-helper states

    @Test func olderHelperOmitsOrganizationBatchingAndUndoDeleteGracefully() throws {
        let oldList = try Made.decode(SessionsResponse.self, [
            "sessions": [
                [
                    "id": "s1",
                    "title": "Legacy",
                    "model_id": "m",
                    "workspace_path": "/work/alpha",
                    "updated_at": "2026-12-25T12:00:00Z",
                ],
            ],
        ])
        #expect(!oldList.supportsOrganization)
        #expect(oldList.archivedCount == nil)
        #expect(oldList.sessions.count == 1)
        #expect(!oldList.sessions[0].pinned)
        #expect(!oldList.sessions[0].isLater)
        #expect(!oldList.sessions[0].isArchived)
        #expect(oldList.sessions[0].effectiveProjectPath == "/work/alpha")

        let oldPending = try Made.decode(PendingWork.self, ["approvals": [], "questions": []])
        #expect(oldPending.sameInProject.isEmpty)

        let oldDelete = try Made.decode(DeleteSessionResponse.self, [
            "deleted": true,
            "kept": "Kept copy",
            "note": "Removed row",
        ])
        #expect(oldDelete.deleted)
        #expect(oldDelete.undoUntil == nil)
        #expect(oldDelete.kept == "Kept copy")
        #expect(oldDelete.note == "Removed row")
    }

    @Test @MainActor func offlineSearchMatchesCachedSessionsWithoutCallingHelper() throws {
        let cached = try session(
            "s1",
            state: "done",
            more: ["title": "Rate limit fix", "workspace_path": "/work/harbor-api"]
        )
        let archived = try session(
            "s2",
            state: "done",
            more: ["title": "Old rate test", "archived_at": "2026-12-20T09:00:00Z"]
        )
        let search = SessionSearch(helper: nil, debounceDelay: .zero)
        search.search("rate", in: [cached, archived], immediate: true)

        #expect(!search.isSearching)
        #expect(!search.isLocalOnly)
        #expect(search.error == nil)
        #expect(search.notice == nil)
        #expect(search.results.map(\.session.id) == ["s1", "s2"])
        #expect(search.results[1].archivedLabel == Copy.List.archived)
    }

    @Test func transcriptRevealPreservesTargetBeforeWindowStart() {
        var window = TranscriptWindow()
        #expect(window.hidden(of: 120) == 60)
        window.reveal(index: 12, of: 120)
        #expect(window.hidden(of: 120) == 12)
        window.changed(count: 130, isAtEnd: false)
        #expect(window.hidden(of: 130) == 12)
    }

    // MARK: - Freeze release and row step routing

    @Test func clearingFreezeReasonsWithoutCooldownThawsQueuedArrivalImmediately() throws {
        let t0 = Date(timeIntervalSince1970: 8_000)
        var freeze = ListFreeze()
        let initial = SessionGroups([try session("s1", state: "ready")])
        let shownInitial = freeze.display(initial, at: t0)
        #expect(shownInitial.flatMap { $0.sessions.map(\.id) } == ["s1"])

        freeze.begin(.interacting)
        freeze.begin(.scrolling)
        let withArrival = SessionGroups([
            try session("s2", state: "needs_you"),
            try session("s1", state: "ready"),
        ])
        let frozen = freeze.display(withArrival, at: t0)
        #expect(frozen.flatMap { $0.sessions.map(\.id) } == ["s1"])
        #expect(freeze.pendingCount == 1)

        // Mirrors detach/stop releasing active reasons so rows do not stay stuck after detaching.
        freeze.end(.interacting, at: t0, withCooldown: false)
        freeze.end(.scrolling, at: t0, withCooldown: false)
        #expect(!freeze.isFrozen(at: t0))
        let thawed = freeze.display(withArrival, at: t0)
        #expect(thawed.flatMap { $0.sessions.map(\.id) } == ["s2", "s1"])
        #expect(freeze.pendingCount == 0)
    }

    @Test func rowStepRoutingUsesWorkersNavActionForStep5AndPassesCleanSwitchThrough() throws {
        let withLinks = try session(
            "s1",
            state: "ready",
            more: [:]
        )
        var linked = withLinks
        linked.work = try Made.work("ready", "checked", "Ready", [
            "race": ["id": "race-1"],
            "group": ["id": "grp-1", "title": "Search", "part": 1, "of": 2],
        ])
        #expect(WorkersNavAction.takePlan(for: .keepRace, work: linked.work) == .open(.race("race-1")))
        #expect(WorkersNavAction.takePlan(for: .removeLoser, work: linked.work) == .open(.race("race-1")))
        #expect(WorkersNavAction.takePlan(for: .startGroup, work: linked.work) == .open(.group("grp-1")))
        #expect(WorkersNavAction.takePlan(for: .landGroup, work: linked.work) == .open(.group("grp-1")))
        #expect(WorkersNavAction.takePlan(for: .splitPlan, work: linked.work) == .open(.splitPlan))
        #expect(WorkersNavAction.takePlan(for: .cleanSwitch, work: linked.work) == .passthrough)
        #expect(WorkersNavAction.takePlan(for: .keepRace, work: nil) == .blocked)
    }
}
