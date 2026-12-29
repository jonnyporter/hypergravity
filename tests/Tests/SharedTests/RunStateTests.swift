import Foundation
import Testing
@testable import Shared

private func makeMessage(_ role: MessageRole, _ content: String) -> ChatMessage {
    ChatMessage(id: UUID().uuidString, sessionID: "s1", role: role, content: content, createdAt: "2026-05-10T12:00:00Z")
}

private func makeSteps(_ statuses: PlanStepStatus...) -> [PlanStep] {
    statuses.enumerated().map { PlanStep(title: "Step \($0.offset + 1)", status: $0.element) }
}

private func makeSession(
    messageCount: Int = 2, steps: [PlanStep] = [], isActive: Bool = false, state: AgentState = .idle, lastRun: LastRun? = nil
) throws -> SessionSummary {
    let json = """
    {"id":"s1","title":"One","workspace_path":"/Users/account/notes","model_id":"m","reasoning_effort":"medium",
     "agent_mode":"agent","sandbox_policy":"workspace","context_length":32768,"auto_approve":false,"plan_steps":[],
     "created_at":"2026-05-10T12:00:00Z","updated_at":"2026-05-10T12:00:00Z","message_count":\(messageCount),
     "has_pending_approval":false,"has_pending_question":false,"is_active":\(isActive),"active_state":"\(state.rawValue)"}
    """
    var session = try JSONDecoder().decode(SessionSummary.self, from: Data(json.utf8))
    session.planSteps = steps
    session.lastRun = lastRun
    return session
}

struct RunEndingTests {
    @Test func workIsOnlyDoneWhenNoStepIsOpen() {
        let run = LastRun(outcome: .completed)
        #expect(RunEnding(run: run, steps: []).kind == .done)
        #expect(RunEnding(run: run, steps: makeSteps(.done, .skipped, .failed)).kind == .done)

        let open = RunEnding(run: run, steps: makeSteps(.done, .inProgress, .pending))
        #expect(open.kind == .unfinished)
        #expect(open.title == "Stopped, 2 of 3 steps left")
        #expect(open.offersToGoOn)
    }

    @Test(arguments: [RunOutcome.empty, .cutOff, .stopped, .turnLimit, .interrupted, .error])
    func everyOtherEndingOffersToGoOn(outcome: RunOutcome) {
        let ending = RunEnding(run: LastRun(outcome: outcome), steps: [])
        #expect(ending.offersToGoOn)
        #expect(!ending.title.isEmpty && !ending.short.isEmpty)
    }

    @Test func aFailureKeepsWhatTheMacSaid() {
        let ending = RunEnding(run: LastRun(outcome: .error, detail: "The model crashed"), steps: [])
        #expect(ending.kind == .failed)
        #expect(ending.detail == "The model crashed")
    }

    @Test func anOlderMacLeavesItToTheMessages() {
        let steps = makeSteps(.inProgress, .pending, .pending)
        #expect(RunEnding(run: nil, steps: [], messages: [makeMessage(.user, "Go"), makeMessage(.assistant, "Done.")]).kind == .done)
        #expect(RunEnding(run: nil, steps: steps, messages: [makeMessage(.user, "Go"), makeMessage(.assistant, " ")]).title
            == "Stopped without an answer, 3 of 3 steps left")
        #expect(RunEnding(run: nil, steps: [], messages: [makeMessage(.user, "Go")]).kind == .unfinished)
    }

    @Test func theTimesTellHowLongItTook() {
        let run = LastRun(outcome: .completed, startedAt: "2026-05-10T12:00:00Z", endedAt: "2026-05-10T12:02:10Z")
        let ending = RunEnding(run: run, steps: [])
        #expect(ending.seconds == 130)
        #expect(ending.when?.contains(", took ") == true)
        #expect(RunEnding(run: nil, steps: []).when == nil)
    }
}

