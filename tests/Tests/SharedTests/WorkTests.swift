import Foundation
import Testing
@testable import Shared

struct WorkTests {
    @Test func undoOnlyTheMergeOfferedForThisBranch() throws {
        var work = try Made.work("done", "in_main", "Merged", [
            "main": ["branch": "main", "state": "in_main"],
            "landing_id": "last", "undo_tips": ["main": "tip"]
        ])
        let request = try #require(work.singleUndo)
        #expect(request == UndoMergeRequest(landingID: "last", expectedTips: ["main": "tip"]))
        let body = try JSONEncoder().encode(request)
        #expect(Sure.draft(method: "POST", path: "/api/sessions/a/undo-merge", body: body)?.action == Copy.Sure.undoMerge)
        work.undoTips = ["other": "tip"]
        #expect(work.singleUndo == nil)
        work.undoTips = nil
        #expect(work.singleUndo == nil)
    }

    @Test func speakOnlyNewQuestionsAndCheckResults() throws {
        let writing = try Made.work("working", "writing", "Writing")
        let checking = try Made.work("working", "checking", "Checking")
        var question = try Made.work("needs_you", "question", "Which folder?")
        question.eventID = "one"
        #expect(question.announcement(after: nil) == nil)
        #expect(question.announcement(after: writing) == question.line)
        var edited = question
        edited.line += " More"
        #expect(edited.announcement(after: question) == nil)
        edited.eventID = "two"
        #expect(edited.announcement(after: question) == edited.line)
        #expect(writing.announcement(after: writing) == nil)
        for result in ["checked", "checks_failed", "tests_bent", "rounds_exhausted"] {
            let finished = try Made.work("ready", result, result)
            #expect(finished.announcement(after: checking) == result)
            #expect(finished.announcement(after: finished) == nil)
        }
    }

    @Test func announcementsFollowTheDecisionAndAnswerRatherThanDeltas() throws {
        let writing = try Made.work("working", "writing", "Reading")
        var progress = writing
        progress.line = "Writing"
        #expect(progress.announcement(after: writing) == nil)
        for reason in ["approval", "secret", "clash", "failed", "limit"] {
            let decision = try Made.work("needs_you", reason, "Check this")
            #expect(decision.announcement(after: writing) == decision.line)
            var revised = decision
            revised.line = "Check this file"
            #expect(revised.announcement(after: decision) == nil)
        }
        for state in ["ready", "done"] {
            let answer = try Made.work(state, "answered", "Answered")
            #expect(answer.announcement(after: writing) == answer.line)
            #expect(answer.announcement(after: answer) == nil)
            #expect(answer.announcement(after: nil) == nil)
        }
    }

    // MARK: Reading what the Mac sends

