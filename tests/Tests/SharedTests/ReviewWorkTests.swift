import Foundation
import Testing
@testable import Shared

struct ReviewWorkTests {
    // MARK: - Review models

    @Test func reviewModelsDecodeFromContractJSON() throws {
        let finding = try Made.decode(GuardFinding.self, [
            "id": "g1",
            "path": "auth.test.ts",
            "name": "test_valid_date",
            "kind": "always_true",
            "clear": true,
            "before_line": 42,
            "after_line": 42,
            "fact": "The new check can pass independently of the result.",
            "before": "expect(valid).toBe(true)",
            "after": "expect(true).toBe(true)",
        ])
        #expect(finding.id == "g1")
        #expect(finding.clear)
        #expect(finding.line == 42)
        #expect(try JSONDecoder().decode(GuardFinding.self, from: JSONEncoder().encode(finding)) == finding)

        let readFirst = try Made.decode(ReadFirst.self, [
            "total": 420,
            "places": [[
                "path": "package.json",
                "first": 12,
                "last": 14,
                "reason": "New package added",
                "facts": [["reason": "New package added", "weight": 25]],
                "weight": 26,
                "side": "head",
            ]],
            "folded": [["path": "parse.py", "lines": 18, "why": "moved", "detail": ""]],
            "touches": [
                ["kind": "package", "path": "package.json", "line": 12, "detail": "2 new packages", "callers": []],
                ["kind": "package", "path": "package.json", "line": 18, "detail": "1 new package", "callers": []],
                ["kind": "auth", "path": "auth.ts", "line": 9, "detail": "Token check", "callers": ["api.ts"]],
            ],
        ])
        #expect(readFirst.total == 420)
        #expect(readFirst.places.count == 1)
        #expect(readFirst.folded.first?.why == "moved")
        #expect(readFirst.touchLabels == [Copy.Review.packages, Copy.Review.auth])
        #expect(try JSONDecoder().decode(ReadFirst.self, from: JSONEncoder().encode(readFirst)) == readFirst)

        let review = try Made.decode(ChangeReview.self, [
            "state": "done",
            "agent_id": "claude",
            "tree": "9f2a1c",
            "is_stale": false,
            "summary": "Matches goal except empty dates silently return null.",
            "notes": [["path": "importer.py", "line": 88, "kind": "gap", "text": "Empty date skips the error check."]],
        ])
        #expect(review.state == .done)
        #expect(!review.isOutOfDate(for: "9f2a1c"))
        #expect(review.isOutOfDate(for: "other"))
        #expect(review.notes.first?.line == 88)
        #expect(try JSONDecoder().decode(ChangeReview.self, from: JSONEncoder().encode(review)) == review)

        let comment = try Made.decode(LineComment.self, [
            "id": "c1",
            "path": "auth.test.ts",
            "line": 42,
            "side": "new",
            "excerpt": "expect(true).toBe(true)",
            "body": "Restore the real assertion",
            "created_at": "2026-12-25T17:42:00Z",
        ])
        #expect(comment.side == .new)
        #expect(comment.sentInMessageID == nil)
        #expect(try JSONDecoder().decode(LineComment.self, from: JSONEncoder().encode(comment)) == comment)
    }

    @Test func reviewModelsDecodeKindly() throws {
        let finding = try Made.decode(GuardFinding.self, [
            "path": "auth.test.ts",
            "name": NSNull(),
            "clear": "yes",
            "after_line": 10,
        ])
        #expect(!finding.clear)
        #expect(finding.name == "")
        #expect(finding.line == 10)
        #expect(!finding.id.isEmpty)

        let readFirst = try Made.decode(ReadFirst.self, [
            "total": "many",
            "places": [42, ["path": "a.swift", "first": 7, "facts": [true, ["reason": "Risky", "weight": 5]]]],
            "folded": [["why": "no path"], ["path": "lock.json"]],
            "touches": ["bad", ["path": "db.py", "kind": "database"]],
        ])
        #expect(readFirst.total == 0)
        #expect(readFirst.places.count == 1)
        #expect(readFirst.places[0].last == 7)
        #expect(readFirst.places[0].facts == [ReadFirst.Fact(reason: "Risky", weight: 5)])
        #expect(readFirst.folded.map(\.path) == ["lock.json"])
        #expect(readFirst.touchLabels == [Copy.Review.database])

        let review = try Made.decode(ChangeReview.self, [
            "state": "mystery",
            "is_stale": "nope",
            "notes": [1, ["path": "a.swift", "line": "x", "text": "Look here"]],
        ])
        #expect(review.state == .idle)
        #expect(!review.isStale)
        #expect(review.notes.count == 1)
        #expect(review.notes[0].line == nil)
        #expect(review.isOutOfDate(for: nil) == false)

        let stale = try Made.decode(ChangeReview.self, ["state": "done", "is_stale": true, "tree": "abc"])
        #expect(stale.isOutOfDate(for: "abc"))

        let comment = try Made.decode(LineComment.self, [
            "id": "c2",
            "path": "a.swift",
            "side": "middle",
            "body": "Check this",
        ])
        #expect(comment.side == .new)
        #expect(comment.excerpt == "")
    }

    @Test func reviewOrderPrioritizesBlockedAndDropsFineBelowFlagged() {
        let blockedAndFine = ChangedFileItem(path: "auth.test.ts", status: "M", isFine: true)
        let flagged = ChangedFileItem(path: "db.py", status: "M")
        let other = ChangedFileItem(path: "notes.md", status: "M")
        let fine = ChangedFileItem(path: "package.json", status: "M", isFine: true)
        let folded = ChangedFileItem(path: "parse.py", status: "M")

        let findings = [GuardFinding(id: "g1", path: "auth.test.ts", clear: true)]
        let readFirst = ReadFirst(
            total: 40,
            places: [ReadFirst.Place(path: "db.py", first: 3, last: 3)],
            folded: [ReadFirst.Folded(path: "parse.py", lines: 18, why: "moved")],
            touches: [ReadFirst.Touch(kind: "package", path: "package.json", line: 2)]
        )

        let sorted = ReviewOrder.sort(
            [folded, fine, other, flagged, blockedAndFine],
            guardFindings: findings,
            readFirst: readFirst
        )
        #expect(sorted.map(\.path) == ["auth.test.ts", "db.py", "notes.md", "package.json", "parse.py"])
    }

    // MARK: - Agreed models