struct RunStateTests {
    @Test func aListTellsWorkingWaitingEndedAndNew() throws {
        #expect(RunState(session: try makeSession(messageCount: 0)) == .fresh)
        #expect(RunState(session: try makeSession(isActive: true, state: .streaming)) == .working(words: "Writing", since: nil))
        #expect(RunState(session: try makeSession(isActive: true, state: .waitingApproval)) == .waiting(.approval))
        guard case let .ended(ending) = RunState(session: try makeSession(lastRun: LastRun(outcome: .stopped))) else {
            Issue.record("Expected an ending")
            return
        }
        #expect(ending.short == "stopped by you")
    }

    @Test func anOpenSessionThatStandsStillNeverLooksBusy() {
        let state = RunState(
            state: .idle, startedAt: nil, run: LastRun(outcome: .completed), steps: makeSteps(.inProgress, .pending),
            messages: [makeMessage(.user, "Go"), makeMessage(.assistant, "I will.")], updatedAt: nil
        )
        #expect(!state.isWorking)
        #expect(PlanProgress(steps: makeSteps(.inProgress, .pending), isWorking: state.isWorking)?.title == "0 of 2 done, not finished: Step 1")
        #expect(PlanProgress(steps: makeSteps(.done, .pending), isWorking: false)?.title == "1 of 2 done, next: Step 2")
        #expect(PlanProgress(steps: makeSteps(.inProgress, .pending), isWorking: true)?.title == "Step 1")
    }

    @Test func aPlanLeavesTheHeadOnlyWhenEverythingWentWell() {
        #expect(PlanProgress(steps: makeSteps(.done, .done), isWorking: false)?.isDone == true)
        #expect(PlanProgress(steps: makeSteps(.done, .skipped), isWorking: false)?.isDone == true)
        #expect(PlanProgress(steps: makeSteps(.done, .failed), isWorking: false)?.isDone == false)
        #expect(PlanProgress(steps: makeSteps(.done, .pending), isWorking: false)?.isDone == false)
        // Only what is still open can go to several agents.
        #expect(PlanProgress.open(makeSteps(.done, .done)) == 0)
        #expect(PlanProgress.open(makeSteps(.done, .failed, .inProgress, .pending)) == 2)
    }

    @Test func anEndingNobodyKnowsDoesNotBreakTheSession() throws {
        let json = #"{"outcome":"something new"}"#
        #expect(throws: (any Error).self) { try JSONDecoder().decode(LastRun.self, from: Data(json.utf8)) }
        let event = #"{"type":"status","state":"idle","detail":"","started_at":null,"last_run":{"outcome":"something new"}}"#
        guard case let .status(state, _, _, run) = try JSONDecoder().decode(ServerEvent.self, from: Data(event.utf8)) else {
            Issue.record("Expected a status")
            return
        }
        #expect(state == .idle)
        #expect(run == nil)
    }
}

struct PendingChangesTests {
    @Test func aChoiceShowsAtOnceAndComesBackWhenItIsRefused() throws {
        let session = try makeSession()
        var pending = PendingChanges()
        let mode = pending.add(SessionChanges(mode: .plan))
        let effort = pending.add(SessionChanges(effort: .high))
        #expect(pending.applied(to: session).agentMode == .plan)
        // A question about Bypass may still be open.
        #expect(SessionChanges(mode: .bypass).applied(to: session).agentMode == session.agentMode)
        #expect(pending.applied(to: session).reasoningEffort == .high)
        pending.remove(mode)
        #expect(pending.applied(to: session).agentMode == .agent)
        #expect(pending.applied(to: session).reasoningEffort == .high)
        pending.remove(effort)
        #expect(pending.isEmpty)
        #expect(pending.applied(to: session) == session)
    }

    @Test func theLastOfSeveralQuickChoicesCounts() throws {
        var pending = PendingChanges()
        for effort in [ReasoningEffort.low, .high, .medium] { _ = pending.add(SessionChanges(effort: effort)) }
        #expect(pending.applied(to: try makeSession()).reasoningEffort == .medium)
    }
}

