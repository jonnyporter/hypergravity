import CoreGraphics
import Foundation
import Testing
@testable import Shared

struct WorkRowTests {
    private func row(
        _ work: Work?, _ run: RunState = Made.ending(), approval: ApprovalRequest? = nil, question: UserQuestion? = nil,
        steps: [PlanStep] = [], isInReach: Bool = true, isInSight: Bool = false, isSettling: Bool = false
    ) -> WorkRow? {
        WorkRow(work, now: .init(
            run: run, approval: approval, question: question, steps: steps, isInReach: isInReach, isInSight: isInSight, isSettling: isSettling
        ))
    }

    private func actions(_ row: WorkRow?) -> [Work.Action?] { ([row?.next].compactMap { $0 } + (row?.also ?? [])).map(\.action) }

    // MARK: Every case

    /// How the live connection stands while the Mac says this.
    private func run(_ work: Work) -> RunState {
        switch work.reason {
        case .writing: return .working(words: AgentState.streaming.workWords, since: nil)
        case .new: return .fresh
        default: return Made.ending()
        }
    }

    @Test(arguments: Made.works.keys.sorted())
    func everyCaseHasARowWithOneThingToDo(name: String) throws {
        let work = Made.work(name)
        guard work.reason != .new else {
            #expect(row(work, .fresh) == nil)
            return
        }
        let made = try #require(row(
            work, run(work), approval: work.reason == .approval ? Made.command("rm -rf dist && pytest") : nil,
            question: work.reason == .question ? Made.question() : nil, isInSight: true
        ))
        #expect(!made.line.isEmpty)
        #expect(made.also.count <= 2)
        #expect(made.filled == nil || made.filled == made.next)
        // Whatever needs a person or is ready offers something, unless it only has to be read.
        if work.state == .needsYou || work.state == .ready, work.reason != .answered { #expect(made.filled != nil) }
        if work.state == .working || work.state == .done { #expect(made.filled == nil) }
        for choice in [made.next].compactMap({ $0 }) + made.also { #expect(!choice.title.isEmpty) }
    }

    @Test func theNoteIsNotSaidTwice() {
        #expect(row(Made.work("limit"))?.note == nil)
        #expect(row(Made.work("checked_behind"))?.note == "Merges 2 new commits from main first")
    }

    @Test func aResultSaysWhenItCame() {
        #expect(row(Made.work("checked"))?.when == Copy.Row.ended(TimestampFormatter.short("2026-12-25T17:40:02Z"), after: DurationFormatter.short(seconds: 12.1)))
        #expect(row(Made.work("in_main"))?.when == TimestampFormatter.short("2026-12-25T17:40:02Z"))
        #expect(row(Made.work("limit"))?.when == nil)
    }

    @Test func whatRunsShowsSinceWhen() {
        #expect(row(Made.work("checking"))?.since == TimestampFormatter.parse("2026-12-25T17:40:02Z"))
        #expect(row(Made.work("landing"))?.since != nil)
        #expect(actions(row(Made.work("landing"))) == [.stop])
    }

    @Test func aStepNobodyKnowsLeavesTheSentence() throws {
        let made = row(try Made.work("ready", "polished", "It shines", ["next": ["do": "polish", "title": "Polish it", "note": "With wax"]]))
        #expect(made?.line == "It shines")
        #expect(made?.next == nil && made?.note == nil)
    }

    // MARK: Approvals

    @Test func aCommandCanOnlyBeAllowedWhileAllOfItIsInSight() {
        let (work, approval) = (Made.work("approval_command"), Made.command("rm -rf dist"))
        let seen = row(work, .waiting(.approval), approval: approval, isInSight: true)
        #expect(actions(seen) == [.allow, .refuse, .alwaysAllow])
        #expect(seen?.filled?.action == .allow)
        #expect(seen?.line == work.line)

        let hidden = row(work, .waiting(.approval), approval: approval)
        #expect(hidden?.next == .look && hidden?.filled == .look)
        // A no is always possible, a yes for good is not.
        #expect(hidden?.also.map(\.action) == [.refuse])
    }

    @Test func wordsAboutAnotherApprovalDoNotCount() {
        let made = row(Made.work("approval_command"), .waiting(.approval), approval: Made.command("ls", id: "a2"), isInSight: true)
        #expect(made?.line == ApprovalText(Made.command("ls")).line)
        #expect(actions(made) == [.allow, .refuse])
    }

    @Test func anOlderHelperIsAskedInOurOwnWords() {
        let made = row(nil, .waiting(.approval), approval: Made.edit(), isInSight: true)
        #expect(made?.next?.title == Copy.Row.allow)
        #expect(made?.also.map(\.title) == [Copy.Row.refuse])
        #expect(made?.line.contains("`importer.py`") == true)
    }

    @Test func aQuestionCanBeAnsweredOrLeft() {
        let made = row(Made.work("question"), .waiting(.answer), question: Made.question("Which\n  format?"))
        #expect(made?.line == "Which format?")
        #expect(actions(made) == [.answer, .stop])
        #expect(made?.filled?.action == .answer)
    }

    @Test func nothingIsOfferedBeforeItIsKnownWhatItAsks() {
        #expect(row(Made.work("question"), .waiting(.answer))?.line == Made.work("question").line)
        #expect(row(Made.work("question"), .waiting(.answer))?.next == nil)
        #expect(row(nil, .waiting(.approval))?.line == Copy.Row.waits)
    }

    // MARK: While it works

    @Test func theConnectionKnowsFirstWhatItDoes() {
        let since = Date(timeIntervalSince1970: 1_000)
        let made = row(Made.work("checked"), .working(words: "Reading 42K tokens", since: since))
        #expect(made?.line == "Reading 42K tokens")
        #expect(made?.since == since)
        #expect(made?.isWorking == true)
        #expect(actions(made) == [.stop] && made?.filled == nil)
    }

    @Test func whereItOnlyThinksTheMacSaysMore() {
        let thinking = RunState.working(words: AgentState.thinking.workWords, since: nil)
        #expect(row(Made.work("writing"), thinking)?.line == Made.work("writing").line)
        #expect(row(nil, thinking)?.line == AgentState.thinking.workWords)
    }

    @Test func theStepOfThePlanIsSaidOnce() {
        let steps = [PlanStep(title: "Read", status: .done), PlanStep(title: "Write", status: .inProgress), PlanStep(title: "Test", status: .pending)]
        #expect(row(nil, .working(words: "Reading 42K tokens", since: nil), steps: steps)?.line == Copy.Row.step("Reading 42K tokens", 2, of: 3))
        let thinking = RunState.working(words: AgentState.thinking.workWords, since: nil)
        #expect(row(Made.work("writing"), thinking, steps: steps)?.line == Made.work("writing").line)
        // Where the screen is narrow the plan above says the step.
        #expect(row(nil, .working(words: "Reading 42K tokens", since: nil), steps: steps)?.short == "Reading 42K tokens")
        #expect(row(nil, .working(words: "Reading 42K tokens", since: nil))?.short == nil)
        #expect(row(nil, .working(words: "Reading 42K tokens", since: nil), steps: steps, isInReach: false)?.short == nil)
        let fifth = (1...5).map { PlanStep(title: "Step \($0)", status: $0 < 3 ? .done : $0 == 3 ? .inProgress : .pending) }
        #expect(row(Made.work("writing"), thinking, steps: fifth)?.short == "Writing importer.py")
    }

    @Test func withoutTheMacNobodyKnows() {
        let made = row(nil, .working(words: "Thinking", since: .now), isInReach: false)
        #expect(made?.line == Copy.Row.lostTouch)
        #expect(made?.mark == .unfinished && made?.since == nil)
        // What stood still before still stands.
        #expect(row(Made.work("checked"), isInReach: false)?.line == Made.work("checked").line)
    }

    // MARK: Just after it

    @Test func nothingJumpsWhileItIsNotSaidWhatComesNext() {
        let made = row(Made.work("writing"), isSettling: true)
        #expect(made?.isWorking == true && made?.next == nil)
        #expect(made?.line == Made.work("writing").line)
    }

    // MARK: Just before it

    /// Someone has sent a message, and the Mac says that it works before the run has begun here.
    @Test func theEndOfTheRunBeforeIsNoNewsOnceSomethingWasSaid() {
        let asked = ChatMessage(id: "b", sessionID: "s", role: .user, content: "And feet?", createdAt: "2026-12-25T12:05:00Z")
        let answer = ChatMessage(id: "a", sessionID: "s", role: .assistant, content: "Done.", createdAt: "2026-12-25T12:00:00Z")
        let before = LastRun(outcome: .completed, startedAt: "2026-12-25T11:59:00Z", endedAt: "2026-12-25T12:00:00Z")
        let writing = Made.work("writing")
        func isAboutToBegin(_ work: Work?, _ messages: [ChatMessage], _ last: LastRun?, state: AgentState = .idle) -> Bool {
            SessionSocket.isAboutToBegin(work, state: state, messages: messages, last: last)
        }
        #expect(isAboutToBegin(writing, [answer, asked], before))
        #expect(isAboutToBegin(writing, [asked], nil))
        // It works, it has answered, or its answer went wrong after that message.
        #expect(!isAboutToBegin(writing, [answer, asked], before, state: .thinking))
        #expect(!isAboutToBegin(writing, [asked, answer], before))
        #expect(!isAboutToBegin(writing, [answer, asked], LastRun(outcome: .error, endedAt: "2026-12-25T12:05:09Z")))
        // The Mac says something else, or nothing at all.
        #expect(!isAboutToBegin(Made.work("checked"), [answer, asked], before))
        #expect(!isAboutToBegin(nil, [answer, asked], before))
    }

    @Test func aHelperThatSaysNothingMoreLeavesHowItEnded() {
        #expect(row(Made.work("writing"))?.line == RunEnding(run: LastRun(outcome: .completed), steps: []).title)
        let old = row(nil, Made.ending(.stopped))
        #expect(old?.mark == .unfinished)
        #expect(old?.next?.title == Copy.Row.goOn)
        #expect(row(nil)?.next == nil)
    }

    @Test func whoeverSeesTheAnswerIsReadingIt() {
        let made = row(Made.work("unread"))
        #expect(made?.line == Copy.Row.answered)
        #expect(made?.mark == .done)
    }

    @Test func aNewSessionHasNoRow() {
        #expect(row(nil, .fresh) == nil)
        #expect(row(Made.work("new"), .fresh) == nil)
    }

    // MARK: Beside an open page

    @Test func whatOnlyLeadsToAnOpenPageIsLeftOut() throws {
        var made = try #require(row(Made.work("clash")))
        made.leaveOut(.clash, of: Made.work("clash"))
        #expect(actions(made) == [.fixClash])

        var changed = try #require(row(Made.work("changed")))
        changed.leaveOut(.changes, of: Made.work("changed"))
        #expect(changed.next == nil && changed.filled == nil)
        #expect(changed.also.map(\.action) == [.goBack])
    }

    @Test func nothingStandsTwiceOnTheScreen() throws {
        func offered(_ name: String, _ place: WorkPlace, besides others: Set<Work.Action> = []) -> [Work.Action?] {
            Made.work(name).steps(on: place, besides: others).map(\.action)
        }
        #expect(offered("checks_failed", .checks) == [.fixChecks])
        #expect(offered("checks_failed", .main) == [.fixChecks, .showChecks])
        #expect(offered("clash", .clash) == [.fixClash])
        #expect(offered("in_main", .main) == [.cleanUp, .push])
        #expect(offered("landing", .main) == [.stop])
        #expect(offered("checked", .changes).isEmpty)
        // Beside the row nothing of that is left, except what only leads to another page.
        for (name, place) in [("checks_failed", WorkPlace.checks), ("clash", .clash), ("in_main", .main), ("landing", .main), ("checked", .main)] {
            let row = try #require(row(Made.work(name)))
            #expect(offered(name, place, besides: row.actions).isEmpty, "\(name)")
        }
    }

    @Test func whatCannotBeStoppedAnyMoreHasNoButton() throws {
        // While it merges and looks for the lines in main the Mac offers nothing.
        let work = try Made.work("working", "landing", "Merging into main", ["landing": ["step": "merge", "line": "Merging into main", "at": "2026-12-25T17:40:02Z"]])
        let row = try #require(row(work))
        #expect(row.isWorking && row.line == "Merging into main" && row.since != nil)
        #expect(row.next == nil && row.also.isEmpty)
        #expect(work.steps(on: .main).isEmpty)
    }

    @Test func theSentenceLeadsToWhereMoreIsSaid() {
        #expect(Made.work("checks_failed").opens == .checks)
        #expect(Made.work("landing").opens == .main)
        #expect(Made.work("not_landed").opens == .main)
        #expect(Made.work("clash").opens == .clash)
        #expect(Made.work("answered").opens == nil)
    }
}

// MARK: - What an approval shows

struct ApprovalSightTests {
    @Test func aLongLineCountsForAsManyAsItTakes() {
        #expect(ApprovalBox.fits(Made.command("pytest -x")))
        #expect(ApprovalBox.fits(Made.command(String(repeating: "x", count: 72 * ApprovalBox.mostLines))))
        #expect(!ApprovalBox.fits(Made.command(String(repeating: "x", count: 72 * ApprovalBox.mostLines + 1))))
        #expect(!ApprovalBox.fits(Made.command(String(repeating: "echo a\n", count: ApprovalBox.mostLines + 1))))
        #expect(ApprovalBox.fits(Made.edit(lines: 4)))
        #expect(!ApprovalBox.fits(Made.edit(lines: 40)))
    }

    @Test func aLittleUnderTheEdgeStaysInSight() {
        func sight(_ page: CGRect) -> ApprovalBox.Sight { .init(of: 100, on: page) }
        #expect(sight(CGRect(x: 0, y: -40, width: 300, height: 500)) == .all)
        #expect(sight(CGRect(x: 0, y: 5, width: 300, height: 500)) == .all)
        #expect(sight(CGRect(x: 0, y: 40, width: 300, height: 500)) == .most)
        #expect(sight(CGRect(x: 0, y: -100, width: 300, height: 110)) == .part)
        #expect(ApprovalBox.Sight(of: 100, on: nil) == .all)
    }

    @Test func nothingHiddenCanBeAllowed() {
        func can(_ approval: ApprovalRequest, _ isInSight: Bool) -> Bool { ApprovalText(approval).canAllow(approval, isInSight: isInSight) }
        #expect(can(Made.command("ls"), true))
        #expect(!can(Made.command("ls"), false))
        #expect(!can(Made.command("ls\u{202E}fdp.exe"), true))
        #expect(!can(Made.command("ls\u{7}"), true))
        #expect(!can(Made.command("  "), true))
        // The number of lines says enough about a change to a file.
        #expect(can(Made.edit(), false))
        #expect(ApprovalText(Made.command("a\u{200B}b")).hidesSomething)
        #expect(!ApprovalText(Made.command("a\n\tb")).hidesSomething)
    }

    @Test func aListShowsTheCommandWhereTheSentenceDoesNot() {
        let text = ApprovalText(Made.command(" rm -rf dist && pytest "))
        #expect(text.command(besides: "Deletes 14 files in dist, then runs `pytest`") == "rm -rf dist && pytest")
        #expect(text.command(besides: "Waiting to run `rm -rf dist && pytest`") == nil)
        #expect(ApprovalText(Made.edit()).command(besides: "") == nil)
    }
}

@MainActor
struct AnswerDraftTests {
    @Test func ownWordsCountMoreThanAChoice() {
        let (draft, question) = (AnswerDraft(), Made.question())
        draft.turn(to: question)
        #expect(draft.answer(to: question) == nil)
        // The empty option is not there to be chosen.
        draft.choice = 1
        #expect(draft.answer(to: question) == "Day first")
        draft.words = "  Both \n"
        #expect(draft.answer(to: question) == "Both")
        draft.words = " "
        #expect(draft.answer(to: question) == "Day first")
        draft.choice = 7
        #expect(draft.answer(to: question) == nil)
    }

    @Test func anotherQuestionStartsOver() {
        let (draft, first) = (AnswerDraft(), Made.question())
        draft.turn(to: first)
        draft.words = "ISO"
        draft.turn(to: first)
        #expect(draft.words == "ISO")
        let second = UserQuestion(id: "q2", sessionID: "s1", toolCallID: "t2", question: "And the time?", options: [])
        #expect(draft.answer(to: second) == nil)
        draft.turn(to: second)
        #expect(draft.words.isEmpty)
    }
}