    @Test func agreedModelsDecodeAndPreserveRevision() throws {
        let agreed = try Made.decode(Agreed.self, [
            "goal": "Keep dates before 1970",
            "decisions": ["Use ISO-8601 strings in CSV"],
            "boundaries": ["Keep existing tests unchanged"],
            "checks": ["pytest"],
            "revision": 2,
            "updated_at": "2026-12-25T17:40:02Z",
            "failed_tries": [[
                "id": "ft1",
                "at": "2026-12-25T17:38:10Z",
                "agent_id": "codex",
                "summary": "Changed parser to int timestamps",
                "reason": "2 of 34 checks failed",
                "files": ["importer.py"],
                "kind": "check",
            ]],
        ])
        #expect(agreed.boundaries == ["Keep existing tests unchanged"])
        #expect(agreed.revision == 2)
        #expect(agreed.failedTries.count == 1)
        #expect(agreed.failedTries[0].agentID == "codex")
        #expect(try JSONDecoder().decode(Agreed.self, from: JSONEncoder().encode(agreed)) == agreed)

        let partial = try Made.decode(Agreed.self, [
            "goal": NSNull(),
            "decisions": ["ok", 42],
            "failed_tries": ["bad", ["id": "ft2", "summary": "Retried", "files": ["a.py", 9]]],
        ])
        #expect(partial.goal == "")
        #expect(partial.decisions == ["ok"])
        #expect(partial.boundaries.isEmpty)
        #expect(partial.revision == 1)
        #expect(partial.failedTries.count == 1)
        #expect(partial.failedTries[0].files == ["a.py"])

        let zero = try Made.decode(Agreed.self, ["revision": 0])
        #expect(zero.revision == 0)
        #expect(zero.isEmpty)

        let update = AgreedUpdate(goal: "New goal", revision: 2, clearFailedTryID: "ft1")
        let encoded = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(update)) as? [String: Any])
        #expect(encoded["goal"] as? String == "New goal")
        #expect(encoded["revision"] as? Int == 2)
        #expect(encoded["clear_failed_try_id"] as? String == "ft1")
        #expect(encoded["boundaries"] == nil)
    }

    // MARK: - Parts and changes response

    @Test func partsBindOnlyToServerPartIDs() throws {
        let part = try Made.decode(FilePart.self, [
            "id": "h7f9",
            "header": "@@ -40,5 +40,5 @@",
            "old_start": 40,
            "old_count": 5,
            "new_start": 40,
            "new_count": 5,
            "excluded": false,
        ])
        let file = ChangedFileItem(path: "auth.test.ts", status: "M", diff: "", contentHash: "a1b2c3", isFine: false, parts: [part])
        let target = try #require(PartActionTarget(file: file, part: part))
        #expect(target.partID == "h7f9")
        #expect(target.canUndo)

        let foreign = FilePart(id: "stop-0")
        #expect(PartActionTarget(file: file, part: foreign) == nil)

        let empty = FilePart(id: "")
        #expect(PartActionTarget(file: ChangedFileItem(path: "a.swift", status: "M", parts: [empty]), part: empty) == nil)

        let noHash = ChangedFileItem(path: "auth.test.ts", status: "M", parts: [part])
        let noHashTarget = try #require(PartActionTarget(file: noHash, part: part))
        #expect(!noHashTarget.canUndo)

        let include = try Made.decode(PartIncludeResponse.self, [
            "excluded_parts": ["a.swift": ["h1", 5], "b.swift": "invalid"],
        ])
        #expect(include.excludedParts == ["a.swift": ["h1"]])

        let undo = try Made.decode(PartUndoResponse.self, [
            "undo_ref": "part-u1",
            "files": [["path": "a.swift", "status": "M", "parts": [["header": "missing id"], ["id": "h2"]]]],
        ])
        #expect(undo.undoRef == "part-u1")
        #expect(undo.files.first?.parts.map(\.id) == ["h2"])

        let fine = try Made.decode(FineMarkResponse.self, ["path": "a.swift", "is_fine": true, "content_hash": "hash1"])
        #expect(fine.isFine)
        #expect(fine.contentHash == "hash1")
    }

    @Test func workspaceChangesDecodesOldAndNewPayloads() throws {
        let old = try Made.decode(WorkspaceChangesResponse.self, [
            "is_git_repo": true,
            "branch": "main",
            "files": [["path": "a.swift", "status": "M", "diff": ""]],
        ])
        #expect(old.tree == nil)
        #expect(old.guardFindings.isEmpty)
        #expect(old.readFirst == nil)
        #expect(old.review == nil)
        #expect(old.comments.isEmpty)
        #expect(old.files[0].isFine == nil)
        #expect(old.files[0].contentHash == nil)
        #expect(old.files[0].parts.isEmpty)

        let full = try Made.decode(WorkspaceChangesResponse.self, [
            "is_git_repo": true,
            "branch": "feat",
            "tree": "9f2a1c",
            "guard_findings": [["id": "g1", "path": "auth.test.ts", "clear": true]],
            "read_first": ["total": 12, "places": [], "folded": [], "touches": []],
            "review": ["state": "running", "agent_id": "claude", "tree": "9f2a1c", "is_stale": false],
            "comments": [["id": "c1", "path": "auth.test.ts", "line": 42, "side": "new", "body": "Fix it"]],
            "files": [[
                "path": "auth.test.ts",
                "status": "M",
                "diff": "",
                "content_hash": "abc",
                "is_fine": false,
                "parts": [["id": "p1", "header": "@@ -1,2 +1,2 @@", "old_start": 1, "old_count": 2, "new_start": 1, "new_count": 2, "excluded": true]],
            ]],
        ])
        #expect(full.tree == "9f2a1c")
        #expect(full.guardFindings.count == 1)
        #expect(full.readFirst?.total == 12)
        #expect(full.review?.state == .running)
        #expect(full.comments.count == 1)
        #expect(full.files[0].contentHash == "abc")
        #expect(full.files[0].isFine == false)
        #expect(full.files[0].parts.first?.excluded == true)
    }

    // MARK: - ChecksList and ChecksWords

    @Test func checkListDecodesKindlyAndClampsRounds() throws {
        let old = try Made.decode(CheckList.self, ["checks": [], "by_itself": true])
        #expect(old.rounds == 3)
        #expect(old.guardFindings.isEmpty)

        let high = try Made.decode(CheckList.self, [
            "rounds": 9,
            "guard_findings": [7, ["id": "g1", "path": "t.py", "clear": true]],
        ])
        #expect(high.rounds == 3)
        #expect(high.guardFindings.map(\.id) == ["g1"])

        let low = try Made.decode(CheckList.self, ["rounds": -2])
        #expect(low.rounds == 0)
    }

    @Test func checksWordsReportsBlockedBeforePassed() {
        let passed = Check(
            id: "pytest",
            name: "pytest",
            isChosen: true,
            result: Check.Result(state: .passed, passed: 34, failed: 0)
        )
        let clear = GuardFinding(id: "g1", path: "auth.test.ts", clear: true, fact: "Removed assertion.")
        let warning = GuardFinding(id: "g2", path: "auth.test.ts", clear: false, fact: "Check changed.")

        let blockedByFinding = ChecksWords(
            CheckList(checks: [passed], guardFindings: [clear]),
            work: Work.Checks(state: .passed, passed: 34),
            project: "harbor-api"
        )
        // isBlocked distinguishes .blocked from .failed until piece 7a adds a distinct Stage case.
        #expect(blockedByFinding.stage == .blocked)
        #expect(blockedByFinding.isBlocked)
        #expect(blockedByFinding.title == Copy.Checks.blocked(1))
        #expect(blockedByFinding.note == "Removed assertion.")

        let blockedByWork = ChecksWords(
            CheckList(checks: [passed]),
            work: Work.Checks(state: .passed, passed: 34, guardBlocked: 2),
            project: "harbor-api"
        )
        #expect(blockedByWork.stage == .blocked)
        #expect(blockedByWork.isBlocked)
        #expect(blockedByWork.title == Copy.Checks.blocked(2))

        let warnedOnly = ChecksWords(
            CheckList(checks: [passed], guardFindings: [warning]),
            work: Work.Checks(state: .passed, passed: 34),
            project: "harbor-api"
        )
        #expect(warnedOnly.stage == .passed)
        #expect(warnedOnly.title == Copy.Changes.guardFindings)
        #expect(!warnedOnly.isBlocked)

        let running = ChecksWords(
            CheckList(checks: [passed], guardFindings: [clear]),
            work: Work.Checks(state: .running, name: "pytest", guardBlocked: 1),
            project: "harbor-api"
        )
        #expect(running.stage == .running)
        #expect(!running.isBlocked)

        let staleWork = ChecksWords(
            CheckList(checks: [passed], guardFindings: [clear]),
            work: Work.Checks(state: .old, guardBlocked: 0),
            project: "harbor-api"
        )
        #expect(staleWork.stage == .old)
        #expect(!staleWork.isBlocked)

        let staleCheck = Check(
            id: "pytest",
            name: "pytest",
            isChosen: true,
            result: Check.Result(state: .passed, isOld: true, passed: 34, failed: 0)
        )
        let staleWithoutWork = ChecksWords(
            CheckList(checks: [staleCheck], guardFindings: [clear]),
            work: nil,
            project: "harbor-api"
        )
        #expect(staleWithoutWork.stage == .old)
        #expect(!staleWithoutWork.isBlocked)

        let staleButStillBlocked = ChecksWords(
            CheckList(checks: [passed], guardFindings: [clear]),
            work: Work.Checks(state: .old, guardBlocked: 1),
            project: "harbor-api"
        )
        #expect(staleButStillBlocked.stage == .blocked)
        #expect(staleButStillBlocked.isBlocked)
    }

    @Test func workFactKeepsActiveAndStaleStatesOverGuardBlocked() throws {
        func checksFact(_ state: String, guardBlocked: Int = 2, moreMain: [String: Any] = ["state": "open", "branch": "main"]) throws -> [WorkFact] {
            let work = try Made.work("working", "checking", "", [
                "changes": ["files": 1, "added": 2, "removed": 0],
                "checks": ["state": state, "passed": 10, "guard_blocked": guardBlocked],
                "clash": ["state": "none"],
                "main": moreMain,
            ])
            return WorkFact.all(work)
        }

        #expect(try checksFact("waiting").first { $0.id == "checks" }?.words == .text(Copy.Fact.checksWait))
        #expect(try checksFact("running").first { $0.id == "checks" }?.words == .text(Copy.Fact.checksRun))
        #expect(try checksFact("old").first { $0.id == "checks" }?.words == .text(Copy.Fact.notChecked))

        let looking = try checksFact("looking").first { $0.id == "checks" }
        #expect(looking?.words == .text(Copy.Fact.looksForChecks))
        #expect(looking?.isOpen == true)

        let collapsed = try checksFact("looking", moreMain: ["state": "looking", "branch": "main"])
        #expect(collapsed.last?.words == .text(Copy.Fact.looksAtTheRest))

        for settled in ["passed", "failed", "stopped", "none"] {
            let fact = try checksFact(settled).first { $0.id == "checks" }
            #expect(fact?.words == .text(Copy.Fact.guardBlocked(2)))
            #expect(fact?.tone == .bad)
        }
    }

    @Test func commentPathEncodesOnceAndRejectsUnsafeIDs() throws {
        #expect(try APIClient.commentPath(sessionID: "s1", commentID: "c1") == "/api/sessions/s1/comments/c1")
        for (id, expected) in [
            ("c 1", "/api/sessions/s1/comments/c%201"),
            ("c#1", "/api/sessions/s1/comments/c%231"),
            ("c?1", "/api/sessions/s1/comments/c%3F1"),
            ("c%1", "/api/sessions/s1/comments/c%251"),
        ] {
            var parts = URLComponents()
            parts.path = try APIClient.commentPath(sessionID: "s1", commentID: id)
            #expect(parts.string == expected)
        }
        for bad in ["", ".", "..", "c/1", "/leading", "a/b"] {
            #expect(throws: APIError.self) {
                try APIClient.commentPath(sessionID: "s1", commentID: bad)
            }
        }
    }

    @MainActor
    @Test func agreedWorkRefreshesAfterConflictAndIgnoresStaleLook() async throws {
        let helper = FakeAgreedHelper()
        let work = AgreedWork(sessionID: "s1", client: helper)
        let rev2 = Agreed(goal: "Rev 2", revision: 2)
        let rev3 = Agreed(goal: "Rev 3", revision: 3)

        helper.fetchHandlers = [{ rev2 }, { rev3 }]
        await work.look()
        #expect(work.agreed?.revision == 2)

        helper.updateHandlers = [
            { _ in throw APIError.serverError(statusCode: 409, message: "Revision conflict") },
            { _ in Agreed(goal: "Rev 3", revision: 4) },
        ]
        let didSave = await work.save(AgreedUpdate(goal: "Draft", revision: 2))
        #expect(!didSave)
        #expect(work.agreed?.revision == 3)
        #expect(work.problem == "Revision conflict")

        let didClear = await work.clearFailedTry(id: "ft1")
        #expect(didClear)
        #expect(helper.recordedUpdates.last?.revision == 3)
        #expect(work.agreed?.revision == 4)

        // A slow look() returning rev 1 must not overwrite a newer save() returning rev 2.
        let staleLookGate = Gate<Agreed>()
        let raceHelper = FakeAgreedHelper()
        let raceWork = AgreedWork(sessionID: "s1", client: raceHelper)
        raceHelper.fetchHandlers = [{ try await staleLookGate.wait() }]
        raceHelper.updateHandlers = [{ _ in Agreed(goal: "New", revision: 2) }]

        let lookTask = Task { await raceWork.look() }
        await staleLookGate.untilEntered()
        let saved = await raceWork.save(AgreedUpdate(goal: "New", revision: 1))
        #expect(saved)
        staleLookGate.resume(Agreed(goal: "Old", revision: 1))
        await lookTask.value
        #expect(raceWork.agreed?.revision == 2)
        #expect(raceWork.agreed?.goal == "New")

        // Out-of-order overlapping look() calls must keep the newer response.
        let firstGate = Gate<Agreed>()
        let secondGate = Gate<Agreed>()
        let overlapHelper = FakeAgreedHelper()
        let overlapWork = AgreedWork(sessionID: "s1", client: overlapHelper)
        overlapHelper.fetchHandlers = [
            { try await firstGate.wait() },
            { try await secondGate.wait() },
        ]

        let firstLook = Task { await overlapWork.look() }
        await firstGate.untilEntered()
        let secondLook = Task { await overlapWork.look() }
        await secondGate.untilEntered()
        secondGate.resume(Agreed(goal: "Second", revision: 5))
        await secondLook.value
        firstGate.resume(Agreed(goal: "First", revision: 4))
        await firstLook.value
        #expect(overlapWork.agreed?.revision == 5)
        #expect(overlapWork.agreed?.goal == "Second")
    }

    @MainActor
    @Test func checksWorkSetRoundsHandlesOutOfOrderAndCancellation() async {
        let client = APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:8765", token: "t"))
        let socket = SessionSocket(sessionID: "s1", apiClient: client)

        // Newer success must survive an older failure.
        let helper1 = FakeChecksHelper(initial: CheckList(rounds: 3))
        let checks1 = ChecksWork(socket: socket, client: helper1)
        await checks1.look()
        let firstGate = Gate<Void>()
        let secondGate = Gate<Void>()
        helper1.roundHandlers = [
            { _ in try await firstGate.wait() },
            { _ in try await secondGate.wait() },
        ]
        let t1 = Task { await checks1.setRounds(1, project: "/p") }
        await firstGate.untilEntered()
        let t2 = Task { await checks1.setRounds(2, project: "/p") }
        await secondGate.untilEntered()
        secondGate.resume(())
        await t2.value
        firstGate.fail(APIError.networkError("down"))
        await t1.value
        #expect(checks1.list?.rounds == 2)

        // Earlier success becomes the rollback target if the newer call fails.
        let helper2 = FakeChecksHelper(initial: CheckList(rounds: 3))
        let checks2 = ChecksWork(socket: socket, client: helper2)
        await checks2.look()
        let g2a = Gate<Void>()
        let g2b = Gate<Void>()
        helper2.roundHandlers = [
            { _ in try await g2a.wait() },
            { _ in try await g2b.wait() },
        ]
        let u1 = Task { await checks2.setRounds(1, project: "/p") }
        await g2a.untilEntered()
        let u2 = Task { await checks2.setRounds(2, project: "/p") }
        await g2b.untilEntered()
        g2a.resume(())
        await u1.value
        g2b.fail(APIError.networkError("down"))
        await u2.value
        #expect(checks2.list?.rounds == 1)

        // Cancelling the latest setRounds must revert the unconfirmed value.
        let helper3 = FakeChecksHelper(initial: CheckList(rounds: 3))
        let checks3 = ChecksWork(socket: socket, client: helper3)
        await checks3.look()
        let cancelGate = Gate<Void>()
        helper3.roundHandlers = [{ _ in try await cancelGate.waitCancellable() }]
        let cancelled = Task { await checks3.setRounds(0, project: "/p") }
        await cancelGate.untilEntered()
        #expect(checks3.list?.rounds == 0)
        cancelled.cancel()
        await cancelled.value
        #expect(checks3.list?.rounds == 3)
        #expect(checks3.problem == nil)
    }

    // MARK: - Work, Asked, ChatMessage, ServerEvent

    @Test func workFactsAndReasonsHandleGuardAndRounds() throws {
        let bent = try Made.work("needs_you", "tests_bent", "Stopped: 2 checks removed in auth.test.ts", [
            "changes": ["files": 2, "added": 4, "removed": 1],
            "checks": [
                "state": "failed",
                "passed": 32,
                "failed": 0,
                "guard_blocked": 2,
                "guard_warned": 1,
                "fix_round": 2,
                "fix_rounds": 3,
            ],
        ])
        #expect(bent.reason == .testsBent)
        let row = try #require(WorkRow(bent, now: .init(run: .fresh)))
        #expect(row.mark == .failed)
        #expect(row.line == bent.line)
        #expect(bent.mark == .waiting)
        #expect(bent.opens == .checks)
        #expect(bent.checks?.guardBlocked == 2)
        #expect(bent.checks?.guardWarned == 1)
        #expect(bent.checks?.fixRound == 2)
        #expect(bent.checks?.fixRounds == 3)

        let fact = try #require(WorkFact.all(bent).first { $0.id == "checks" })
        #expect(fact.words == .text(Copy.Fact.guardBlocked(2)))
        #expect(fact.tone == .bad)
        #expect(fact.opens == .checks)

        let exhausted = try Made.work("needs_you", "rounds_exhausted", "2 of 34 checks failed after 3 rounds")
        #expect(exhausted.reason == .roundsExhausted)
        #expect(exhausted.opens == .checks)

        let oldChecks = try Made.decode(Work.Checks.self, ["state": "passed", "passed": 10])
        #expect(oldChecks.guardBlocked == 0)
        #expect(oldChecks.guardWarned == 0)
        #expect(oldChecks.fixRound == 0)
        #expect(oldChecks.fixRounds == 3)
    }

    @Test func askedChatMessageAndReviewEventDecodeKindly() throws {
        let autoAsked = try Made.decode(Asked.self, [
            "do": "fix_checks",
            "round": 2,
            "of_rounds": 3,
            "auto": true,
        ])
        #expect(autoAsked.auto)
        #expect(autoAsked.line == "Asked agent to fix failed checks, round 2 of 3")

        let oldAsked = try Made.decode(Asked.self, ["do": "fix_checks"])
        #expect(!oldAsked.auto)
        #expect(oldAsked.round == nil)
        #expect(oldAsked.line == Copy.Asked.fixChecks)

        let msg = try Made.decode(ChatMessage.self, [
            "id": "m1",
            "role": "user",
            "content": "Fix it",
            "comments": [123, ["id": "c1", "path": "importer.py", "line": 8, "side": "new", "body": "Raise here"]],
        ])
        #expect(msg.comments.count == 1)
        #expect(msg.comments[0].id == "c1")

        let oldMsg = try Made.decode(ChatMessage.self, ["id": "m2", "role": "user", "content": "Hi"])
        #expect(oldMsg.comments.isEmpty)

        let event = try Made.decode(ServerEvent.self, [
            "type": "review_updated",
            "review": ["state": "running", "agent_id": "claude", "tree": "9f2a1c", "is_stale": false, "summary": "", "notes": []],
        ])
        if case let .reviewUpdated(review) = event {
            #expect(review.state == .running)
            #expect(review.agentID == "claude")
            #expect(review.tree == "9f2a1c")
        } else {
            Issue.record("Expected reviewUpdated event")
        }
    }

    // MARK: - Shared transcript view logic

    @Test func checksGuardSectionOrdersClearFirstAndCapsAtTwenty() {
        let warnings = (0..<25).map { GuardFinding(id: "w\($0)", path: "test_\($0).py", clear: false) }
        let clears = [
            GuardFinding(id: "c1", path: "auth.test.ts", clear: true, before: "expect(ok).toBe(true)", after: "expect(true).toBe(true)", fact: "Weakened."),
            GuardFinding(id: "c2", path: "date.test.ts", clear: true),
        ]

        let capped = ChecksGuardSection(findings: warnings + clears)
        #expect(capped.hasClear)
        #expect(capped.visible.count == 20)
        #expect(capped.hiddenCount == 7)
        #expect(capped.visible.prefix(2).map(\.id) == ["c1", "c2"])

        let expanded = ChecksGuardSection(findings: warnings + clears, showsAll: true)
        #expect(expanded.visible.count == 27)
        #expect(expanded.hiddenCount == 0)
        #expect(expanded.ordered.first?.clear == true)
        #expect(expanded.ordered.last?.clear == false)

        let warningsOnly = ChecksGuardSection(findings: Array(warnings.prefix(2)))
        #expect(!warningsOnly.hasClear)
        #expect(!warningsOnly.isEmpty)

        #expect(CheckRoundsOptions.all == [0, 3])
        #expect(CheckRoundsOptions.clamp(-1) == 0)
        #expect(CheckRoundsOptions.clamp(2) == 3)
        #expect(CheckRoundsOptions.clamp(8) == 3)
        #expect(CheckRoundsOptions.label(3) == "On")
        #expect(CheckRoundsOptions.label(0) == "Off")
    }

    @Test func askedSeparatorFormatsAutoFixRounds() {
        let auto = AskedSeparator(Asked(step: "fix_checks", round: 2, ofRounds: 3, auto: true))
        #expect(auto.isAutoFixRound)
        #expect(auto.line == Copy.Asked.fixChecksAuto(round: 2, of: 3))

        let first = AskedSeparator(Asked(step: "fix_checks", round: 1, ofRounds: 3, auto: true))
        #expect(first.isAutoFixRound)
        #expect(first.line == "Asked agent to fix failed checks, round 1 of 3")

        let manualWithRounds = AskedSeparator(Asked(step: "fix_checks", round: 2, ofRounds: 3, auto: false))
        #expect(!manualWithRounds.isAutoFixRound)
        #expect(manualWithRounds.line == Asked(step: "fix_checks", round: 2, ofRounds: 3, auto: false).line)

        let manual = AskedSeparator(Asked(step: "fix_checks"))
        #expect(!manual.isAutoFixRound)
        #expect(manual.line == Copy.Asked.fixChecks)

        let missingTotal = AskedSeparator(Asked(step: "fix_checks", round: 2, ofRounds: nil, auto: true))
        // Fixing has no set number of rounds, so none is named.
        #expect(missingTotal.isAutoFixRound)
        #expect(missingTotal.line == "Asked agent to fix failed checks, round 2")

        let clash = AskedSeparator(Asked(step: "fix_clash", branch: "main"))
        #expect(!clash.isAutoFixRound)
        #expect(clash.line == Copy.Asked.fixClash("main"))
    }

    @Test func quickQuestionAnswersCapAtThreeAndRequireQuestionState() throws {
        let question = Made.question(options: ["ISO 8601", " ", "Day first", "Month first", "Unix timestamp"])
        let waiting = try Made.work("needs_you", "question", "Which date format?")
        let failed = try Made.work("needs_you", "checks_failed", "2 checks failed")

        #expect(QuickQuestionAnswers.options(from: question, work: waiting) == ["ISO 8601", "Day first", "Month first"])
        #expect(QuickQuestionAnswers.options(from: question, work: nil) == ["ISO 8601", "Day first", "Month first"])
        #expect(QuickQuestionAnswers.options(from: question, work: failed).isEmpty)
        #expect(QuickQuestionAnswers.options(from: ["Yes", "Yes", "No"]) == ["Yes", "No"])

        let questionRow = try #require(WorkRow(
            waiting, now: .init(run: .waiting(.answer), approval: nil, question: question)
        ))
        let approvalRow = try #require(WorkRow(
            waiting, now: .init(run: .waiting(.approval), approval: Made.command("pytest"), question: question, isInSight: true)
        ))
        let lookRow = try #require(WorkRow(
            waiting, now: .init(run: .waiting(.approval), approval: Made.command("pytest"), question: question, isInSight: false)
        ))
        #expect(QuickQuestionAnswers.shown(for: questionRow, options: ["Yes", "No"], hasHandler: true) == ["Yes", "No"])
        #expect(QuickQuestionAnswers.shown(for: questionRow, options: ["Yes", "No"], hasHandler: false).isEmpty)
        #expect(QuickQuestionAnswers.shown(for: approvalRow, options: ["Yes", "No"], hasHandler: true).isEmpty)
        #expect(QuickQuestionAnswers.shown(for: lookRow, options: ["Yes", "No"], hasHandler: true).isEmpty)

        let longFirst = UserQuestion(
            id: "q2", sessionID: "s1", toolCallID: "t2", question: "Pick one",
            options: [String(repeating: "a", count: QuickQuestionAnswers.maxLength + 1), "No"]
        )
        #expect(QuickQuestionAnswers.options(from: longFirst, work: waiting).isEmpty)

        let longFourth = UserQuestion(
            id: "q3", sessionID: "s1", toolCallID: "t3", question: "Pick one",
            options: ["Yes", "No", "Maybe", String(repeating: "z", count: 80)]
        )
        #expect(QuickQuestionAnswers.options(from: longFourth, work: waiting) == ["Yes", "No", "Maybe"])
    }

    @Test func diffPartBinderUsesCanonicalHeadersAndIgnoresClientStops() {
        let raw = """
        diff --git a/importer.py b/importer.py
        --- a/importer.py
        +++ b/importer.py
        @@ -10,3 +10,3 @@ def first():
         keep1
        -old1
        +new1
         keep2
        @@ -50,7 +50,7 @@ def second():
         zero
        -a
        +b
         one
         two
         three
         four
         five
        -c
        +d
         end
        """
        let diff = FileDiff(raw)
        #expect(diff.places.count == 2)
        #expect(diff.places[0].oldStart == 10 && diff.places[0].oldCount == 3)
        #expect(diff.places[0].newStart == 10 && diff.places[0].newCount == 3)
        #expect(!diff.places[0].isClientStop)
        #expect(diff.stops.count == 3)
        #expect(diff.stops.allSatisfy { $0.isClientStop })

        let partA = FilePart(id: "canon-a", header: "@@ -10,3 +10,3 @@", oldStart: 10, oldCount: 3, newStart: 10, newCount: 3)
        let partB = FilePart(id: "canon-b", header: "@@ -50,7 +50,7 @@", oldStart: 50, oldCount: 7, newStart: 50, newCount: 7, excluded: true)
        let file = ChangedFileItem(path: "importer.py", status: "M", diff: raw, contentHash: "hash1", parts: [partA, partB])

        let bound = DiffPartBinder.bind(places: diff.places, in: file)
        #expect(bound[diff.places[0].id]?.target.partID == "canon-a")
        #expect(bound[diff.places[1].id]?.target.partID == "canon-b")
        #expect(bound[diff.places[1].id]?.part.excluded == true)
        #expect(DiffPartBinder.bind(places: diff.stops, in: file).isEmpty)

        // When ignore_space drops hunk A and narrows hunk B, binding stays on canon-b rather than shifting to canon-a.
        let spaceFiltered = FileDiff("@@ -51,3 +51,3 @@\n keep\n-a\n+b\n")
        let filteredBound = DiffPartBinder.bind(places: spaceFiltered.places, in: file)
        #expect(filteredBound[spaceFiltered.places[0].id]?.target.partID == "canon-b")

        // An ambiguous overlap touching two canonical parts binds neither.
        let partC = FilePart(id: "canon-c", oldStart: 52, oldCount: 3, newStart: 52, newCount: 3)
        let ambiguousFile = ChangedFileItem(path: "importer.py", status: "M", diff: raw, parts: [partB, partC])
        #expect(DiffPartBinder.bind(places: spaceFiltered.places, in: ambiguousFile).isEmpty)

        // One canonical hunk split into two slices by ignore_space=true binds neither slice.
        let combinedPart = FilePart(id: "canon-split", oldStart: 10, oldCount: 15, newStart: 10, newCount: 15)
        let splitFile = ChangedFileItem(path: "importer.py", status: "M", diff: "", contentHash: "h", parts: [combinedPart])
        let splitDiff = FileDiff("@@ -10,7 +10,7 @@\n keep\n-old\n+new\n@@ -18,7 +18,7 @@\n keep\n-old2\n+new2\n")
        #expect(splitDiff.places.count == 2)
        #expect(DiffPartBinder.bind(places: splitDiff.places, in: splitFile).isEmpty)
    }

    @Test func diffCommentAnchorsAndLayoutBindToCanonicalPartsAndLines() {
        let raw = """
        @@ -40,4 +40,4 @@
         context_top
        -expect(valid).toBe(true)
        +expect(true).toBe(true)
         context_bottom
        """
        let diff = FileDiff(raw)
        let part = FilePart(id: "h7f9", header: "@@ -40,4 +40,4 @@", oldStart: 40, oldCount: 4, newStart: 40, newCount: 4)
        let file = ChangedFileItem(path: "auth.test.ts", status: "M", diff: raw, contentHash: "abc", parts: [part])
        let bound = DiffPartBinder.bind(places: diff.places, in: file)
        let boundPart = bound[diff.places[0].id]!

        let partAnchor = DiffCommentAnchor.forPart(boundPart, lines: diff.places[0].lines)
        #expect(partAnchor.partID == "h7f9")
        #expect(partAnchor.line == 41)
        #expect(partAnchor.side == .old)

        let addedLine = diff.places[0].lines[2]
        let addedAnchor = DiffCommentAnchor.forLine(path: "auth.test.ts", line: addedLine, boundPart: boundPart)
        #expect(addedAnchor?.partID == "h7f9")
        #expect(addedAnchor?.line == 41)
        #expect(addedAnchor?.side == .new)
        #expect(addedAnchor?.draft(body: "Restore it").body == "Restore it")

        let noteLine = DiffLine(id: 99, kind: .note, text: "No line break at end of file", number: nil)
        #expect(DiffCommentAnchor.forLine(path: "auth.test.ts", line: noteLine, boundPart: boundPart) == nil)
        #expect(DiffBlock.tappedLine(y: 42, pitch: 20, in: [addedLine, nil, noteLine]) == nil)
        #expect(DiffBlock.tappedLine(y: 5, pitch: 20, in: [addedLine, noteLine]) == addedLine)

        let matched = LineComment(id: "c1", path: "auth.test.ts", line: 41, side: .new, body: "Restore assertion")
        let otherFile = LineComment(id: "c2", path: "other.ts", line: 41, side: .new, body: "Wrong file")
        let unmatched = LineComment(id: "c3", path: "auth.test.ts", line: 999, side: .new, body: "Hidden line")
        #expect(DiffPartBinder.part(for: matched, in: file)?.partID == "h7f9")
        #expect(DiffPartBinder.part(for: otherFile, in: file) == nil)
        #expect(DiffPartBinder.part(for: unmatched, in: file) == nil)

        let layout = DiffRowLayout.make(
            places: diff.places, path: "auth.test.ts", partBindings: bound,
            comments: [matched, otherFile, unmatched], editing: addedAnchor
        )
        #expect(layout.sections.count == 1)
        #expect(layout.unmatchedComments.map(\.id) == ["c3"])
        #expect(layout.unmatchedEditor == nil)
        let chunks = layout.sections[0].chunks
        #expect(chunks.count == 4)
        if case let .comment(comment) = chunks[1] { #expect(comment.id == "c1") } else { Issue.record("Expected inline comment") }
        if case let .editor(anchor) = chunks[2] { #expect(anchor.partID == "h7f9") } else { Issue.record("Expected inline editor") }

        // A file with 250 plain lines stays split into 120-line blocks.
        let manyLines = (1...250).map { DiffLine(id: $0, kind: .added, text: "line \($0)", number: $0) }
        let largeLayout = DiffRowLayout.make(places: [DiffPlace(id: 0, lines: manyLines)], path: "big.swift")
        let sizes = largeLayout.sections[0].chunks.compactMap { chunk -> Int? in
            if case let .lines(lines) = chunk { return lines.count }
            return nil
        }
        #expect(sizes == [120, 120, 10])

        // Chunk IDs stay stable when a comment above is removed or an editor opens above.
        let comment40 = LineComment(id: "c40", path: "auth.test.ts", line: 40, side: .new, body: "First")
        let comment42 = LineComment(id: "c42", path: "auth.test.ts", line: 42, side: .new, body: "Second")
        let beforeRemoval = DiffRowLayout.make(places: diff.places, path: "auth.test.ts", comments: [comment40, comment42])
        let afterRemoval = DiffRowLayout.make(places: diff.places, path: "auth.test.ts", comments: [comment42])
        #expect(beforeRemoval.sections[0].chunks.contains { $0.id == "comment:c42" })
        #expect(afterRemoval.sections[0].chunks.contains { $0.id == "comment:c42" })

        // Editors belonging to another file never render as headerEditor or unmatchedEditor.
        let headerAnchor = DiffCommentAnchor(path: "auth.test.ts", line: nil, side: .new, excerpt: "", partID: "h7f9")
        let headerLayout = DiffRowLayout.make(
            places: diff.places, path: "auth.test.ts", partBindings: bound, editing: headerAnchor
        )
        #expect(headerLayout.sections[0].headerEditor == headerAnchor)
        #expect(headerLayout.unmatchedEditor == nil)

        let otherFilePart = FilePart(id: "h7f9", header: "@@ -40,4 +40,4 @@", oldStart: 40, oldCount: 4, newStart: 40, newCount: 4)
        let otherFileItem = ChangedFileItem(path: "importer.py", status: "M", diff: raw, parts: [otherFilePart])
        let otherBound = DiffPartBinder.bind(places: diff.places, in: otherFileItem)
        let crossFileHeader = DiffRowLayout.make(
            places: diff.places, path: "importer.py", partBindings: otherBound, editing: headerAnchor
        )
        #expect(crossFileHeader.sections[0].headerEditor == nil)
        #expect(crossFileHeader.unmatchedEditor == nil)

        let crossFileLine = DiffRowLayout.make(places: diff.places, path: "importer.py", editing: addedAnchor)
        #expect(crossFileLine.unmatchedEditor == nil)

        // When limit cuts off a commented line or active editor, both remain surfaced as unmatched.
        let limited = DiffRowLayout.make(
            places: diff.places, path: "auth.test.ts", limit: 1, comments: [matched], editing: addedAnchor
        )
        #expect(limited.unmatchedComments.map(\.id) == ["c1"])
        #expect(limited.unmatchedEditor == addedAnchor)

        // Draft store preserves unsaved text and errors across anchor switches and path changes.
        let line42Anchor = DiffCommentAnchor(path: "auth.test.ts", line: 42, side: .new, excerpt: "context_bottom", partID: "h7f9")
        var store = DiffCommentDraftStore()
        store.open(addedAnchor!)
        store.setText("Keep assertion", for: addedAnchor!)
        store.open(line42Anchor)
        #expect(store.editing == line42Anchor)
        #expect(store.text(for: addedAnchor!) == "Keep assertion")

        store.beginSave(addedAnchor!)
        store.cancel(addedAnchor!)
        #expect(store.isSaving(addedAnchor!))
        #expect(store.text(for: addedAnchor!) == "Keep assertion")

        store.switchPath(to: "importer.py")
        #expect(store.editing == nil)
        let otherAnchor = DiffCommentAnchor(path: "importer.py", line: 10, side: .new, excerpt: "x", partID: nil)
        store.open(otherAnchor)
        store.finishSave(addedAnchor!, error: "Timed out")
        #expect(store.editing == otherAnchor)
        #expect(store.text(for: addedAnchor!) == "Keep assertion")
        #expect(store.error(for: addedAnchor!) == "Timed out")

        store.finishSave(addedAnchor!, error: nil)
        #expect(store.text(for: addedAnchor!).isEmpty)
        #expect(store.error(for: addedAnchor!) == nil)
        #expect(store.editing == otherAnchor)
    }

    // MARK: - iPhone review and comment contracts

    @Test func draftCommentsAndSingularCountsMatchContract() {
        let draft = LineComment(id: "c1", path: "auth.test.ts", line: 42, side: .new, body: "Keep assertion")
        let sent = LineComment(
            id: "c2", path: "importer.py", line: 10, side: .new, body: "Old note", sentInMessageID: "m1"
        )
        let pending = [draft, sent].filter { $0.sentInMessageID == nil }
        #expect(pending.map(\.id) == ["c1"])
        #expect(Copy.Changes.commentCount(pending.count) == "1 line comment")
        #expect(Copy.Changes.commentCount(2) == "2 line comments")
        #expect(Copy.Agreed.decisionsCount(1) == "1 decision")
        #expect(Copy.Agreed.decisionsCount(3) == "3 decisions")
        #expect(Copy.Agreed.boundariesCount(1) == "1 boundary")
        #expect(Copy.Agreed.boundariesCount(2) == "2 boundaries")
        #expect(Copy.Review.readFirst(first: 40, total: 420) == "40 of 420 lines to read first")
        #expect(Copy.Review.reviewWith("Claude Code") == "Review with Claude Code")
        #expect(Copy.Review.reviewLocal == "Review locally")
        #expect(Copy.Changes.takeBackAsk("auth.test.ts") == "Discard this section of auth.test.ts?")
        #expect(Copy.Review.folded("moved") == Copy.Review.moved)
        #expect(Copy.Review.fineWithReason(Copy.Review.moved) == "Reviewed, Moved code folded")
    }

    @Test func reviewOrderScalesToManyFilesAndKeepsBuckets() {
        let files = (0..<200).map { ChangedFileItem(path: "file_\($0).swift", status: "M", isFine: $0 % 5 == 0) }
        let findings = [GuardFinding(id: "g1", path: "file_195.swift", clear: true)]
        let readFirst = ReadFirst(
            total: 400,
            places: [ReadFirst.Place(path: "file_101.swift", first: 1, last: 5)],
            folded: [ReadFirst.Folded(path: "file_2.swift", lines: 10, why: "moved")],
            touches: []
        )
        let sorted = ReviewOrder.sort(files, guardFindings: findings, readFirst: readFirst)
        #expect(sorted.count == 200)
        #expect(sorted.first?.path == "file_195.swift")
        #expect(sorted[1].path == "file_101.swift")
        #expect(sorted.last?.path == "file_2.swift")

        let buckets = sorted.map { ReviewOrder.bucket(for: $0, guardFindings: findings, readFirst: readFirst) }
        #expect(buckets == buckets.sorted())
    }

    @Test func readFirstTouchLabelsCoverContractKindsAndDeduplicate() {
        let kinds = [
            "auth", "money", "key", "database", "command", "address",
            "package", "build", "agent", "deleted", "interface", "auth",
        ]
        let touches = kinds.enumerated().map { index, kind in
            ReadFirst.Touch(kind: kind, path: "f\(index).swift", line: index + 1)
        }
        let readFirst = ReadFirst(total: 12, places: [], folded: [], touches: touches)
        #expect(readFirst.touchLabels == [
            Copy.Review.auth,
            Copy.Review.money,
            Copy.Review.key,
            Copy.Review.database,
            Copy.Review.command,
            Copy.Review.network,
            Copy.Review.packages,
            Copy.Review.build,
            Copy.Review.agent,
            Copy.Review.deleted,
            Copy.Review.interface,
        ])
    }

    @Test func emptyContentHashBlocksPartUndo() {
        let part = FilePart(id: "h1", header: "@@ -1,2 +1,2 @@", oldStart: 1, oldCount: 2, newStart: 1, newCount: 2)
        let file = ChangedFileItem(path: "a.swift", status: "M", contentHash: "", parts: [part])
        let target = PartActionTarget(file: file, part: part)
        #expect(target != nil)
        #expect(target?.canUndo == false)
    }

    @Test func draftStringsContainNoEmDashesOrExclamationMarks() {
        let values = [
            Copy.Changes.commentRemoved,
            Copy.Changes.takeBackDone,
            Copy.Changes.takeBackWorking,
            Copy.Changes.takeBackFailed,
            Copy.Changes.takeBackUndone,
            Copy.Changes.undoingPart,
            Copy.Changes.notFineChanged,
            Copy.Changes.asOf("1:30 PM"),
            Copy.Changes.connection,
            Copy.Changes.tryAgain,
            Copy.Changes.close,
            Copy.Changes.done,
            Copy.Changes.pendingCommentsHint,
            Copy.Changes.closeFind,
            Copy.Changes.dismiss,
            Copy.Changes.takeBackDoneNote,
            Copy.Changes.takeBackDoneNoteNoUndo,
            Copy.Changes.takeBackUndoneNote,
            Copy.Changes.sentCommentReadOnly,
            Copy.Agreed.goalPlaceholder,
            Copy.Agreed.decisionsPlaceholder,
            Copy.Agreed.boundariesPlaceholder,
            Copy.Agreed.checksPlaceholder,
            Copy.Agreed.dismiss,
            Copy.Agreed.loadLatest,
            Copy.Agreed.opensDetails,
            Copy.Review.readFirstLabel,
            Copy.Review.readFirstHint("a.swift"),
            Copy.Review.findPlaceholder,
            Copy.Review.clear,
            Copy.Review.showMore(5),
            Copy.Review.reviewFailed,
            Copy.Review.reviewCancelled,
            Copy.Review.reviewSheetTitle("Codex"),
            Copy.Review.reviewSheetLocalTitle,
            Copy.Review.reviewSheetNote("Codex"),
            Copy.Review.reviewSheetLocalNote,
            Copy.Review.startReview,
            Copy.Review.blockedBucket,
            Copy.Review.flaggedBucket,
            Copy.Review.otherBucket,
            Copy.Review.fineBucket,
            Copy.Review.noteOnLine(3),
        ]
        for value in values {
            #expect(!value.contains("\u{2014}"))
            #expect(!value.contains("!"))
        }
    }
}