struct MemoryShareTests {
    private func status(_ more: String = "") throws -> ServerStatus {
        let json = #"{"lm_studio_online":true,"loaded_models":["m"],"memory_total_gb":36,"memory_available_gb":15,"swap_used_gb":25\#(more)}"#
        return try JSONDecoder().decode(ServerStatus.self, from: Data(json.utf8))
    }

    private func model(gigabytes: Double, isLoaded: Bool = true) -> ModelInfo {
        ModelInfo(id: "m", displayName: "M", sizeBytes: Int64(gigabytes * 1_073_741_824), loaded: isLoaded, fitsInMemory: true)
    }

    @Test func aModelWithoutASizeIsNotCalledEmpty() throws {
        let share = try #require(MemoryShare(status: try status(), models: [model(gigabytes: 0)]))
        #expect(share.modelText == "?")
        #expect(!share.spoken.contains("0 GB of"))
    }

    @Test func memoryNumbersKeepTheirWidth() {
        #expect([0, 0.04, 7.84, 9.94, 9.96, 11.2, 128].map(MemoryWords.short) == ["0 GB", "0 GB", "7.8 GB", "9.9 GB", "10 GB", "11 GB", "128 GB"])
        #expect(MemoryWords.gigabytes(11.2) == "11.2 GB")
    }

    @Test func aModelOnTheDiskIsLoadedAndSaysWhereItIs() throws {
        let measured = try status(#","model_memory_gb":19,"model_moved_out_gb":17"#)
        let share = try #require(MemoryShare(status: measured, models: [model(gigabytes: 16)]))
        #expect(share.model == 2)
        #expect(share.modelOnDisk == 17)
        #expect(share.isModelMostlyOnDisk)
        #expect(MemoryWords.note(status: measured, share: share)?.hasPrefix("The model is loaded, but the system moved 17 of its 19 GB") == true)
    }

    @Test func aMeasureFarBelowTheFileIsNotTrusted() throws {
        let share = try #require(MemoryShare(status: try status(#","model_memory_gb":2,"model_moved_out_gb":0"#), models: [model(gigabytes: 16)]))
        #expect(share.model == 16)
        #expect(!share.isModelMostlyOnDisk)
        #expect(MemoryWords.note(status: try status(), share: share) == "Low memory. The system moved 25 GB to disk.")
    }

    @Test func thePartsAddUp() throws {
        let share = try #require(MemoryShare(status: try status(), models: [model(gigabytes: 16)]))
        #expect(share.model + share.apps + share.free == share.total)
    }
}

struct SlideAreaTests {
    @Test func aPointBecomesAPlaceThatStaysOnTheLine() {
        #expect(SlideArea.place(x: 11, width: 222, inset: 11) == 0)
        #expect(SlideArea.place(x: 111, width: 222, inset: 11) == 0.5)
        #expect(SlideArea.place(x: 211, width: 222, inset: 11) == 1)
        #expect(SlideArea.place(x: -40, width: 222, inset: 11) == 0)
        #expect(SlideArea.place(x: 900, width: 222, inset: 11) == 1)
        #expect(SlideArea.place(x: 5, width: 10, inset: 11) == 0)
    }

    /// A thumb goes in an arc, and what it does first is often more up or down than sideways.
    @Test func aThumbKeepsTheKnobItHasTaken() {
        let down = CGPoint(x: -40, y: 160), along = CGPoint(x: 160, y: 40)
        func keeps(_ start: CGFloat, _ speed: CGPoint, _ grip: SlideArea.Grip) -> Bool {
            SlideArea.keeps(from: start, speed: speed, width: 222, inset: 11, grip: grip)
        }
        // The knob is at 111.
        #expect(keeps(111, down, .knob(0.5)))
        #expect(keeps(135, down, .knob(0.5)))
        // Anywhere else the page scrolls, unless the finger goes along the line.
        #expect(!keeps(30, down, .knob(0.5)))
        #expect(keeps(30, along, .knob(0.5)))
        // At the foot of a sheet nothing scrolls, so the sheet never takes a finger away.
        #expect(keeps(30, down, .line))
    }
}
