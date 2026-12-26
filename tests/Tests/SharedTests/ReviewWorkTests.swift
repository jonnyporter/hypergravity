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
