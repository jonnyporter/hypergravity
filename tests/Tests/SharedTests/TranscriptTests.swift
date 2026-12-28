import Foundation
import Testing
@testable import Shared

private let fixedTimestamp = "2026-05-10T12:00:00Z"
private let fixedDate = Date(timeIntervalSince1970: 1_778_414_400)

private func makeMessage(
    id: String,
    role: MessageRole,
    content: String = "",
    reasoningContent: String? = nil,
    toolCalls: [ToolCallItem] = [],
    thinkingSeconds: Double? = nil
) -> ChatMessage {
    ChatMessage(
        id: id,
        sessionID: "s1",
        role: role,
        content: content,
        reasoningContent: reasoningContent,
        toolCalls: toolCalls,
        createdAt: fixedTimestamp,
        thinkingSeconds: thinkingSeconds
    )
}

private func makeTool(
    id: String,
    name: String,
    argumentsJSON: String = "{}",
    status: ToolCallStatus = .completed,
    diffPreview: String? = nil,
    output: String? = nil
) -> ToolCallItem {
    ToolCallItem(
        id: id,
        name: name,
        argumentsJSON: argumentsJSON,
        status: status,
        diffPreview: diffPreview,
        output: output
    )
}

private func makeApproval(
    id: String = "a1",
    toolCallID: String = "tc1",
    toolName: String,
    argumentsJSON: String = "{}",
    diffPreview: String? = nil,
    command: String? = nil,
    sandboxed: Bool? = nil
) -> ApprovalRequest {
    ApprovalRequest(
        id: id,
        sessionID: "s1",
        toolCallID: toolCallID,
        toolName: toolName,
        summary: "",
        argumentsJSON: argumentsJSON,
        diffPreview: diffPreview,
        command: command,
        sandboxed: sandboxed,
        createdAt: fixedTimestamp
    )
}

private func allStepIDs(in items: [TranscriptItem]) -> [String] {
    items.flatMap { item -> [String] in
        switch item {
        case .message: return []
        case let .activity(activity): return activity.steps.map(\.id)
        }
    }
}

struct TranscriptTests {
    @Test func thePendingQuestionKeepsItsExplanationButDoesNotEcho() {
        let question = Made.question("Which format?")
        let call = makeTool(id: question.toolCallID, name: "ask_user", status: .waitingAnswer)
        let echo = makeMessage(id: "a", role: .assistant, content: "Which\nformat?", toolCalls: [call])
        let note = makeMessage(id: "b", role: .assistant, content: "For this report, which format?", toolCalls: [call])
        let items = Transcript.items(from: [echo], state: .waitingAnswer, questionAboveBox: question) { _, _ in true }
        #expect(items.isEmpty)
        #expect(!Transcript.items(from: [note], state: .waitingAnswer, questionAboveBox: question, isPending: { _, _ in true }).isEmpty)
        #expect(!Transcript.items(from: [echo], state: .idle, isPending: { _, _ in true }).isEmpty)
    }

    @MainActor @Test func streamingTheLastMessageNeedsNoHistoryIndex() {
        var history = (0..<3_000).map { ChatMessage(id: String($0), sessionID: "s", role: .assistant, content: "") }
        var index = SessionSocket.DeltaIndex()
        for _ in 0..<100 {
            let last = index.ensure("2999", sessionID: "s", in: &history)
            #expect(last == 2999)
            #expect(index.offsets == nil)
        }
        let earlier = index.ensure("10", sessionID: "s", in: &history)
        #expect(earlier == 10)
        for id in ["a", "b", "a"] { _ = index.ensure(id, sessionID: "s", in: &history) }
        #expect(history.count == 3002)
        #expect(index.offsets?["a"] == 3000)
    }

