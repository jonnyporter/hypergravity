import CoreGraphics
import Foundation
import Testing
@testable import Shared

struct ListOrderTests {
    private func session(
        _ id: String,
        state: String? = nil,
        why: String = "checked",
        line: String = "",
        order: Int = 0,
        asks: [String: Any]? = nil,
        updated: String = "2026-12-25T12:00:00Z",
        workspace: String = "/Users/sam/Developer/alpha",
        more: [String: Any] = [:]
    ) throws -> SessionSummary {
        var work: Work?
        if let state {
            var fields: [String: Any] = ["order": order]
            if let asks { fields["asks"] = asks }
            work = try Made.work(state, why, line, fields)
        }
        var extra = more
        extra["workspace_path"] = workspace
        return try Made.session(id, work: work, updated: updated, with: extra)
    }

    // MARK: - Grouping by state and project

    @Test func projectMovesKeepUrgentWorkAndReportUndo() throws {
        let rows = try JSONDecoder().decode([ProjectRow].self, from: Data(#"""
        [{"path":"/a","archived":true,"pinned":false},{"path":"/b","archived":false,"pinned":true}]
        """#.utf8))
        #expect(rows[0].canOrganize)
        let work = try [session("a", state: "done", workspace: "/a"),
                        session("b", state: "done", workspace: "/b"),
                        session("c", state: "ready", workspace: "/c")]
        let grouped = SessionGroups(work, order: .project, projects: rows)
        #expect(grouped.groups.map(\.title) == ["b", "c"])
        let urgent = try session("new", state: "needs_you", workspace: "/a")
        #expect(SessionGroups(work + [urgent], order: .project, projects: rows).groups.first?.title == "a")
        #expect(SessionGroups(work, order: .state, projects: rows).groups.flatMap(\.sessions).count == 3)
        let move = ProjectMove.archive(true)
        #expect(move.inverse.change.archived == false)
        #expect(move.inverse.change.pinned == nil)
        var undo = ListUndo()
        _ = undo.push(sessionID: "/a", title: "alpha", action: .project(move))
        let begun = undo.beginUndo()
        let entry = try #require(begun)
        undo.finishUndo(entry.token)
        #expect(undo.completed == Copy.List.undidMove(Copy.List.unarchivedVerb, "alpha"))
        #expect(undo.beginUndo() == nil)
    }

    @Test func stateOrderKeepsNeedsYouAbovePinnedAndExcludesLaterAndArchived() throws {
        let sessions = [
            try session("needs-plain", state: "needs_you", order: 2),
            try session("needs-pinned", state: "needs_you", order: 1, more: ["pinned": true]),
            try session("pin-ready", state: "ready", order: 1, more: ["pinned": true]),
            try session("pin-done", state: "done", order: 1, more: ["pinned": true]),
            try session("ready-plain", state: "ready", order: 1),
            try session("working-plain", state: "working", order: 1),
            try session("done-plain", state: "done", order: 1),
            try session("later-needs", state: "needs_you", more: ["pinned": true, "later_until": "needs_you"]),
            try session("later-soon", state: "ready", more: ["later_until": "2026-12-25T14:00:00Z"]),
            try session("later-late", state: "ready", more: ["later_until": "2026-12-25T18:00:00Z"]),
            try session("arch-old", state: "done", more: ["pinned": true, "archived_at": "2026-12-24T10:00:00Z"]),
            try session("arch-new", state: "done", more: ["archived_at": "2026-12-25T10:00:00Z"]),
        ]

        let grouped = SessionGroups(sessions, order: .state)
        #expect(grouped.groups.map(\.title) == [
            Copy.List.needsYou,
            Copy.List.pinned,
            Copy.List.ready,
            Copy.List.working,
            Copy.List.done,
        ])
        #expect(grouped.groups[0].sessions.map(\.id) == ["needs-pinned", "needs-plain"])
        #expect(grouped.groups[1].sessions.map(\.id) == ["pin-ready", "pin-done"])
        #expect(grouped.groups[2].sessions.map(\.id) == ["ready-plain"])
        #expect(grouped.groups[3].sessions.map(\.id) == ["working-plain"])
        #expect(grouped.groups[4].sessions.map(\.id) == ["done-plain"])
        #expect(grouped.later.map(\.id) == ["later-soon", "later-late", "later-needs"])
        #expect(grouped.archived.map(\.id) == ["arch-new", "arch-old"])
        #expect(grouped.waiting.map(\.id) == ["needs-pinned", "needs-plain"])
    }

    @Test func projectOrderSortsByUrgencyThenRecencyAndFoldsAfterThree() throws {
        let sessions = [
            try session("a-done-new", state: "done", updated: "2026-12-25T15:00:00Z", workspace: "/work/alpha/"),
            try session("a-needs", state: "needs_you", updated: "2026-12-25T09:00:00Z", workspace: "/work/alpha"),
            try session("b-ready", state: "ready", updated: "2026-12-25T16:00:00Z", workspace: "/work/copy", more: ["copy_of": "/work/beta"]),
            try session("c-1", state: "done", updated: "2026-12-25T14:00:00Z", workspace: "/work/other", more: ["project_path": "/work/gamma"]),
            try session("c-2", state: "done", updated: "2026-12-25T13:00:00Z", workspace: "/work/gamma"),
            try session("c-3", state: "done", updated: "2026-12-25T12:00:00Z", workspace: "/work/gamma"),
            try session("c-open", state: "done", updated: "2026-12-25T11:00:00Z", workspace: "/work/gamma"),
            try session("c-pin", state: "done", updated: "2026-12-25T10:00:00Z", workspace: "/work/gamma", more: ["pinned": true]),
        ]

        let grouped = SessionGroups(sessions, order: .project)
        #expect(grouped.groups.map(\.title) == ["alpha", "beta", "gamma"])
        #expect(grouped.groups[0].sessions.map(\.id) == ["a-needs", "a-done-new"])
        #expect(grouped.groups[1].sessions.map(\.id) == ["b-ready"])
        let gamma = grouped.groups[2]
        #expect(gamma.hidesSome)
        #expect(gamma.hidesSome(with: nil))
        #expect(gamma.hidesSome(with: "c-open"))
        #expect(gamma.sessions.map(\.id) == ["c-pin", "c-1", "c-2", "c-3", "c-open"])
        #expect(gamma.few(with: "c-open").map(\.id) == ["c-pin", "c-1", "c-2", "c-open"])
        #expect(grouped.waiting.map(\.id) == ["a-needs"])
        #expect(grouped.nextWaiting(after: nil)?.id == "a-needs")
        #expect(grouped.all.map(\.id) == ["a-needs", "a-done-new", "b-ready", "c-pin", "c-1", "c-2", "c-3", "c-open"])
    }

    @Test func projectOrderNeverHidesActionableRowsOrReportsEmptyFold() throws {
        let needs = [
            try session("n1", state: "needs_you", order: 1, workspace: "/work/alpha"),
            try session("n2", state: "needs_you", order: 2, workspace: "/work/alpha"),
            try session("n3", state: "needs_you", order: 3, workspace: "/work/alpha"),
            try session("n4", state: "needs_you", order: 4, workspace: "/work/alpha"),
        ]
        let alpha = try #require(SessionGroups(needs, order: .project).groups.first)
        #expect(alpha.few().map(\.id) == ["n1", "n2", "n3", "n4"])
        #expect(!alpha.hidesSome)

        let mixed = [
            try session("p1", state: "done", updated: "2026-12-25T14:00:00Z", workspace: "/work/beta", more: ["pinned": true]),
            try session("p2", state: "done", updated: "2026-12-25T13:00:00Z", workspace: "/work/beta", more: ["pinned": true]),
            try session("p3", state: "done", updated: "2026-12-25T12:00:00Z", workspace: "/work/beta", more: ["pinned": true]),
            try session("w1", state: "working", updated: "2026-12-25T11:00:00Z", workspace: "/work/beta"),
        ]
        let beta = try #require(SessionGroups(mixed, order: .project).groups.first)
        #expect(beta.few().map(\.id) == ["p1", "p2", "p3", "w1"])
        #expect(!beta.hidesSome)

        let pinnedDone = [
            try session("d1", state: "done", updated: "2026-12-25T14:00:00Z", workspace: "/work/gamma", more: ["pinned": true]),
            try session("d2", state: "done", updated: "2026-12-25T13:00:00Z", workspace: "/work/gamma", more: ["pinned": true]),
            try session("d3", state: "done", updated: "2026-12-25T12:00:00Z", workspace: "/work/gamma", more: ["pinned": true]),
            try session("d4", state: "done", updated: "2026-12-25T11:00:00Z", workspace: "/work/gamma"),
        ]
        let gamma = try #require(SessionGroups(pinnedDone, order: .project).groups.first)
        #expect(gamma.hidesSome)
        #expect(gamma.few(with: "d4").map(\.id) == ["d1", "d2", "d3", "d4"])
        #expect(!gamma.hidesSome(with: "d4"))
    }

    @Test func menuBarSessionsCapsAtFiveAndSkipsDoneLaterAndArchived() throws {
        let sessions = [
            try session("n1", state: "needs_you", order: 1),
            try session("n2", state: "needs_you", order: 2),
            try session("r1", state: "ready", order: 1),
            try session("r2", state: "ready", order: 2, more: ["pinned": true]),
            try session("w1", state: "working", order: 1),
            try session("w2", state: "working", order: 2),
            try session("d1", state: "done", more: ["pinned": true]),
            try session("l1", state: "needs_you", more: ["later_until": "needs_you"]),
            try session("a1", state: "needs_you", more: ["archived_at": "2026-12-25T12:00:00Z"]),
        ]

        let byState = SessionGroups(sessions, order: .state)
        let byProject = SessionGroups(sessions, order: .project)
        #expect(byState.menuBarSessions.map(\.id) == ["n1", "n2", "r1", "r2", "w1"])
        #expect(byProject.menuBarSessions.map(\.id) == ["n1", "n2", "r1", "r2", "w1"])
    }

    @Test func freezingFullActivePoolPreservesMenuBarRowsAndOverflowCount() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let working = try (1...5).map { idx in
            try session("w\(idx)", state: "working", order: idx)
        }
        let initialPool = SessionGroups(working, order: .state)
        let initialShown = freeze.display(initialPool, at: t0).flatMap(\.sessions).prefix(SessionGroups.mostInMenuBar)
        #expect(initialShown.map(\.id) == ["w1", "w2", "w3", "w4", "w5"])

        freeze.begin(.hover)
        let oneUrgent = [try session("n1", state: "needs_you", order: 1)] + working
        let afterOne = freeze.display(SessionGroups(oneUrgent, order: .state), at: t0).flatMap(\.sessions)
        let shownAfterOne = Array(afterOne.prefix(SessionGroups.mostInMenuBar))
        #expect(shownAfterOne.map(\.id) == ["w1", "w2", "w3", "w4", "w5"])
        #expect(freeze.pendingCount == 1)
        #expect(oneUrgent.count - shownAfterOne.count == 1)

        let fiveUrgent = try (1...5).map { idx in
            try session("n\(idx)", state: "needs_you", order: idx)
        } + working
        let afterFive = freeze.display(SessionGroups(fiveUrgent, order: .state), at: t0).flatMap(\.sessions)
        let shownAfterFive = Array(afterFive.prefix(SessionGroups.mostInMenuBar))
        #expect(shownAfterFive.map(\.id) == ["w1", "w2", "w3", "w4", "w5"])
        #expect(freeze.pendingCount == 5)
        #expect(fiveUrgent.count - shownAfterFive.count == 5)

        freeze.reorder(with: SessionGroups(fiveUrgent, order: .state))
        let reordered = freeze.display(SessionGroups(fiveUrgent, order: .state), at: t0).flatMap(\.sessions).prefix(SessionGroups.mostInMenuBar)
        #expect(reordered.map(\.id) == ["n1", "n2", "n3", "n4", "n5"])
        #expect(freeze.pendingCount == 0)
    }

    @Test func listFreezeApplyUserChangeRestoresRevertedSessionWithoutFlushingPending() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let initial = SessionGroups([
            try session("s1", state: "ready"),
            try session("s2", state: "working"),
        ])
        _ = freeze.display(initial, at: t0)
        freeze.begin(.hover)

        let withArrival = SessionGroups([
            try session("s3", state: "needs_you"),
            try session("s1", state: "ready"),
            try session("s2", state: "working"),
        ])
        _ = freeze.display(withArrival, at: t0)
        #expect(freeze.pending.map(\.id) == ["s3"])

        let archived = SessionGroups([
            try session("s3", state: "needs_you"),
            try session("s1", state: "ready", more: ["archived_at": "2026-12-25T13:00:00Z"]),
            try session("s2", state: "working"),
        ])
        freeze.applyUserChange(archived, sessionID: "s1")
        #expect(freeze.display(archived, at: t0).flatMap { $0.sessions.map(\.id) } == ["s2"])
        #expect(freeze.pending.map(\.id) == ["s3"])

        // When the archive PATCH fails with 409, applying the reverted session brings back only s1.
        freeze.applyUserChange(withArrival, sessionID: "s1")
        #expect(freeze.display(withArrival, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1", "s2"])
        #expect(freeze.pending.map(\.id) == ["s3"])
    }

    // MARK: - ListFreeze

    @Test func listFreezeHoldsSlotsQueuesArrivalsAndReordersAfterCooldown() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let first = SessionGroups([
            try session("s1", state: "ready", line: "Old line", updated: "2026-12-25T12:00:00Z"),
            try session("s2", state: "working", updated: "2026-12-25T11:00:00Z"),
        ])
        #expect(freeze.display(first, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1", "s2"])
        #expect(freeze.pendingCount == 0)

        freeze.begin(.hover)
        let updated = SessionGroups([
            try session("s3", state: "needs_you", updated: "2026-12-25T13:00:00Z"),
            try session("s1", state: "ready", line: "New line", updated: "2026-12-25T12:00:00Z"),
            try session("s2", state: "working", updated: "2026-12-25T11:00:00Z"),
        ])
        let frozen = freeze.display(updated, at: t0)
        #expect(frozen.flatMap { $0.sessions.map(\.id) } == ["s1", "s2"])
        #expect(frozen.first?.sessions.first?.work?.line == "New line")
        #expect(freeze.pending.map(\.id) == ["s3"])
        #expect(freeze.pendingCount == 1)

        // Exiting hover holds order for the 1.5 s cooldown.
        freeze.end(.hover, at: t0)
        #expect(freeze.isFrozen(at: t0.addingTimeInterval(1.0)))
        #expect(freeze.display(updated, at: t0.addingTimeInterval(1.0)).flatMap { $0.sessions.map(\.id) } == ["s1", "s2"])

        // Once cooldown passes, the new order applies.
        #expect(!freeze.isFrozen(at: t0.addingTimeInterval(ListFreeze.cooldown)))
        let thawed = freeze.display(updated, at: t0.addingTimeInterval(ListFreeze.cooldown))
        #expect(thawed.flatMap { $0.sessions.map(\.id) } == ["s3", "s1", "s2"])
        #expect(freeze.pendingCount == 0)
    }

    @Test func listFreezeSupportsImmediateUserRemovalReorderAndOrderToggle() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let initial = SessionGroups([
            try session("s1", state: "ready", workspace: "/work/a"),
            try session("s2", state: "working", workspace: "/work/b"),
        ])
        _ = freeze.display(initial, at: t0)
        freeze.begin(.hover)

        // Moving s2 into needs_you keeps s2 in its slot while reporting 1 pending update.
        let promoted = SessionGroups([
            try session("s2", state: "needs_you", workspace: "/work/b"),
            try session("s1", state: "ready", workspace: "/work/a"),
        ])
        #expect(freeze.display(promoted, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1", "s2"])
        #expect(freeze.pendingCount == 1)

        // Manual reorder applies while staying frozen.
        freeze.reorder(with: promoted)
        #expect(freeze.isFrozen(at: t0))
        #expect(freeze.pendingCount == 0)
        #expect(freeze.display(promoted, at: t0).flatMap { $0.sessions.map(\.id) } == ["s2", "s1"])

        // Archiving removes the row immediately.
        let archived = SessionGroups([
            try session("s2", state: "needs_you", workspace: "/work/b", more: ["archived_at": "2026-12-25T13:00:00Z"]),
            try session("s1", state: "ready", workspace: "/work/a"),
        ])
        #expect(freeze.display(archived, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1"])
        #expect(freeze.pendingCount == 0)

        // Switching By state -> By project applies right away.
        let byProject = SessionGroups([
            try session("s2", state: "needs_you", workspace: "/work/b"),
            try session("s1", state: "ready", workspace: "/work/a"),
        ], order: .project)
        #expect(freeze.display(byProject, at: t0).map(\.title) == ["b", "a"])
    }

    @Test func listFreezeApplyUserChangeMovesOnlyTargetedSession() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let initial = SessionGroups([
            try session("s1", state: "ready", workspace: "/work/a"),
            try session("s2", state: "working", workspace: "/work/b"),
        ])
        _ = freeze.display(initial, at: t0)
        freeze.begin(.hover)

        // Background brings in s3 and promotes s2; both must stay frozen.
        let background = SessionGroups([
            try session("s3", state: "needs_you", workspace: "/work/c"),
            try session("s2", state: "needs_you", workspace: "/work/b"),
            try session("s1", state: "ready", workspace: "/work/a"),
        ])
        #expect(freeze.display(background, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1", "s2"])
        #expect(freeze.pending.map(\.id) == ["s3"])
        #expect(freeze.pendingCount == 2)

        // Bringing back s4 places only s4 (and pinning s1 moves only s1); s3 and s2 stay put.
        let broughtBack = SessionGroups([
            try session("s3", state: "needs_you", workspace: "/work/c"),
            try session("s2", state: "needs_you", workspace: "/work/b"),
            try session("s4", state: "ready", workspace: "/work/d"),
            try session("s1", state: "ready", workspace: "/work/a"),
        ])
        freeze.applyUserChange(broughtBack, sessionID: "s4")
        #expect(freeze.display(broughtBack, at: t0).flatMap { $0.sessions.map(\.id) } == ["s4", "s1", "s2"])
        #expect(freeze.pending.map(\.id) == ["s3"])
        #expect(freeze.pendingCount == 2)

        let pinned = SessionGroups([
            try session("s3", state: "needs_you", workspace: "/work/c"),
            try session("s2", state: "needs_you", workspace: "/work/b"),
            try session("s1", state: "ready", workspace: "/work/a", more: ["pinned": true]),
            try session("s4", state: "ready", workspace: "/work/d"),
        ])
        freeze.applyUserChange(pinned, sessionID: "s1")
        let afterPin = freeze.display(pinned, at: t0)
        #expect(afterPin.map(\.id) == ["pinned", "state:ready", "state:working"])
        #expect(afterPin.flatMap { $0.sessions.map(\.id) } == ["s1", "s4", "s2"])
        #expect(freeze.pending.map(\.id) == ["s3"])
        #expect(freeze.pendingCount == 2)
    }

    @Test func listFreezeShowsNewSessionAfterEmptyingWhileFrozen() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let first = SessionGroups([try session("s1", state: "ready")])
        #expect(freeze.display(first, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1"])
        freeze.begin(.hover)

        // Emptying the list clears frozen slots so the next created session appears right away.
        #expect(freeze.display(SessionGroups([]), at: t0).isEmpty)
        let created = SessionGroups([try session("s2", state: "ready")])
        #expect(freeze.display(created, at: t0).flatMap { $0.sessions.map(\.id) } == ["s2"])
        #expect(freeze.pending.isEmpty)
        #expect(freeze.pendingCount == 0)

        // If another session was already queued when the last visible row left, it shows immediately.
        let queued = SessionGroups([
            try session("s2", state: "ready"),
            try session("s3", state: "working"),
        ])
        _ = freeze.display(queued, at: t0)
        #expect(freeze.pending.map(\.id) == ["s3"])
        let afterDelete = SessionGroups([try session("s3", state: "working")])
        #expect(freeze.display(afterDelete, at: t0).flatMap { $0.sessions.map(\.id) } == ["s3"])
        #expect(freeze.pending.isEmpty)
        #expect(freeze.pendingCount == 0)
    }

    @Test func listFreezeApplyUserChangeKeepsPinnedGroupStateAccurate() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()

        // Existing pinned group with .done upgrades to .ready when a .ready session is pinned.
        let start = SessionGroups([
            try session("d1", state: "done", more: ["pinned": true]),
            try session("r1", state: "ready"),
        ])
        _ = freeze.display(start, at: t0)
        freeze.begin(.hover)
        let pinnedReady = SessionGroups([
            try session("d1", state: "done", more: ["pinned": true]),
            try session("r1", state: "ready", more: ["pinned": true]),
        ])
        freeze.applyUserChange(pinnedReady, sessionID: "r1")
        let upgraded = freeze.display(pinnedReady, at: t0)
        #expect(upgraded.first(where: { $0.id == "pinned" })?.state == .ready)

        // Unpinning the .ready session drops the remaining .done-only pinned group back to .done.
        freeze.applyUserChange(start, sessionID: "r1")
        let downgraded = freeze.display(start, at: t0)
        #expect(downgraded.first(where: { $0.id == "pinned" })?.state == .done)

        // New pinned group uses only the placed session's state, ignoring queued .ready peers.
        var fresh = ListFreeze()
        let initial = SessionGroups([
            try session("d1", state: "done"),
            try session("r2", state: "ready"),
        ])
        _ = fresh.display(initial, at: t0)
        fresh.begin(.hover)
        let withQueuedPinned = SessionGroups([
            try session("d1", state: "done", more: ["pinned": true]),
            try session("r2", state: "ready"),
            try session("r3", state: "ready", more: ["pinned": true]),
        ])
        fresh.applyUserChange(withQueuedPinned, sessionID: "d1")
        let pinnedGroup = fresh.display(withQueuedPinned, at: t0).first { $0.id == "pinned" }
        #expect(pinnedGroup?.sessions.map(\.id) == ["d1"])
        #expect(pinnedGroup?.state == .done)
    }

    @Test func listFreezeCountsOneDisplacedRowUsingLIS() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var freeze = ListFreeze()
        let initial = SessionGroups([
            try session("s1", state: "done", order: 1),
            try session("s2", state: "done", order: 2),
            try session("s3", state: "done", order: 3),
            try session("s4", state: "done", order: 4),
        ])
        _ = freeze.display(initial, at: t0)
        freeze.begin(.hover)

        let shifted = SessionGroups([
            try session("s4", state: "done", order: 0),
            try session("s1", state: "done", order: 1),
            try session("s2", state: "done", order: 2),
            try session("s3", state: "done", order: 3),
        ])
        #expect(freeze.display(shifted, at: t0).flatMap { $0.sessions.map(\.id) } == ["s1", "s2", "s3", "s4"])
        #expect(freeze.pendingCount == 1)
    }

    // MARK: - ApprovalGuard reset

    @Test func rowActionGuardResetsWhenIdentityOrActionChangesAndNeverDelaysStop() throws {
        var guardState = RowActionGuard()
        let start = ContinuousClock.now
        guardState.update(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, now: start)

        #expect(!guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, at: start))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .stop, at: start))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, at: start + ApprovalGuard.delay))

        // Unchanged key keeps the earlier arm time.
        guardState.update(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, now: start + .seconds(2))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, at: start + .seconds(2)))

        // Updating a sibling button on the same row leaves .allow armed.
        guardState.update(sessionID: "s1", why: "approval", asksID: "a1", action: .refuse, now: start + .seconds(2))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, at: start + .seconds(2)))
        #expect(!guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .refuse, at: start + .seconds(2)))

        // Expanding alsoAsks resets the guard for .allow so an old tap cannot approve a new peer.
        let batchAt = start + .milliseconds(2500)
        guardState.update(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, alsoAsks: ["a2"], now: batchAt)
        #expect(!guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, at: batchAt + .seconds(1)))
        #expect(!guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, alsoAsks: ["a2"], at: batchAt + .milliseconds(200)))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, alsoAsks: ["a2"], at: batchAt + ApprovalGuard.delay))

        // Order of alsoAsks does not cause a spurious reset.
        guardState.update(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, alsoAsks: ["a3", "a2"], now: batchAt + .seconds(1))
        guardState.update(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, alsoAsks: ["a2", "a3"], now: batchAt + .seconds(2))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a1", action: .allow, alsoAsks: ["a3", "a2"], at: batchAt + .seconds(2)))

        // Older helper (work == nil) still distinguishes approvals via ApprovalRequest.id.
        let oldSession = try Made.session("s2")
        let key1 = ListRowActions.guardKey(for: oldSession, action: .allow, approval: Made.command("ls", id: "a1"))
        let key2 = ListRowActions.guardKey(for: oldSession, action: .allow, approval: Made.command("ls", id: "a2"))
        #expect(key1 != key2)
        guardState.update(key1, now: start)
        guardState.update(key2, now: start + .seconds(3))
        #expect(!guardState.allows(.allow, for: key2, at: start + .seconds(3)))
        #expect(guardState.allows(.allow, for: key2, at: start + .seconds(3) + ApprovalGuard.delay))

        // Changing asksID resets the delay.
        let resetAt = start + .seconds(3)
        guardState.update(sessionID: "s1", why: "approval", asksID: "a2", action: .allow, now: resetAt)
        #expect(!guardState.allows(sessionID: "s1", why: "approval", asksID: "a2", action: .allow, at: resetAt + .milliseconds(200)))
        #expect(guardState.allows(sessionID: "s1", why: "approval", asksID: "a2", action: .allow, at: resetAt + ApprovalGuard.delay))

        // Changing action resets the delay.
        let actionReset = resetAt + .seconds(1)
        guardState.update(sessionID: "s1", why: "approval", asksID: "a2", action: .alwaysAllow, now: actionReset)
        #expect(!guardState.allows(sessionID: "s1", why: "approval", asksID: "a2", action: .alwaysAllow, at: actionReset))
    }

    // MARK: - ListRowActions

    @Test func approvalBatchingRequiresSafeShortSandboxedCommand() throws {
        let work = try Made.work("needs_you", "approval", "Deletes dist", [
            "asks": ["kind": "approval", "id": "a1", "same_count": 2],
            "next": ["do": "allow", "title": "Allow"],
            "also": [["do": "refuse", "title": "Deny"], ["do": "always_allow", "title": "Always here"]],
        ])
        let s = try Made.session("s1", work: work)
        let peers = [
            PendingWork.SameCommand(id: "a1", sessionID: "s1", title: "Self"),
            PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix"),
        ]
        let safe = ListRowActions.resolve(
            for: s,
            approval: Made.command("npm test", id: "a1", sandboxed: true),
            sameInProject: peers,
            lineReason: work.line
        )
        guard case let .approval(plan) = safe else {
            Issue.record("Expected approval plan")
            return
        }
        #expect(plan.canApproveInline)
        #expect(plan.allowTitle == Copy.List.allowAll(2))
        #expect(plan.sameCommandNote == Copy.List.sameCommandOne("Auth fix"))
        #expect(plan.alsoAsks == ["a2"])
        #expect(plan.alwaysTitle == "Always here")
        #expect(plan.exactCommand == "npm test")

        let unsandboxed = ListRowActions.resolve(
            for: s,
            approval: Made.command("npm test", id: "a1", sandboxed: false),
            sameInProject: peers
        )
        guard case let .approval(unsafePlan) = unsandboxed else {
            Issue.record("Expected approval plan")
            return
        }
        #expect(!unsafePlan.canApproveInline)
        #expect(unsafePlan.allowTitle == Copy.Row.look)
        #expect(unsafePlan.alwaysTitle == nil)
        #expect(unsafePlan.alsoAsks.isEmpty)
        #expect(unsafePlan.sameCommandNote == nil)

        // Waiting for the approval payload never exposes a blind Allow button.
        let waiting = ListRowActions.resolve(for: s, approval: nil)
        #expect(waiting == .none)

        // Stale work actions are suppressed while session.isWaiting is true.
        let staleWork = try Made.work("ready", "checked", "34 checks passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ])
        let staleWaiting = try Made.session("s-wait", work: staleWork, with: ["has_pending_approval": true])
        #expect(ListRowActions.resolve(for: staleWaiting, approval: nil, question: nil) == .none)
        let staleQuestionWaiting = try Made.session("s-wait-q", work: staleWork, with: ["active_state": "waiting_answer"])
        #expect(ListRowActions.resolve(for: staleQuestionWaiting, approval: nil, question: nil) == .none)
    }

    @Test func questionRulesRespectAllowCustomWithoutDeadlocking() throws {
        let s = try session("s1", state: "needs_you", why: "question", asks: ["kind": "question", "id": "q1"])

        func plan(_ options: [String], allowCustom: Bool) -> ListRowActions.QuestionPlan? {
            let q = UserQuestion(id: "q1", sessionID: "s1", toolCallID: "t1", question: "Pick one", options: options, allowCustom: allowCustom)
            if case let .question(plan) = ListRowActions.resolve(for: s, question: q) { return plan }
            return nil
        }

        let shortCustom = try #require(plan(["ISO", "Day first"], allowCustom: true))
        #expect(shortCustom.layout == .pills(["ISO", "Day first"], offersOther: true))
        #expect(shortCustom.offersOther && shortCustom.allowsCustomInput)

        let shortFixed = try #require(plan(["ISO", "Day first"], allowCustom: false))
        #expect(shortFixed.layout == .pills(["ISO", "Day first"], offersOther: false))
        #expect(!shortFixed.offersOther && !shortFixed.allowsCustomInput)

        let fourFixed = try #require(plan(["One", "Two", "Three", "Four"], allowCustom: false))
        #expect(fourFixed.layout == .stacked(["One", "Two", "Three", "Four"], offersOther: false))
        #expect(!fourFixed.offersOther && !fourFixed.allowsCustomInput)

        let longFixed = try #require(plan(["A very long option title exceeding limit", "Short"], allowCustom: false))
        #expect(longFixed.layout == .stacked(["A very long option title exceeding limit", "Short"], offersOther: false))
        #expect(!longFixed.offersOther && !longFixed.allowsCustomInput)

        let fiveFixed = try #require(plan(["1", "2", "3", "4", "5"], allowCustom: false))
        #expect(fiveFixed.layout == .openForm(title: Copy.Row.answer))
        #expect(!fiveFixed.offersOther && !fiveFixed.allowsCustomInput)

        let emptyFixed = try #require(plan([], allowCustom: false))
        #expect(emptyFixed.layout == .inlineField)
        #expect(emptyFixed.allowsCustomInput && !emptyFixed.offersOther)

        let fourCustom = try #require(plan(["One", "Two", "Three", "Four"], allowCustom: true))
        #expect(fourCustom.layout == .openForm(title: Copy.Row.answer))
        #expect(!fourCustom.offersOther && fourCustom.allowsCustomInput)
    }

    @Test func archiveIsDisabledWhileWorkIsWorking() throws {
        let checking = try session("s1", state: "working", why: "checking", more: ["is_active": false])
        let ready = try session("s2", state: "ready", why: "checked")
        #expect(!ListRowActions.canArchive(checking))
        #expect(ListRowActions.canArchive(ready))
        #expect(ListRowActions.resolve(for: try session("s3", state: "needs_you", why: "secret")) == .secret)
    }

    // MARK: - ListUndo

    @Test func listUndoTracksSixSecondsAndDefersDeleteNotices() throws {
        let t0 = Date(timeIntervalSince1970: 1_000)
        var undo = ListUndo()

        undo.push(sessionID: "s1", title: "Old draft", action: .archive(previous: false), now: t0)
        #expect(undo.current?.summary == Copy.List.undidMove(Copy.List.archivedVerb, "Old draft"))
        #expect(undo.isActive(at: t0.addingTimeInterval(5.9)))
        let archiveExpired = undo.expire(at: t0.addingTimeInterval(6.0))
        #expect(archiveExpired == nil)
        #expect(!undo.isActive)

        undo.push(sessionID: "s2", title: "Copy work", action: .delete(kept: "Kept on disk", note: "In Trash"), now: t0)
        let notYetExpired = undo.expire(at: t0.addingTimeInterval(4.0))
        #expect(notYetExpired == nil)
        let flushed = undo.expire(at: t0.addingTimeInterval(6.0))
        #expect(flushed == ListUndo.Outcome(kept: "Kept on disk", note: "In Trash"))

        undo.push(sessionID: "s3", title: "Saved", action: .delete(kept: "Kept", note: nil), now: t0)
        let startedS3 = undo.beginUndo(at: t0.addingTimeInterval(1.0))
        let s3Entry = try #require(startedS3)
        // Expiration pauses while the undo call is in flight.
        let pausedExpiry = undo.expire(at: t0.addingTimeInterval(10.0))
        #expect(pausedExpiry == nil)
        undo.finishUndo(s3Entry.token)
        #expect(!undo.isActive)

        let displaced = undo.push(sessionID: "s4", title: "First", action: .delete(kept: "Kept first", note: nil), now: t0)
        #expect(displaced.isEmpty)
        let nextDisplaced = undo.push(sessionID: "s5", title: "Second", action: .pin(previous: false), now: t0)
        #expect(nextDisplaced == [ListUndo.Outcome(kept: "Kept first", note: nil)])

        undo.push(sessionID: "s6", title: "Snoozed", action: .later(previous: nil, isOff: false), now: t0)
        #expect(undo.current?.summary == Copy.List.undidMove(Copy.List.laterVerb, "Snoozed"))
        undo.push(sessionID: "s6", title: "Snoozed", action: .later(previous: "2026-12-25T14:00:00Z", isOff: false), now: t0)
        #expect(undo.current?.summary == Copy.List.undidMove(Copy.List.laterVerb, "Snoozed"))
        undo.push(sessionID: "s6", title: "Snoozed", action: .later(previous: "2026-12-25T14:00:00Z", isOff: true), now: t0)
        #expect(undo.current?.summary == Copy.List.undidMove(Copy.List.broughtBackVerb, "Snoozed"))
    }

    @Test func listUndoIsolatesInFlightUndosMergesNoticesAndRejectsExpiredDeadlines() throws {
        let now = Date()
        var undo = ListUndo()

        // Concurrent push while s1 undo is in flight never emits s1's notice or clears s2.
        undo.push(sessionID: "s1", title: "One", action: .delete(kept: "Kept s1", note: nil), now: now)
        let startedS1 = undo.beginUndo(at: now)
        let s1Entry = try #require(startedS1)
        let duringFlight = undo.push(sessionID: "s2", title: "Two", action: .delete(kept: "Kept s2", note: nil), now: now)
        #expect(duringFlight.isEmpty)
        undo.finishUndo(s1Entry.token)
        #expect(undo.current?.sessionID == "s2")
        #expect(undo.isActive(at: now))

        // If a displaced undo fails, its deferred notice is returned without unlocking s2.
        undo.push(sessionID: "s3", title: "Three", action: .delete(kept: "Kept s3", note: nil), now: now)
        let startedS3 = undo.beginUndo(at: now)
        let s3Entry = try #require(startedS3)
        let s4Notices = undo.push(sessionID: "s4", title: "Four", action: .delete(kept: "Kept s4", note: nil), now: now)
        #expect(s4Notices.isEmpty)
        let startedS4 = undo.beginUndo(at: now)
        let s4Entry = try #require(startedS4)
        let failedS3 = undo.failUndo(s3Entry.token)
        #expect(failedS3 == ListUndo.Outcome(kept: "Kept s3", note: nil))
        #expect(undo.current?.token == s4Entry.token)
        #expect(undo.isUndoing)
        undo.finishUndo(s4Entry.token)

        // updateDeleteNotice merges non-nil fields without erasing existing ones.
        undo.push(sessionID: "s5", title: "Five", action: .delete(kept: "Kept at /p", note: nil), now: now)
        undo.updateDeleteNotice(sessionID: "s5", kept: nil, note: "Copy in Trash")
        #expect(undo.current?.deferredDeleteNotice == ListUndo.Outcome(kept: "Kept at /p", note: "Copy in Trash"))
        undo.updateDeleteNotice(sessionID: "s5", kept: nil, note: nil)
        #expect(undo.current?.deferredDeleteNotice == ListUndo.Outcome(kept: "Kept at /p", note: "Copy in Trash"))

        // Already-expired serverDeadline installs no dead entry and flushes displaced + new notices.
        let expired = undo.push(
            sessionID: "s6",
            title: "Six",
            action: .delete(kept: "Kept s6", note: nil),
            now: now,
            serverDeadline: now.addingTimeInterval(-1)
        )
        #expect(!undo.isActive)
        #expect(undo.current == nil)
        #expect(expired == [
            ListUndo.Outcome(kept: "Kept at /p", note: "Copy in Trash"),
            ListUndo.Outcome(kept: "Kept s6", note: nil),
        ])
    }

    // MARK: - PendingChanges

    @Test func pendingChangesSupportsPinLaterAndArchiveOptimistically() throws {
        let base = try Made.session("s1")
        let t1 = Date(timeIntervalSince1970: 2_000)
        var pending = PendingChanges()
        let pinID = pending.add(SessionChanges(pinned: true))
        let laterID = pending.add(SessionChanges(later: "needs_you"))
        let archiveID = pending.add(SessionChanges(archived: true), at: t1)

        let applied = pending.applied(to: base)
        #expect(applied.pinned)
        #expect(applied.laterUntil == "needs_you")
        #expect(applied.isArchived)
        #expect(!applied.isLater)
        #expect(applied.archivedAt == TimestampFormatter.iso(t1))

        // Repeated applications keep the captured timestamp so ordering does not drift.
        let reapplied = pending.applied(to: base)
        #expect(reapplied.archivedAt == applied.archivedAt)
        let s2 = try Made.session("s2", with: ["archived_at": TimestampFormatter.iso(t1.addingTimeInterval(5))])
        #expect(SessionGroups([applied, s2]).archived.map(\.id) == ["s2", "s1"])

        let clearLaterID = pending.add(SessionChanges(later: "off"))
        #expect(pending.applied(to: base).laterUntil == nil)
        pending.remove(clearLaterID)
        #expect(pending.applied(to: base).laterUntil == "needs_you")

        pending.remove(archiveID)
        let unarchived = pending.applied(to: base)
        #expect(!unarchived.isArchived && unarchived.isLater)

        pending.remove(pinID)
        pending.remove(laterID)
        #expect(pending.isEmpty)
        #expect(!pending.applied(to: base).pinned && pending.applied(to: base).laterUntil == nil)
    }

    // MARK: - Decoding new and older helpers

    @Test func pendingWorkAndSessionResponsesDecodeNewAndOlderHelpers() throws {
        let newerPending = try Made.decode(PendingWork.self, [
            "approvals": [],
            "questions": [],
            "same_in_project": [
                "a1": [["id": "a2", "session_id": "s2", "title": "Auth fix"]],
            ],
        ])
        #expect(newerPending.sameInProject["a1"] == [PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix")])

        let partialPending = try Made.decode(PendingWork.self, [
            "approvals": [],
            "questions": [],
            "same_in_project": [
                "a1": [["id": "a2", "session_id": "s2", "title": "Auth fix"]],
                "a2": [
                    ["id": "a3", "session_id": "s3", "title": "Valid"],
                    ["id": "a4", "session_id": NSNull(), "title": "Bad"],
                ],
                "a8": [["title": "Missing id"]],
                "a9": "not-an-array",
            ],
        ])
        #expect(partialPending.sameInProject["a1"] == [PendingWork.SameCommand(id: "a2", sessionID: "s2", title: "Auth fix")])
        #expect(partialPending.sameInProject["a2"] == [PendingWork.SameCommand(id: "a3", sessionID: "s3", title: "Valid")])
        #expect(partialPending.sameInProject["a8"] == nil)
        #expect(partialPending.sameInProject["a9"] == nil)

        let olderPending = try Made.decode(PendingWork.self, ["approvals": [], "questions": []])
        #expect(olderPending.sameInProject.isEmpty)

        let askedNew = try Made.decode(Work.Asked.self, ["kind": "approval", "id": "a1", "same_count": 3])
        #expect(askedNew.sameCount == 3)
        let askedOld = try Made.decode(Work.Asked.self, ["kind": "approval", "id": "a1"])
        #expect(askedOld.sameCount == 0)

        let listNew = try Made.decode(SessionsResponse.self, ["sessions": [], "archived_count": 9, "has_more": true])
        #expect(listNew.archivedCount == 9 && listNew.hasMore == true && listNew.supportsOrganization)
        let listOld = try Made.decode(SessionsResponse.self, ["sessions": []])
        #expect(listOld.archivedCount == nil && listOld.hasMore == nil && !listOld.supportsOrganization)

        let oldSession = try Made.session("s1")
        #expect(!oldSession.pinned && !oldSession.isLater && !oldSession.isArchived)
        #expect(oldSession.effectiveProjectPath == oldSession.workspacePath)

        let delNew = try Made.decode(DeleteSessionResponse.self, ["deleted": true, "undo_until": "2026-12-25T18:00:10Z"])
        #expect(delNew.undoUntil == "2026-12-25T18:00:10Z")
        let delOld = try Made.decode(DeleteSessionResponse.self, ["deleted": true])
        #expect(delOld.undoUntil == nil)

        let patch = try JSONEncoder().encode(UpdateSessionRequest(pinned: true, later: "off", archived: false))
        let object = try #require(JSONSerialization.jsonObject(with: patch) as? [String: Any])
        #expect(object["pinned"] as? Bool == true)
        #expect(object["later"] as? String == "off")
        #expect(object["archived"] as? Bool == false)
    }

    // MARK: - TranscriptWindow.reveal & PageEnd.pauseFollowing

    @Test func transcriptWindowRevealExpandsToIndexAndStaysBounded() {
        var window = TranscriptWindow()
        #expect(window.hidden(of: 200) == 140)
        window.reveal(index: 160, of: 200)
        #expect(window.hidden(of: 200) == 140)
        window.reveal(index: 50, of: 200)
        #expect(window.hidden(of: 200) == 50)
        window.changed(count: 210, isAtEnd: false)
        #expect(window.hidden(of: 210) == 50)
        window.reveal(index: -3, of: 210)
        #expect(window.hidden(of: 210) == 0)
        window.reveal(index: 5, of: 0)
        #expect(window.hidden(of: 0) == 0)
    }

    @Test @MainActor func pauseFollowingStopsStickingToEnd() {
        var following = Following()
        following.moved(to: 1000, start: 0, end: 1000, byHand: false)
        #expect(following.isOn)
        following.pause()
        #expect(!following.isOn && following.isPaused)
        // Programmatic callbacks at the bottom or before layout do not re-enable following.
        following.moved(to: 1000, start: 0, end: 1000, byHand: false)
        following.moved(to: 0, start: 0, end: 4, byHand: false)
        #expect(!following.isOn && following.isPaused)
        #expect(following.correction(offset: 1000, start: 0, end: 1400, byHand: false) == nil)
        // Scrolling back down by hand to the end resumes following.
        following.moved(to: 1380, start: 0, end: 1400, byHand: true)
        #expect(following.isOn && !following.isPaused)

        let end = PageEnd()
        var window = TranscriptWindow()
        #expect(end.isAtEnd && end.isFollowing)
        end.pauseFollowing()
        // Updates synchronously so TranscriptWindow.changed keeps the revealed hit.
        #expect(!end.isAtEnd && !end.isFollowing)
        window.reveal(index: 10, of: 200)
        window.changed(count: 200, isAtEnd: end.isAtEnd)
        #expect(window.hidden(of: 200) == 10)
    }

    @Test @MainActor func pauseFollowingIgnoresProgrammaticMovesAndSettlesShortPages() {
        @MainActor
        final class FakePage: PageEnd.Page {
            var offset: CGFloat = 500
            var start: CGFloat = 0
            var end: CGFloat = 1000
            var height: CGFloat = 400
            var length: CGFloat = 1400
            var isHeld = false
            var isProgrammaticScroll = false
            var onMove: (Bool) -> Void = { _ in }
            var onResize: () -> Void = {}
            func halt() {}
            func roll(to offset: CGFloat) { self.offset = offset }
        }

        let page = FakePage()
        let end = PageEnd()
        end.attach(page)
        end.pauseFollowing()
        #expect(end.isProgrammaticScroll && page.isProgrammaticScroll)
        #expect(!end.isFollowing && !end.isAtEnd)

        // Simulates ScrollViewReader moving bounds near the bottom while clipMoved passes byHand: true.
        page.offset = 970
        page.onMove(true)
        #expect(!end.isFollowing && !end.isAtEnd)

        // Real user scrolling during the jump cancels the guard and resumes following at the end.
        page.isHeld = true
        page.offset = 985
        page.onMove(true)
        #expect(!end.isProgrammaticScroll && !page.isProgrammaticScroll)
        #expect(end.isFollowing)

        // After settling on a short conversation, pauseFollowing clears so "Go to end" disappears.
        page.isHeld = false
        page.offset = 0
        page.end = 4
        end.pauseFollowing()
        #expect(!end.isFollowing && !end.isAtEnd)
        end.endProgrammaticScroll()
        #expect(end.isFollowing && end.isAtEnd)
    }
}