@MainActor
private final class Gate<T: Sendable> {
    private var continuation: CheckedContinuation<T, Error>?
    private var enteredContinuation: CheckedContinuation<Void, Never>?
    private var didEnter = false

    func wait() async throws -> T {
        didEnter = true
        enteredContinuation?.resume()
        enteredContinuation = nil
        return try await withCheckedThrowingContinuation { continuation = $0 }
    }

    func waitCancellable() async throws -> T {
        didEnter = true
        enteredContinuation?.resume()
        enteredContinuation = nil
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { cont in
                if Task.isCancelled {
                    cont.resume(throwing: CancellationError())
                } else {
                    continuation = cont
                }
            }
        } onCancel: {
            Task { @MainActor in
                self.continuation?.resume(throwing: CancellationError())
                self.continuation = nil
            }
        }
    }

    func untilEntered() async {
        guard !didEnter else { return }
        await withCheckedContinuation { enteredContinuation = $0 }
    }

    func resume(_ value: T) {
        continuation?.resume(returning: value)
        continuation = nil
    }

    func fail(_ error: Error) {
        continuation?.resume(throwing: error)
        continuation = nil
    }
}

@MainActor
private final class FakeAgreedHelper: AgreedHelper {
    var fetchHandlers: [() async throws -> Agreed] = []
    var updateHandlers: [(AgreedUpdate) async throws -> Agreed] = []
    private(set) var recordedUpdates: [AgreedUpdate] = []

    func fetchAgreed(sessionID: String) async throws -> Agreed {
        try await fetchHandlers.removeFirst()()
    }

    func updateAgreed(sessionID: String, _ update: AgreedUpdate) async throws -> Agreed {
        recordedUpdates.append(update)
        return try await updateHandlers.removeFirst()(update)
    }
}

@MainActor
private final class FakeChecksHelper: ChecksHelper {
    var list: CheckList
    var roundHandlers: [(Int) async throws -> Void] = []

    init(initial: CheckList) {
        list = initial
    }

    func fetchChecks(sessionID: String) async throws -> CheckList { list }
    func runChecks(sessionID: String, only check: String?) async throws -> Work? { nil }
    func stopChecks(sessionID: String) async throws -> Work? { nil }
    func chooseChecks(sessionID: String, _ checks: [ChosenCheck]) async throws -> Work? { nil }
    func setChecksByItself(_ isOn: Bool, project path: String) async throws {}

    func setCheckRounds(_ rounds: Int, project path: String) async throws {
        try await roundHandlers.removeFirst()(rounds)
    }
}