    @Test func aToolWaitingForApprovalIsLeftOut() {
        let done = makeTool(id: "tc1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed)
        let pending = makeTool(id: "tc2", name: "edit_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .pendingApproval)
        let messages = [
            makeMessage(id: "m1", role: .assistant, toolCalls: [done, pending]),
        ]

        let items = Transcript.items(
            from: messages,
            state: .waitingApproval,
            isPending: { tool, _ in tool.status == .pendingApproval }
        )

        #expect(items.count == 1)
        if case let .activity(activity) = items[0] {
            #expect(activity.steps.count == 1)
            #expect(activity.steps[0].tools.map(\.id) == ["tc1"])
        } else {
            Issue.record("Expected an activity item")
        }

        let onlyPending = [makeMessage(id: "m2", role: .assistant, toolCalls: [pending])]
        let empty = Transcript.items(
            from: onlyPending,
            state: .waitingApproval,
            isPending: { tool, _ in tool.status == .pendingApproval }
        )
        #expect(empty.isEmpty)
    }

    @Test func toolMessagesAreLeftOut() {
        let messages = [
            makeMessage(id: "u1", role: .user, content: "Check the file"),
            makeMessage(
                id: "a1",
                role: .assistant,
                toolCalls: [makeTool(id: "tc1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#)]
            ),
            makeMessage(id: "t1", role: .tool, content: "let x = 1"),
            makeMessage(id: "a2", role: .assistant, content: "It defines x."),
        ]

        let items = Transcript.items(from: messages, state: .idle)

        #expect(items.count == 3)
        for item in items {
            if case let .message(message) = item {
                #expect(message.role != .tool)
            }
        }
    }

    @Test func readingStepsInARowBecomeOneStep() {
        let messages = [
            makeMessage(
                id: "a1",
                role: .assistant,
                toolCalls: [makeTool(id: "tc1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#)]
            ),
            makeMessage(id: "t1", role: .tool, content: "file a"),
            makeMessage(
                id: "a2",
                role: .assistant,
                toolCalls: [
                    makeTool(id: "tc2", name: "search_files", argumentsJSON: #"{"query":"FileDiff"}"#),
                    makeTool(id: "tc3", name: "list_dir", argumentsJSON: #"{"path":"src"}"#),
                ]
            ),
        ]

        let items = Transcript.items(from: messages, state: .idle)

        #expect(items.count == 1)
        if case let .activity(activity) = items[0] {
            #expect(activity.steps.count == 1)
            #expect(activity.steps[0].tools.map(\.id) == ["tc1", "tc2", "tc3"])
            #expect(activity.stepID(for: "a1") == activity.steps[0].id)
            #expect(activity.stepID(for: "a2") == activity.steps[0].id)
            #expect(activity.stepID(for: "a") == nil)
        } else {
            Issue.record("Expected one activity item")
        }
    }

    @Test func aShortRemarkBetweenToolsStaysWithItsStep() {
        let messages = [
            makeMessage(id: "u1", role: .user, content: "Run the tests"),
            makeMessage(
                id: "a1",
                role: .assistant,
                toolCalls: [makeTool(id: "tc1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#)]
            ),
            makeMessage(
                id: "a2",
                role: .assistant,
                content: "Now running the test suite.",
                toolCalls: [makeTool(id: "tc2", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#)]
            ),
            makeMessage(id: "a3", role: .assistant, content: "All tests pass."),
        ]

        let items = Transcript.items(from: messages, state: .idle)

        #expect(items.count == 3)
        if case let .activity(activity) = items[1] {
            #expect(activity.steps.count == 2)
            #expect(activity.steps[1].remarks == ["Now running the test suite."])
            #expect(activity.steps[1].tools.map(\.id) == ["tc2"])
        } else {
            Issue.record("Expected activity between user message and final answer")
        }
        if case let .message(answer) = items[2] {
            #expect(answer.content == "All tests pass.")
        } else {
            Issue.record("Expected final answer message")
        }
    }

    @Test func aRealAnswerStaysAMessage() {
        let longAnswer = String(repeating: "Detailed explanation. ", count: 10)
        let messages = [
            makeMessage(
                id: "a1",
                role: .assistant,
                toolCalls: [makeTool(id: "tc1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#)]
            ),
            makeMessage(
                id: "a2",
                role: .assistant,
                content: longAnswer,
                toolCalls: [makeTool(id: "tc2", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#)]
            ),
            makeMessage(id: "a3", role: .assistant, content: "Finished."),
        ]

        let items = Transcript.items(from: messages, state: .idle)

        let messageContents = items.compactMap { item -> String? in
            guard case let .message(message) = item else { return nil }
            return message.content
        }
        #expect(messageContents == [longAnswer, "Finished."])
    }

    @Test func aRunningThoughtGetsItsOwnLineWithAStartTime() {
        let thoughtStart = fixedDate.addingTimeInterval(15)
        let messages = [
            makeMessage(id: "a1", role: .assistant, reasoningContent: "First thought", thinkingSeconds: 4),
            makeMessage(id: "a2", role: .assistant, reasoningContent: "Still working it out"),
        ]

        let items = Transcript.items(
            from: messages,
            state: .thinking,
            startedAt: fixedDate,
            thinkingStartedAt: ["a2": thoughtStart]
        )

        #expect(items.count == 1)
        if case let .activity(activity) = items[0] {
            #expect(activity.steps.count == 2)
            #expect(!activity.steps[0].isRunning)
            #expect(activity.steps[0].startedAt == nil)
            #expect(activity.steps[1].isRunning)
            #expect(activity.steps[1].startedAt == thoughtStart)
            #expect(activity.steps[1].thoughts.map(\.startedAt) == [thoughtStart])
        } else {
            Issue.record("Expected an activity item with two thought steps")
        }
    }

    @Test func aThoughtHasOneLineToShow() {
        #expect(ThoughtWords.gist("**Reading the parser**\n\nThe date is missing.") == "Reading the parser")
        #expect(ThoughtWords.gist("The row has no date. So it fails.") == "The row has no date")
        #expect(ThoughtWords.gist("1. Look at `main.py` first") == "1. Look at main.py first")
        #expect(ThoughtWords.gist("\n ---\n") == nil)
        // Tags that a model repeats are no words of its own.
        #expect(ThoughtWords.gist("<project_instructions\nThe folder has two plans.") == "The folder has two plans.")
        #expect(ThoughtWords.gist("<project_instructions path=\"a b\">\n</project_instructions>") == nil)
        #expect(ThoughtWords.gist("<T> is generic here, so it fits") == "<T> is generic here, so it fits")
    }

    @Test func ofALongThoughtTheLastWordsAreShown() {
        let words = (1...400).map { "word\($0)" }.joined(separator: " ")
        let tail = ThoughtWords.tail(words)
        #expect(tail.hasPrefix("… word"))
        #expect(tail.hasSuffix(" word400"))
        #expect(tail.count <= 702)
        #expect(ThoughtWords.tail("Short") == "Short")
    }

    @Test func whatItDoesIsSaidInItsOwnWords() {
        #expect(AgentState.thinking.workWords(detail: "Reading 42K tokens") == "Reading 42K tokens")
        #expect(AgentState.streaming.workWords(detail: "Streaming response...") == "Writing")
        #expect(AgentState.thinking.workWords(detail: nil) == "Thinking")
        let tool = makeTool(id: "t", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .running)
        let message = makeMessage(id: "a", role: .assistant, toolCalls: [tool])
        #expect(AgentState.runningTool.workWords(detail: "Running run_command...", messages: [message]) == "Running swift test")
    }

    @Test func nothingLooksAtWorkOnceTheSessionStopped() throws {
        let tool = makeTool(id: "tc1", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .running)
        func last(_ messages: [ChatMessage], _ state: AgentState) throws -> TranscriptStep {
            let steps = Transcript.items(from: messages, state: state).compactMap { item -> TranscriptActivity? in
                if case let .activity(activity) = item { return activity } else { return nil }
            }.flatMap(\.steps)
            return try #require(steps.first)
        }
        let cut = makeMessage(id: "m1", role: .assistant, content: "", toolCalls: [tool])
        #expect(try last([cut], .runningTool).isRunning)
        let stopped = try last([cut], .idle)
        #expect(!stopped.isRunning)
        #expect(StepWords.describe(stopped).plain == "Didn’t finish swift test, stopped")
        // The next run is under way, this step belongs to one that broke off.
        let newer = makeMessage(id: "m2", role: .assistant, content: "Again.")
        #expect(try !last([cut, newer], .streaming).isRunning)
    }

    @Test func idsStayTheSameAndUniqueWhenAMessageGrows() {
        let user = makeMessage(id: "u1", role: .user, content: "Fix the parser")
        let t1Running = makeTool(id: "tc1", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .running)
        let t1Done = makeTool(id: "tc1", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .completed)
        let t2Running = makeTool(id: "tc2", name: "edit_file", argumentsJSON: #"{"path":"Diff.swift"}"#, status: .running)

        let snapshots: [(ChatMessage, AgentState)] = [
            (makeMessage(id: "m1", role: .assistant, reasoningContent: "Checking"), .thinking),
            (makeMessage(id: "m1", role: .assistant, content: "I see", reasoningContent: "Checking", thinkingSeconds: 2), .streaming),
            (makeMessage(id: "m1", role: .assistant, content: "I see the cause.", reasoningContent: "Checking", thinkingSeconds: 2), .streaming),
            (makeMessage(id: "m1", role: .assistant, content: "I see the cause.", reasoningContent: "Checking", toolCalls: [t1Running], thinkingSeconds: 2), .runningTool),
            (makeMessage(id: "m1", role: .assistant, content: "I see the cause.", reasoningContent: "Checking", toolCalls: [t1Done, t2Running], thinkingSeconds: 2), .runningTool),
        ]

        var previousItemIDs: [String] = []
        var previousStepIDs: [String] = []

        for (assistant, state) in snapshots {
            let items = Transcript.items(from: [user, assistant], state: state, startedAt: fixedDate)
            let itemIDs = items.map(\.id)
            let stepIDs = allStepIDs(in: items)

            #expect(Set(itemIDs).count == itemIDs.count)
            #expect(Set(stepIDs).count == stepIDs.count)
            #expect(Array(itemIDs.prefix(previousItemIDs.count)) == previousItemIDs)
            #expect(Array(stepIDs.prefix(previousStepIDs.count)) == previousStepIDs)

            previousItemIDs = itemIDs
            previousStepIDs = stepIDs
        }
    }

    @Test func reasonReturnsTheLastParagraphBeforeAnApproval() {
        let approval = makeApproval(toolCallID: "tc1", toolName: "edit_file")
        let messages = [
            makeMessage(
                id: "a1",
                role: .assistant,
                content: "First paragraph.\n\nUpdating the parser to handle empty input.",
                toolCalls: [makeTool(id: "tc1", name: "edit_file", status: .pendingApproval)]
            ),
        ]

        #expect(Transcript.reason(for: approval, in: messages) == "Updating the parser to handle empty input.")
    }

    @Test func reasonDoesNotComeFromAnEarlierChange() {
        let approval = makeApproval(toolCallID: "tc2", toolName: "run_command")
        let messages = [
            makeMessage(
                id: "a1",
                role: .assistant,
                content: "The parser needs a check for empty input.",
                toolCalls: [makeTool(id: "tc1", name: "edit_file", status: .completed)]
            ),
            makeMessage(id: "t1", role: .tool, content: "ok"),
            makeMessage(
                id: "a2",
                role: .assistant,
                toolCalls: [makeTool(id: "tc2", name: "run_command", status: .pendingApproval)]
            ),
        ]

        #expect(Transcript.reason(for: approval, in: messages) == nil)
    }

    @Test func reasonIsFoundBeforeALook() {
        let approval = makeApproval(toolCallID: "tc2", toolName: "edit_file")
        let messages = [
            makeMessage(
                id: "a1",
                role: .assistant,
                content: "The parser needs a check for empty input.",
                toolCalls: [makeTool(id: "tc1", name: "read_file", status: .completed)]
            ),
            makeMessage(id: "t1", role: .tool, content: "let x = 1"),
            makeMessage(
                id: "a2",
                role: .assistant,
                toolCalls: [makeTool(id: "tc2", name: "edit_file", status: .pendingApproval)]
            ),
        ]

        #expect(Transcript.reason(for: approval, in: messages) == "The parser needs a check for empty input.")
    }
}

struct PlanProgressTests {
    @Test func onlyTheCurrentQuestionIsAlreadyAboveTheBox() throws {
        let steps = [PlanStep(title: "Which format?", status: .inProgress), PlanStep(title: "Save", status: .pending)]
        let plan = try #require(PlanProgress(steps: steps, isWorking: false))
        #expect(plan.repeats("Which\n format?"))
        #expect(!plan.repeats("Save"))
        #expect(!plan.repeats(nil))
        #expect(PlanProgress(steps: [], focus: "Which format?")?.repeats("Which format?") == true)
    }

    @Test func thirdRunningStepOfFiveShowsThreeOfFive() throws {
        let steps = [
            PlanStep(title: "Read files", status: .done),
            PlanStep(title: "Design fix", status: .done),
            PlanStep(title: "Edit parser", status: .inProgress),
            PlanStep(title: "Run tests", status: .pending),
            PlanStep(title: "Check diff", status: .pending),
        ]

        let progress = try #require(PlanProgress(steps: steps))

        #expect(progress.position == 3)
        #expect(progress.count == "3 of 5")
        #expect(progress.title == "Edit parser")
    }

    @Test func beforeTheStartShowsOneOfFive() throws {
        let steps = (1...5).map { PlanStep(title: "Step \($0)", status: .pending) }

        let progress = try #require(PlanProgress(steps: steps))

        #expect(progress.position == 1)
        #expect(progress.count == nil)
        #expect(progress.title == "0 of 5 done, next: Step 1")
    }

    @Test func allDoneShowsFiveOfFive() throws {
        let steps = (1...5).map { PlanStep(title: "Step \($0)", status: .done) }

        let progress = try #require(PlanProgress(steps: steps))

        #expect(progress.position == 5)
        #expect(progress.count == "5 of 5")
        #expect(progress.title == "Plan done")
    }

    @Test func finishedPlanWithAFailedStepNotesNotEverythingWorked() throws {
        let steps = [
            PlanStep(title: "Step 1", status: .done),
            PlanStep(title: "Step 2", status: .failed),
        ]

        let progress = try #require(PlanProgress(steps: steps))

        // How many failed is worth more than that it is at the last of them.
        #expect(progress.title == "1 of 2 steps failed")
        #expect(progress.count == nil)

        let underWay = try #require(PlanProgress(steps: [PlanStep(title: "Step 1", status: .failed), PlanStep(title: "Step 2", status: .inProgress)]))
        #expect(underWay.title == "Step 2")
        #expect(underWay.count == "2 of 2")
    }

    @Test func focusWithoutStepsUsesTheFocusAndHasNoCount() throws {
        let progress = try #require(PlanProgress(steps: [], focus: "  Checking build logs  "))

        #expect(progress.title == "Checking build logs")
        #expect(progress.position == 0)
        #expect(progress.count == nil)
    }

    @Test func noStepsAndNoFocusReturnsNil() {
        #expect(PlanProgress(steps: [], focus: nil) == nil)
        #expect(PlanProgress(steps: [], focus: "  \n ") == nil)
    }
}

struct ApprovalTextTests {
    private let editDiff = """
    --- a/src/SessionSocket.swift
    +++ b/src/SessionSocket.swift
    @@ -1,2 +1,2 @@
    -let a = 1
    +let a = 2
    """

    private let newFileDiff = """
    --- /dev/null
    +++ b/src/NewFile.swift
    @@ -0,0 +1,1 @@
    +let a = 1
    """

    @Test func whatIsNotKnownIsNotWrittenAsCode() {
        func line(_ tool: String, _ arguments: String) -> String { ApprovalText(makeApproval(toolName: tool, argumentsJSON: arguments)).line }
        #expect(line("run_command", "{}") == "Waiting to run a command")
        #expect(line("run_command", #"{"command":" "}"#) == "Waiting to run a command")
        #expect(line("run_command", #"{"command":"ls"}"#) == "Waiting to run `ls`")
        #expect(line("web_search", "{}") == "Waiting to search the web")
        #expect(line("web_search", #"{"query":"swift 7"}"#) == "Waiting to search the web for `swift 7`")
    }

    @Test func titlesMatchEditNewFileCommandAndUnknownTool() {
        let edit = ApprovalText(makeApproval(
            toolName: "edit_file",
            argumentsJSON: #"{"path":"src/SessionSocket.swift"}"#,
            diffPreview: editDiff
        ))
        let newFile = ApprovalText(makeApproval(
            toolName: "write_file",
            argumentsJSON: #"{"path":"src/NewFile.swift"}"#,
            diffPreview: newFileDiff
        ))
        let command = ApprovalText(makeApproval(
            toolName: "run_command",
            command: "swift test",
            sandboxed: true
        ))
        let unknown = ApprovalText(makeApproval(
            toolName: "custom_step",
            argumentsJSON: "{}"
        ))

        #expect(edit.title == "Change SessionSocket.swift?")
        #expect(newFile.title == "Create NewFile.swift?")
        #expect(command.title == "Run this command?")
        #expect(unknown.title == "Allow this step?")
    }

    @Test func shortSingleLineSandboxedCommandCanBeApprovedFromCard() {
        let approval = makeApproval(
            toolName: "run_command",
            command: String(repeating: "a", count: 80),
            sandboxed: true
        )

        #expect(ApprovalText(approval).canApproveFromCard(approval))
    }

    @Test func longCommandCannotBeApprovedFromCard() {
        let approval = makeApproval(
            toolName: "run_command",
            command: String(repeating: "a", count: 81),
            sandboxed: true
        )

        #expect(!ApprovalText(approval).canApproveFromCard(approval))
    }

    @Test func multilineCommandCannotBeApprovedFromCard() {
        let approval = makeApproval(
            toolName: "run_command",
            command: "echo one\necho two",
            sandboxed: true
        )

        #expect(!ApprovalText(approval).canApproveFromCard(approval))
    }

    @Test func theCardShowsTheWholeCommandItApproves() {
        let words = "cd docs; rm -r old && swift test"
        let approval = makeApproval(toolName: "run_command", command: words, sandboxed: true)

        #expect(ApprovalText(approval).canApproveFromCard(approval))
        #expect(ApprovalText(approval).wantsCode == words)
    }

    @Test func aLongCommandOnTheCardSaysThatMoreFollows() {
        let approval = makeApproval(toolName: "run_command", command: "echo one\necho two", sandboxed: true)

        #expect(ApprovalText(approval).wantsCode == "echo one …")
        #expect(ApprovalText(approval).wantsRest == "")
    }

    @Test func commandWithHiddenCharactersCannotBeApprovedFromCard() {
        let approval = makeApproval(toolName: "run_command", command: "swift test \u{202E}fr mr", sandboxed: true)

        #expect(!ApprovalText(approval).canApproveFromCard(approval))
    }

    @Test func unsandboxedCommandCannotBeApprovedFromCard() {
        let approval = makeApproval(
            toolName: "run_command",
            command: "swift test",
            sandboxed: false
        )

        #expect(!ApprovalText(approval).canApproveFromCard(approval))
    }

    @Test func commandWithUnknownSandboxCannotBeApprovedFromCard() {
        let approval = makeApproval(
            toolName: "run_command",
            command: "swift test",
            sandboxed: nil
        )

        #expect(!ApprovalText(approval).canApproveFromCard(approval))
    }

    @Test func fileChangeWithoutADiffCannotBeApprovedFromCard() {
        let withoutDiff = makeApproval(
            toolName: "edit_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            diffPreview: nil
        )
        let withEmptyDiff = makeApproval(
            toolName: "edit_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            diffPreview: ""
        )

        #expect(!ApprovalText(withoutDiff).canApproveFromCard(withoutDiff))
        #expect(!ApprovalText(withEmptyDiff).canApproveFromCard(withEmptyDiff))
    }

    @Test func nothingToSeeCannotBeApprovedFromCard() {
        let headerOnly = makeApproval(
            toolName: "edit_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            diffPreview: "--- a/src/App.swift\n+++ b/src/App.swift\n"
        )
        let blankCommand = makeApproval(toolName: "run_command", command: " ", sandboxed: true)
        let otherTool = makeApproval(toolName: "remove_file", argumentsJSON: #"{"path":"src/App.swift"}"#)

        #expect(!ApprovalText(headerOnly).canApproveFromCard(headerOnly))
        #expect(!ApprovalText(blankCommand).canApproveFromCard(blankCommand))
        #expect(!ApprovalText(otherTool).canApproveFromCard(otherTool))
        #expect(ApprovalText(otherTool).title == "Allow this step?")
    }

    @Test func fileChangeWithADiffCanBeApprovedFromCard() {
        let approval = makeApproval(
            toolName: "edit_file",
            argumentsJSON: #"{"path":"src/SessionSocket.swift"}"#,
            diffPreview: editDiff
        )

        #expect(ApprovalText(approval).canApproveFromCard(approval))
    }
}

struct SaidTextTests {
    typealias Part = SaidText.Part

    @Test func plainWordsStayAsTheyWereWritten() {
        for text in ["Add tests.\n\nStart with dates.", "  indented", "", "one `mark"] {
            #expect(SaidText.parts(text) == [Part(text: text)])
        }
    }

    @Test func codeBetweenFencesStandsWithoutThem() {
        let text = "These checks failed:\n\n- `pytest`: 1 of 12 failed\n\n```\ntest_feet\n  5.89 != 6.04\n```\n\nFind out why."
        #expect(SaidText.parts(text) == [
            Part(text: "These checks failed:\n\n- `pytest`: 1 of 12 failed"),
            Part(text: "test_feet\n  5.89 != 6.04", isCode: true),
            Part(text: "Find out why."),
        ])
        #expect(SaidText.parts("```swift\nlet a = 1\n```") == [Part(text: "let a = 1", isCode: true)])
    }

    /// Nothing that somebody wrote may get lost.
    @Test func aFenceThatNeverClosesIsOnlyText() {
        let text = "Look:\n```\nlet a = 1"
        #expect(SaidText.parts(text) == [Part(text: text)])
    }
}