    @Test(arguments: Made.works.keys.sorted())
    func everyCaseCanBeReadInFull(name: String) throws {
        let work = Made.work(name)
        #expect(work.reason != nil)
        #expect(!work.line.isEmpty)
        // Whatever the table offers can be carried out here.
        #expect(work.steps.count == (work.next == nil ? 0 : 1) + work.also.count)
        #expect(work.also.count <= 2)
        // And it survives being kept.
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(work)) == work)
    }

    @Test func aSessionBringsItsWorkAlong() throws {
        let with = try Made.decode(SessionSummary.self, [
            "id": "s1", "title": "One", "model_id": "m", "workspace_path": "/x", "mode": "agent", "reasoning_effort": "medium",
            "context_length": 32768, "auto_approve": false, "status": "idle", "created_at": "", "updated_at": "", "message_count": 0,
            "work": ["state": "ready", "why": "checked", "line": "34 checks passed", "seen": false],
        ])
        #expect(with.work?.state == .ready)
        #expect(with.work?.isSeen == false)
        #expect(try Made.session().work == nil)
    }

    @Test func whatIsUnknownStillShowsItsSentence() throws {
        let work = try Made.work("ready", "polished", "It shines", [
            "next": ["do": "polish", "title": "Polish it"], "also": [["do": "land", "title": "Merge"], ["do": "frame", "title": "Frame it"]],
        ])
        #expect(work.reason == nil)
        #expect(work.line == "It shines")
        #expect(work.steps.map(\.name) == ["land"])
    }

    @Test func brokenPartsTakeNothingElseWithThem() throws {
        let work = try Made.work("ready", "checked", "34 checks passed", [
            "next": "land", "also": [["title": "No name"], ["do": "land", "title": "Merge"], ["do": "push", "title": "Push"], ["do": "stop", "title": "Stop"]],
            "order": "first", "checks": ["state": "excellent"], "clash": ["state": "none", "with": [5]], "main": ["state": "open", "branch": NSNull()],
            "changes": ["files": 2, "added": NSNull()],
        ])
        #expect(work.next == nil)
        #expect(work.also.map(\.name) == ["land", "push"])
        #expect(work.order == 0)
        #expect(work.isSeen)
        #expect(work.checks == nil)
        #expect(work.clash?.with.isEmpty == true)
        #expect(work.main?.branch == "main")
        #expect(work.changes == Work.Changes(files: 2))
    }

    @Test func aStateNobodyKnowsLeavesTheSessionAsItWas() throws {
        let session = try Made.decode(SessionSummary.self, [
            "id": "s1", "title": "One", "model_id": "m", "workspace_path": "/x", "mode": "agent", "reasoning_effort": "medium",
            "context_length": 32768, "auto_approve": false, "status": "idle", "created_at": "", "updated_at": "", "message_count": 0,
            "work": ["state": "dreaming", "why": "sleep", "line": "Zzz"],
        ])
        #expect(session.work == nil)
        #expect(session.title == "One")
    }

    @Test func whatWasLeftOutIsKnown() throws {
        let work = try Made.work("ready", "no_checks", "", ["changes": ["files": 1, "left_out": ["files": 4210, "places": ["node_modules"]]]])
        #expect(work.changes?.leftOut == .init(files: 4210, places: ["node_modules"]))
    }

    @Test func answersComeInThreeShapes() throws {
        let work: [String: Any] = ["state": "done", "why": "answered", "line": "Answered"]
        var session: [String: Any] = [
            "id": "s1", "title": "One", "model_id": "m", "workspace_path": "/x", "mode": "agent", "reasoning_effort": "medium",
            "context_length": 32768, "auto_approve": false, "status": "idle", "created_at": "", "updated_at": "", "message_count": 0,
        ]
        session["work"] = work
        #expect(try Made.decode(WorkAnswer.self, work).work?.reason == .answered)
        #expect(try Made.decode(WorkAnswer.self, ["work": work]).work?.reason == .answered)
        #expect(try Made.decode(WorkAnswer.self, session).work?.reason == .answered)
        #expect(try Made.decode(WorkAnswer.self, ["session": session]).work?.reason == .answered)
        #expect(try Made.decode(WorkAnswer.self, ["ok": true]).work == nil)
    }

    // MARK: Where a step leads

    @Test func onlyWhatHasToBeSeenOpensAPage() {
        func place(_ action: Work.Action, _ work: Work? = nil) -> WorkSteps.Place? { WorkSteps.place(of: Work.Step(action, ""), in: work) }
        #expect(place(.showChanges) == .work(.changes))
        #expect(place(.chooseChecks) == .work(.checks))
        #expect(place(.showChecks) == .work(.checks))
        #expect(place(.showClash) == .work(.clash))
        #expect(place(.showLost) == .work(.main))
        #expect(place(.answer) == .answer)
        #expect(place(.goBack) == .goBack)
        #expect(place(.pullRequest) == .pullRequest)
        #expect(place(.openRequest, Made.work("request_ready")) == .pullRequest)
        for action in [Work.Action.allow, .refuse, .alwaysAllow, .stop, .goOn, .retry, .switch, .wait, .check, .commit, .push, .land, .cleanUp, .fixChecks, .fixClash] {
            #expect(place(action) == nil)
        }
    }

    @Test func onlySafeAddressesAreOpened() throws {
        let safe = Made.work("request_ready")
        #expect(WorkSteps.safeRequestURL(in: safe) == URL(string: "https://github.com/sam/fieldnotes/pull/214")!)
        let file = try Made.work("ready", "request_open", "", ["request": ["number": 1, "url": "file:///etc/passwd"]])
        #expect(WorkSteps.safeRequestURL(in: file) == nil)
        #expect(WorkSteps.place(of: Work.Step(.openRequest, ""), in: file) == .pullRequest)
        #expect(WorkSteps.safeHTTPSURL("http://example.com/pr/1") == nil)
        #expect(WorkSteps.safeHTTPSURL("https://") == nil)
        #expect(WorkSteps.safeHTTPSURL("javascript:alert(1)") == nil)
    }

    @Test func aFixTakesTheConversationOn() {
        #expect(Work.Action.fixChecks.startsWriting && Work.Action.switch.startsWriting)
        #expect(!Work.Action.land.startsWriting && !Work.Action.wait.startsWriting)
    }

    // MARK: Having looked

    @Test func onlyNewsThatStandsStillIsLookedAt() throws {
        #expect(WorkSteps.isNews(try Made.work("ready", "answered", "", ["seen": false])))
        #expect(!WorkSteps.isNews(try Made.work("ready", "answered", "", ["seen": true])))
        #expect(!WorkSteps.isNews(try Made.work("working", "writing", "", ["seen": false])))
        #expect(!WorkSteps.isNews(nil))
    }

    @Test func aLookIsDueAgainWhenItComesToStandDifferently() throws {
        let first = try Made.work("ready", "answered", "", ["seen": false, "order": 5])
        let second = try Made.work("ready", "answered", "", ["seen": false, "order": 4])
        #expect(WorkSteps.Look(first, isHere: true).isDue)
        #expect(!WorkSteps.Look(first, isHere: false).isDue)
        #expect(WorkSteps.Look(first, isHere: true) == WorkSteps.Look(first, isHere: true))
        #expect(WorkSteps.Look(first, isHere: true) != WorkSteps.Look(second, isHere: true))
    }

    // MARK: What a pull request needs

    private func git(_ fields: [String: Any]) throws -> GitState {
        var all: [String: Any] = [
            "is_repo": true, "branch": "work", "main_branch": "main", "has_commits": true, "remote": "github.com/sam/x", "unpushed": 0,
            "ahead_of_main": 2, "behind": 0, "is_own_copy": false, "can_open_pull_request": true,
        ]
        all.merge(fields) { $1 }
        return try Made.decode(GitState.self, all)
    }

    @Test func aPullRequestSaysWhatIsMissingFirst() throws {
        #expect(try git([:]).requestNeed(hasChanges: false) == nil)
        #expect(try git([:]).requestNeed(hasChanges: true) == .commit)
        #expect(try git(["ahead_of_main": 0]).requestNeed(hasChanges: false) == .commits)
        // The branch comes before the commit, so that main gets none.
        #expect(try git(["branch": "main", "can_open_pull_request": false]).requestNeed(hasChanges: true) == .branch(from: "main"))
        #expect(try git(["remote": "gitlab.com/sam/x"]).requestNeed(hasChanges: true) == .gitHub)
        #expect(try git(["can_open_pull_request": false]).requestNeed(hasChanges: false) == .gitHub)
    }
}

// MARK: - The facts

struct WorkFactTests {
    private func words(_ name: String) -> [WorkFact.Words] { WorkFact.all(Made.work(name)).map(\.words) }

    @Test func fourFactsInTheirOrder() {
        #expect(words("checked") == [
            .lines(added: 55, removed: 3), .text(Copy.Fact.passed(34)), .text(Copy.Fact.noClash), .text(Copy.Fact.notIn("main")),
        ])
        #expect(WorkFact.all(Made.work("checked")).map(\.opens) == [.changes, .checks, nil, .main])
    }

    @Test func whoeverChangedNothingHasNone() throws {
        #expect(words("answered").isEmpty)
        #expect(words("new").isEmpty)
        #expect(WorkFact.all(try Made.work("done", "answered", "", ["changes": ["files": 0]])).isEmpty)
    }

    @Test func whatWentWrongIsMarked() {
        func bad(_ name: String) -> [String] { WorkFact.all(Made.work(name)).filter { $0.tone == .bad }.map(\.id) }
        #expect(bad("checks_failed") == ["checks"])
        #expect(bad("clash") == ["clash"])
        #expect(bad("lost") == ["main"])
        #expect(bad("checked") == [])
        // Nobody has to do anything yet about work that is not in main either.
        #expect(bad("checked_other") == [])
        #expect(WorkFact.all(Made.work("checked_other")).first { $0.id == "clash" }?.tone == .strong)
    }

    @Test func aFolderWithoutGitOnlyCountsFiles() {
        #expect(words("changed") == [.text(CountWords.files(2))])
    }

    @Test func whatHasArrivedClashesWithNothing() {
        #expect(WorkFact.all(Made.work("in_main")).map(\.id) == ["changes", "checks", "main"])
    }

    @Test func mainIsCalledByItsRealName() throws {
        let work = try Made.work("ready", "no_checks", "", [
            "changes": ["files": 1, "added": 1], "main": ["state": "open", "branch": "trunk"],
            "clash": ["state": "lines", "with": [["title": "Rate limits", "id": "s2", "kind": "lines"], ["title": "main", "is_main": true, "kind": "lines"]]],
        ])
        #expect(WorkFact.all(work).map(\.words) == [.lines(added: 1, removed: 0), .text(Copy.Fact.clash("trunk")), .text(Copy.Fact.notIn("trunk"))])
    }

    @Test func aLongNameIsCutButReadInFull() throws {
        let title = "Write heights with a comma, for the people who..."
        func fact(_ kind: String) throws -> WorkFact? {
            WorkFact.all(try Made.work("ready", "no_checks", "", [
                "changes": ["files": 1, "added": 1], "main": ["state": "open", "branch": "main"],
                "clash": ["state": kind, "with": [["title": title, "id": "s2", "kind": kind]]],
            ])).first { $0.id == "clash" }
        }
        #expect(try fact("lines")?.words == .text(Copy.Fact.clash("Write heights with a…")))
        #expect(try fact("lines")?.inFull == Copy.Fact.clash(title))
        #expect(try fact("same_file")?.words == .text(Copy.Fact.sameFile("Write heights with a…")))
        #expect(WorkFact.all(Made.work("clash")).allSatisfy { $0.inFull == nil })
    }

    @Test(arguments: [
        ("Rate limits", "Rate limits"), ("Write heights with a comma", "Write heights with a…"),
        ("Write heights with commas, and points", "Write heights with commas…"),
        ("Internationalisation of everything", "Internationalisation of…"), ("a very_long_identifier_without_words", "a very_long_identifier_w…"),
    ])
    func namesEndAfterAWord(name: String, short: String) {
        #expect(name.cut(to: name.contains("commas") ? 25 : 24) == short)
    }

    /// Otherwise a phone needs a second line for a moment.
    @Test func whatIsBeingFoundOutStandsInOneFact() throws {
        func words(checks: String, clash: String, main: String) throws -> [WorkFact.Words] {
            WorkFact.all(try Made.work("working", "checking", "", [
                "changes": ["files": 1, "added": 17, "removed": 2], "checks": ["state": checks], "clash": ["state": clash], "main": ["state": main, "branch": "main"],
            ])).map(\.words)
        }
        let lines = WorkFact.Words.lines(added: 17, removed: 2)
        #expect(try words(checks: "looking", clash: "looking", main: "looking") == [lines, .text(Copy.Fact.looksAtTheRest)])
        #expect(try words(checks: "running", clash: "looking", main: "looking") == [lines, .text(Copy.Fact.checksRun), .text(Copy.Fact.looksAtTheRest)])
        #expect(try words(checks: "none", clash: "none", main: "looking") == [lines, .text(Copy.Fact.noChecks), .text(Copy.Fact.noClash), .text(Copy.Fact.looksIn("main"))])
    }

    @Test func narrowActionsKeepTheirLabelWidths() {
        let sizes = [136, 144, 128].map { CGSize(width: CGFloat($0), height: 32) }
        let layout = Flow.places(sizes, in: 400, spacing: 16, lineSpacing: 4, isTrailing: true)
        #expect(layout.size.height == 68)
        #expect(layout.points[2] == CGPoint(x: 168, y: 36))
    }

    @Test func boxesGoOnToTheNextLine() {
        let sizes = [CGSize(width: 60, height: 20), CGSize(width: 80, height: 20), CGSize(width: 100, height: 24)]
        let wide = Flow.places(sizes, in: 400, spacing: 16, lineSpacing: 0)
        #expect(wide.points == [CGPoint(x: 0, y: 2), CGPoint(x: 76, y: 2), CGPoint(x: 172, y: 0)])
        #expect(wide.size == CGSize(width: 272, height: 24))
        let narrow = Flow.places(sizes, in: 170, spacing: 16, lineSpacing: 2)
        #expect(narrow.points == [CGPoint(x: 0, y: 0), CGPoint(x: 76, y: 0), CGPoint(x: 0, y: 22)])
        // Beside a message of one's own every line ends at the right edge.
        let right = Flow.places(sizes, in: 170, spacing: 16, lineSpacing: 2, isTrailing: true)
        #expect(right.points == [CGPoint(x: 0, y: 0), CGPoint(x: 76, y: 0), CGPoint(x: 56, y: 22)] && right.size == narrow.size)
        // One that is wider than all of it still gets its own line.
        #expect(Flow.places([sizes[0], CGSize(width: 300, height: 20)], in: 170, spacing: 16, lineSpacing: 0).points.last == CGPoint(x: 0, y: 20))
    }
}
