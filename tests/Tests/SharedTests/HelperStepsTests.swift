import Foundation
import Testing
@testable import Shared

private let helperTimestamp = "2026-05-10T12:00:00Z"
private let helperDate = Date(timeIntervalSince1970: 1_778_414_400)

private func helperMessage(
    id: String,
    role: MessageRole,
    content: String = "",
    reasoningContent: String? = nil,
    toolCalls: [ToolCallItem] = []
) -> ChatMessage {
    ChatMessage(
        id: id,
        sessionID: "s1",
        role: role,
        content: content,
        reasoningContent: reasoningContent,
        toolCalls: toolCalls,
        createdAt: helperTimestamp
    )
}

private func helperCall(
    id: String,
    name: String,
    argumentsJSON: String = "{}",
    status: ToolCallStatus = .completed,
    diffPreview: String? = nil,
    output: String? = nil,
    parentCallID: String? = nil,
    helperName: String? = nil
) -> ToolCallItem {
    ToolCallItem(
        id: id,
        name: name,
        argumentsJSON: argumentsJSON,
        status: status,
        diffPreview: diffPreview,
        output: output,
        parentCallID: parentCallID,
        helperName: helperName
    )
}

private func activities(in items: [TranscriptItem]) -> [TranscriptActivity] {
    items.compactMap { item in
        if case let .activity(activity) = item { return activity }
        return nil
    }
}

struct HelperStepsTests {
    @Test func theTranscriptNamesTheSpecificHelperModel() {
        let help = helperCall(
            id: "h1", name: "helper",
            argumentsJSON: #"{"agent":"Claude Code","model":"sonnet","model_name":"Sonnet 5.6","task":"Review the renderer"}"#
        )
        #expect(StepWords.helperLabel(help) == "Claude Code · Sonnet 5.6")
        #expect(StepWords.describe(help).plain.contains("Sonnet 5.6"))
        #expect(StepWords.askedTask(help) == "Review the renderer")
        #expect(StepWords.helperLabel(helperCall(id: "h2", name: "read_file")) == nil)
    }

    @Test func foldingRunsBeforeIsLookCoalescing() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "r0", name: "read_file", argumentsJSON: #"{"path":"top-before.swift"}"#),
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Inspect routing"}"#, helperName: "Explorer"),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"router.swift"}"#, parentCallID: "h1", helperName: "Explorer"),
                    helperCall(id: "c2", name: "search_files", argumentsJSON: #"{"query":"route"}"#, parentCallID: "h1", helperName: "Explorer"),
                    helperCall(id: "c3", name: "list_dir", argumentsJSON: #"{"path":"src"}"#, parentCallID: "h1", helperName: "Explorer"),
                    helperCall(id: "c4", name: "web_fetch", argumentsJSON: #"{"url":"https://example.com"}"#, parentCallID: "h1", helperName: "Explorer"),
                    helperCall(id: "r1", name: "read_file", argumentsJSON: #"{"path":"top-after.swift"}"#),
                ]
            ),
        ]

        let items = Transcript.items(from: messages, state: .idle)
        let steps = try #require(activities(in: items).first?.steps)

        #expect(steps.count == 3)
        #expect(steps[0].tools.map(\.id) == ["r0"])
        #expect(steps[1].tools.map(\.id) == ["h1"])
        #expect(steps[2].tools.map(\.id) == ["r1"])

        let helperStep = steps[1]
        #expect(helperStep.hasDetails)
        #expect(helperStep.hasOwnDetails)
        #expect(helperStep.subAgentCount == 1)
        #expect(helperStep.subAgentStepCount == 4)
        #expect(helperStep.subAgentsSummary == "1 other agent, 4 steps")
        #expect(helperStep.subAgents[0].title == "Explorer")
        #expect(helperStep.subAgents[0].depth == 0)
        #expect(helperStep.subAgents[0].tools.map(\.id) == ["c1", "c2", "c3", "c4"])
    }

    @Test func nestedHelpersProduceTwoOtherAgentsSevenStepsCount() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Plan and check"}"#, helperName: "Planner"),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, parentCallID: "h1", helperName: "Planner"),
                    helperCall(id: "c2", name: "search_files", argumentsJSON: #"{"query":"parse"}"#, parentCallID: "h1", helperName: "Planner"),
                    helperCall(id: "c3", name: "list_dir", argumentsJSON: #"{"path":"Sources"}"#, parentCallID: "h1", helperName: "Planner"),
                    helperCall(id: "h2", name: "helper", argumentsJSON: #"{"task":"Verify tests"}"#, parentCallID: "h1", helperName: "Verifier"),
                    helperCall(id: "c4", name: "read_file", argumentsJSON: #"{"path":"b.swift"}"#, parentCallID: "h2", helperName: "Verifier"),
                    helperCall(id: "c5", name: "read_file", argumentsJSON: #"{"path":"c.swift"}"#, parentCallID: "h2", helperName: "Verifier"),
                    helperCall(id: "c6", name: "find_files", argumentsJSON: #"{"pattern":"*Tests.swift"}"#, parentCallID: "h2", helperName: "Verifier"),
                    helperCall(id: "c7", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, parentCallID: "h2", helperName: "Verifier"),
                ]
            ),
        ]

        let step = try #require(activities(in: Transcript.items(from: messages, state: .idle)).first?.steps.first)

        #expect(step.subAgentCount == 2)
        #expect(step.subAgentStepCount == 7)
        #expect(step.subAgentsSummary == "2 other agents, 7 steps")
        #expect(step.subAgents.map(\.title) == ["Planner", "Verifier"])
        #expect(step.subAgents.map(\.depth) == [0, 1])
        #expect(step.subAgents[0].tools.map(\.id) == ["c1", "c2", "c3"])
        #expect(step.subAgents[1].tools.map(\.id) == ["c4", "c5", "c6", "c7"])
    }

    @Test func orchestratorHelperCountsOnlySpawnedAgentsWithTheirSteps() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Coordinate"}"#, helperName: "Lead"),
                    helperCall(id: "h2", name: "helper", argumentsJSON: #"{"task":"Write fix"}"#, parentCallID: "h1", helperName: "Coder"),
                    helperCall(id: "h3", name: "helper", argumentsJSON: #"{"task":"Run tests"}"#, parentCallID: "h1", helperName: "Tester"),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, parentCallID: "h2", helperName: "Coder"),
                    helperCall(id: "c2", name: "read_file", argumentsJSON: #"{"path":"b.swift"}"#, parentCallID: "h2", helperName: "Coder"),
                    helperCall(id: "c3", name: "edit_file", argumentsJSON: #"{"path":"a.swift"}"#, parentCallID: "h2", helperName: "Coder"),
                    helperCall(id: "c4", name: "read_file", argumentsJSON: #"{"path":"t1.swift"}"#, parentCallID: "h3", helperName: "Tester"),
                    helperCall(id: "c5", name: "read_file", argumentsJSON: #"{"path":"t2.swift"}"#, parentCallID: "h3", helperName: "Tester"),
                    helperCall(id: "c6", name: "search_files", argumentsJSON: #"{"query":"assert"}"#, parentCallID: "h3", helperName: "Tester"),
                    helperCall(id: "c7", name: "run_command", argumentsJSON: #"{"command":"pytest"}"#, parentCallID: "h3", helperName: "Tester"),
                ]
            ),
        ]

        let step = try #require(activities(in: Transcript.items(from: messages, state: .idle)).first?.steps.first)

        #expect(step.subAgentCount == 2)
        #expect(step.subAgentStepCount == 7)
        #expect(step.subAgentsSummary == "2 other agents, 7 steps")
        #expect(step.subAgents.map(\.title) == ["Coder", "Tester"])
        #expect(step.subAgents.map(\.depth) == [0, 0])
        #expect(step.subAgents[0].tools.map(\.id) == ["c1", "c2", "c3"])
        #expect(step.subAgents[1].tools.map(\.id) == ["c4", "c5", "c6", "c7"])
    }

    @Test func foldingRunsAcrossTranscriptActivityBoundaries() throws {
        let longProse = String(repeating: "Checking the codebase structure carefully. ", count: 6)
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Explore"}"#, helperName: "Explorer")]
            ),
            helperMessage(id: "m2", role: .assistant, content: longProse),
            helperMessage(
                id: "m3",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"one.swift"}"#, parentCallID: "h1", helperName: "Explorer"),
                    helperCall(id: "c2", name: "search_files", argumentsJSON: #"{"query":"init"}"#, parentCallID: "h1", helperName: "Explorer"),
                ]
            ),
            helperMessage(id: "u1", role: .steer, content: "Also check docs."),
            helperMessage(
                id: "m4",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "c3", name: "list_dir", argumentsJSON: #"{"path":"docs"}"#, parentCallID: "h1", helperName: "Explorer"),
                    helperCall(id: "c4", name: "git_status", parentCallID: "h1", helperName: "Explorer"),
                ]
            ),
            helperMessage(
                id: "m5",
                role: .assistant,
                content: "Almost done checking.",
                toolCalls: [
                    helperCall(id: "c5", name: "read_file", argumentsJSON: #"{"path":"README.md"}"#, parentCallID: "h1", helperName: "Explorer"),
                ]
            ),
            helperMessage(id: "m6", role: .assistant, content: "Done."),
        ]

        let items = Transcript.items(from: messages, state: .idle)
        let foundActivities = activities(in: items)

        #expect(foundActivities.count == 1)
        #expect(foundActivities[0].id == "ACTIVITY_m1")
        #expect(foundActivities[0].steps.count == 1)

        let helperStep = foundActivities[0].steps[0]
        #expect(helperStep.subAgentsSummary == "1 other agent, 5 steps")
        #expect(helperStep.subAgents[0].tools.map(\.id) == ["c1", "c2", "c3", "c4", "c5"])

        let texts = items.compactMap { item -> String? in
            guard case let .message(message) = item else { return nil }
            return message.content
        }
        #expect(texts == [longProse, "Also check docs.", "Almost done checking.", "Done."])
    }

    @Test func orphanOutOfOrderAndCycleToolsStaySafe() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "early", name: "read_file", argumentsJSON: #"{"path":"early.swift"}"#, parentCallID: "h1", helperName: "Scout"),
                    helperCall(id: "orphan", name: "read_file", argumentsJSON: #"{"path":"orphan.swift"}"#, parentCallID: "missing"),
                    helperCall(id: "self", name: "run_command", argumentsJSON: #"{"command":"echo self"}"#, parentCallID: "self"),
                ]
            ),
            helperMessage(
                id: "m2",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Look around"}"#, helperName: "Scout"),
                    helperCall(id: "cycA", name: "helper", argumentsJSON: #"{"task":"A"}"#, parentCallID: "cycB", helperName: "A"),
                    helperCall(id: "cycB", name: "helper", argumentsJSON: #"{"task":"B"}"#, parentCallID: "cycA", helperName: "B"),
                    helperCall(id: "cycChild", name: "read_file", argumentsJSON: #"{"path":"c.swift"}"#, parentCallID: "cycA", helperName: "A"),
                ]
            ),
        ]

        let foundActivities = activities(in: Transcript.items(from: messages, state: .idle))
        let steps = try #require(foundActivities.first?.steps)

        #expect(steps.map { $0.tools.map(\.id) } == [["orphan"], ["self"], ["h1"], ["cycA"], ["cycB"]])
        #expect(steps[2].subAgentsSummary == "1 other agent, 1 step")
        #expect(steps[2].subAgents[0].tools.map(\.id) == ["early"])
        #expect(steps[3].subAgentsSummary == "1 other agent, 1 step")
        #expect(steps[3].subAgents[0].tools.map(\.id) == ["cycChild"])
        #expect(steps[4].subAgents.isEmpty)
    }

    @Test func runningDescendantKeepsParentActiveAndStopMarksStoppedSubAgents() throws {
        let runningMessages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Run suite"}"#, status: .running, helperName: "Tester")]
            ),
            helperMessage(id: "m2", role: .assistant, content: "Still running checks in another agent."),
            helperMessage(
                id: "m3",
                role: .assistant,
                toolCalls: [helperCall(id: "c1", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .running, parentCallID: "h1", helperName: "Tester")]
            ),
        ]

        let liveStep = try #require(activities(in: Transcript.items(from: runningMessages, state: .runningTool, startedAt: helperDate)).first?.steps.first)
        #expect(liveStep.isRunning)
        #expect(liveStep.startedAt == helperDate)
        #expect(liveStep.tools[0].status == .running)
        #expect(liveStep.subAgents[0].statusKind == .working)
        #expect(!liveStep.subAgents[0].stoppedWithParent)

        let idleStep = try #require(activities(in: Transcript.items(from: runningMessages, state: .idle)).first?.steps.first)
        #expect(!idleStep.isRunning)
        #expect(idleStep.tools[0].status == .rejected)
        #expect(idleStep.subAgents[0].statusKind == .unfinished)
        #expect(idleStep.subAgents[0].stoppedWithParent)
        #expect(idleStep.subAgents[0].tools[0].status == .rejected)

        let cancelledMessages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Outer"}"#, status: .rejected, output: "Cancelled by user.", helperName: "Outer"),
                    helperCall(id: "h2", name: "helper", argumentsJSON: #"{"task":"Inner"}"#, status: .rejected, output: "Cancelled by user.", parentCallID: "h1", helperName: "Inner"),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h2", helperName: "Inner"),
                ]
            ),
        ]
        let cancelledStep = try #require(activities(in: Transcript.items(from: cancelledMessages, state: .idle)).first?.steps.first)
        #expect(cancelledStep.subAgents[0].stoppedWithParent)
        #expect(cancelledStep.subAgents[0].statusKind == .unfinished)
        #expect(cancelledStep.subAgents[0].tools[0].status == .completed)
    }

    @Test func pendingChildStaysExcludedUntilResolved() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Edit files"}"#, status: .running, helperName: "Coder"),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Coder"),
                    helperCall(id: "c2", name: "edit_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .pendingApproval, parentCallID: "h1", helperName: "Coder"),
                ]
            ),
        ]

        let pendingStep = try #require(activities(in: Transcript.items(
            from: messages,
            state: .waitingApproval,
            isPending: { tool, _ in tool.status == .pendingApproval }
        )).first?.steps.first)
        #expect(pendingStep.subAgentsSummary == "1 other agent, 1 step")
        #expect(pendingStep.subAgents[0].tools.map(\.id) == ["c1"])

        let resolvedMessages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Edit files"}"#, status: .completed, helperName: "Coder"),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Coder"),
                    helperCall(id: "c2", name: "edit_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Coder"),
                ]
            ),
        ]
        let resolvedStep = try #require(activities(in: Transcript.items(from: resolvedMessages, state: .idle)).first?.steps.first)
        #expect(resolvedStep.subAgentsSummary == "1 other agent, 2 steps")
        #expect(resolvedStep.subAgents[0].tools.map(\.id) == ["c1", "c2"])

        let crossMessagePending = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Edit files"}"#, status: .running, helperName: "Coder")]
            ),
            helperMessage(
                id: "m2",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Coder"),
                    helperCall(id: "c2", name: "edit_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .pendingApproval, parentCallID: "h1", helperName: "Coder"),
                ]
            ),
        ]
        let crossStep = try #require(activities(in: Transcript.items(
            from: crossMessagePending,
            state: .waitingApproval,
            isPending: { tool, _ in tool.status == .pendingApproval }
        )).first?.steps.first)
        #expect(crossStep.isRunning)
        #expect(crossStep.tools[0].status == .running)
        #expect(crossStep.subAgents[0].statusKind == .working)
        #expect(!crossStep.subAgents[0].stoppedWithParent)
        #expect(crossStep.subAgents[0].tools.map(\.id) == ["c1"])

        let nestedPending = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Outer"}"#, status: .running, helperName: "Outer")]
            ),
            helperMessage(
                id: "m2",
                role: .assistant,
                toolCalls: [helperCall(id: "h2", name: "helper", argumentsJSON: #"{"task":"Inner"}"#, status: .running, parentCallID: "h1", helperName: "Inner")]
            ),
            helperMessage(
                id: "m3",
                role: .assistant,
                toolCalls: [helperCall(id: "q1", name: "ask_user", argumentsJSON: #"{"question":"Proceed?"}"#, status: .waitingAnswer, parentCallID: "h2", helperName: "Inner")]
            ),
        ]
        let nestedStep = try #require(activities(in: Transcript.items(
            from: nestedPending,
            state: .waitingAnswer,
            isPending: { tool, _ in tool.status == .waitingAnswer }
        )).first?.steps.first)
        #expect(nestedStep.isRunning)
        #expect(nestedStep.tools[0].status == .running)
        #expect(nestedStep.subAgents[0].helper.status == .running)
        #expect(nestedStep.subAgents[0].statusKind == .working)
        #expect(!nestedStep.subAgents[0].stoppedWithParent)
    }

    @Test func completedChildInWorkingMessageKeepsOpenParentAndSiblingLive() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Outer"}"#, status: .running, helperName: "Outer")]
            ),
            helperMessage(
                id: "m2",
                role: .assistant,
                toolCalls: [helperCall(id: "c1", name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .running, parentCallID: "h1", helperName: "Outer")]
            ),
            helperMessage(id: "m3", role: .assistant, content: "Still running."),
            helperMessage(
                id: "m4",
                role: .assistant,
                toolCalls: [helperCall(id: "c2", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Outer")]
            ),
        ]

        let liveStep = try #require(activities(in: Transcript.items(from: messages, state: .runningTool, startedAt: helperDate)).first?.steps.first)
        #expect(liveStep.isRunning)
        #expect(liveStep.tools[0].status == .running)
        #expect(liveStep.subAgents[0].statusKind == .working)
        #expect(!liveStep.subAgents[0].stoppedWithParent)
        #expect(liveStep.subAgents[0].tools.map(\.status) == [.running, .completed])

        // A stale open child under an already completed parent still ends as interrupted.
        let staleUnderCompleted = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Outer"}"#, status: .completed, helperName: "Outer"),
                    helperCall(id: "c1", name: "run_command", argumentsJSON: #"{"command":"sleep 10"}"#, status: .running, parentCallID: "h1", helperName: "Outer"),
                ]
            ),
            helperMessage(
                id: "m2",
                role: .assistant,
                toolCalls: [helperCall(id: "c2", name: "read_file", argumentsJSON: #"{"path":"b.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Outer")]
            ),
        ]
        let staleStep = try #require(activities(in: Transcript.items(from: staleUnderCompleted, state: .runningTool)).first?.steps.first)
        #expect(!staleStep.isRunning)
        #expect(staleStep.tools[0].status == .completed)
        #expect(staleStep.subAgents[0].tools.map(\.status) == [.rejected, .completed])
    }

    @Test func nonHelperIntermediatesAndNestedHelperDetailsStayVisible() throws {
        let withCommandParent = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Investigate auth"}"#, helperName: "Lead"),
                    helperCall(
                        id: "cmd",
                        name: "run_command",
                        argumentsJSON: #"{"command":"pytest -k auth"}"#,
                        status: .error,
                        output: "AssertionError: expired",
                        parentCallID: "h1",
                        helperName: "Lead"
                    ),
                    helperCall(id: "g1", name: "read_file", argumentsJSON: #"{"path":"auth.py"}"#, status: .completed, parentCallID: "cmd", helperName: "Lead"),
                ]
            ),
        ]
        let cmdStep = try #require(activities(in: Transcript.items(from: withCommandParent, state: .idle)).first?.steps.first)
        #expect(cmdStep.subAgentsSummary == "1 other agent, 2 steps")
        #expect(cmdStep.subAgents[0].title == "Lead")
        #expect(!cmdStep.subAgents[0].showsHelperDetails)
        #expect(cmdStep.subAgents[0].tools.map(\.id) == ["cmd", "g1"])
        #expect(cmdStep.subAgents[0].tools[0].output == "AssertionError: expired")
        #expect(StepWords.hasDetails(cmdStep.subAgents[0].tools[0]))

        let failedNestedHelper = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Coordinate"}"#, helperName: "Lead"),
                    helperCall(
                        id: "h2",
                        name: "helper",
                        argumentsJSON: #"{"task":"Migrate DB"}"#,
                        status: .error,
                        output: "Couldn’t start sub-agent: limit reached",
                        parentCallID: "h1",
                        helperName: "Migrator"
                    ),
                ]
            ),
        ]
        let nestedStep = try #require(activities(in: Transcript.items(from: failedNestedHelper, state: .idle)).first?.steps.first)
        #expect(nestedStep.subAgentsSummary == "1 other agent, 0 steps")
        #expect(nestedStep.subAgents[0].title == "Migrator")
        #expect(nestedStep.subAgents[0].statusKind == .failed)
        #expect(nestedStep.subAgents[0].showsHelperDetails)
        #expect(StepWords.hasDetails(nestedStep.subAgents[0].helper))
        #expect(nestedStep.subAgents[0].helper.output == "Couldn’t start sub-agent: limit reached")
    }

    @Test func duplicateToolIDsScopeByUserTurnAndSiblingExpansionKey() throws {
        let messages = [
            helperMessage(id: "u1", role: .user, content: "First turn"),
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "1", name: "helper", argumentsJSON: #"{"task":"First"}"#, helperName: "First"),
                    helperCall(id: "2", name: "read_file", argumentsJSON: #"{"path":"one.swift"}"#, parentCallID: "1", helperName: "First"),
                ]
            ),
            helperMessage(id: "u2", role: .user, content: "Second turn"),
            helperMessage(
                id: "m2",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "1", name: "helper", argumentsJSON: #"{"task":"Second"}"#, helperName: "Second"),
                    helperCall(id: "3", name: "read_file", argumentsJSON: #"{"path":"two.swift"}"#, parentCallID: "1", helperName: "Second"),
                ]
            ),
            helperMessage(id: "u3", role: .user, content: "Third turn"),
            helperMessage(
                id: "m3",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "1", name: "run_command", argumentsJSON: #"{"command":"echo self"}"#, parentCallID: "1"),
                ]
            ),
        ]

        let found = activities(in: Transcript.items(from: messages, state: .idle))
        #expect(found.count == 3)
        #expect(found[0].steps[0].subAgentsSummary == "1 other agent, 1 step")
        #expect(found[0].steps[0].subAgents[0].tools.map(\.id) == ["2"])
        #expect(found[1].steps[0].subAgentsSummary == "1 other agent, 1 step")
        #expect(found[1].steps[0].subAgents[0].tools.map(\.id) == ["3"])
        #expect(found[2].steps.count == 1)
        #expect(found[2].steps[0].tools.map(\.id) == ["1"])
        #expect(found[2].steps[0].subAgents.isEmpty)

        // Duplicate nested helper IDs under one parent get unique ForEach IDs and independent tool keys.
        let siblingDuplicates = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "root", name: "helper", helperName: "Root"),
                    helperCall(id: "dup", name: "helper", parentCallID: "root", helperName: "Left"),
                    helperCall(id: "dup", name: "helper", parentCallID: "root", helperName: "Right"),
                ]
            ),
        ]
        let dupStep = try #require(activities(in: Transcript.items(from: siblingDuplicates, state: .idle)).first?.steps.first)
        #expect(dupStep.subAgents.map(\.id) == ["AGENT_dup", "AGENT_dup_1"])
        #expect(
            TranscriptSubAgent.toolExpansionKey(agentID: "AGENT_h2", toolID: "c1")
                != TranscriptSubAgent.toolExpansionKey(agentID: "AGENT_h3", toolID: "c1")
        )
    }

    @Test func helperWithoutChildrenAndNonHelperParentBehavior() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "solo", name: "helper", argumentsJSON: #"{"task":"Quick check"}"#),
                    helperCall(id: "r0", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#),
                    helperCall(id: "r1", name: "read_file", argumentsJSON: #"{"path":"b.swift"}"#),
                    helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"c.swift"}"#, parentCallID: "r1", helperName: "Scout"),
                    helperCall(id: "r2", name: "read_file", argumentsJSON: #"{"path":"d.swift"}"#),
                ]
            ),
        ]

        let steps = try #require(activities(in: Transcript.items(from: messages, state: .idle)).first?.steps)
        #expect(steps.count == 4)
        #expect(steps[0].subAgents.isEmpty)
        #expect(steps[0].subAgentsSummary == nil)
        #expect(steps[0].hasDetails)
        #expect(steps[1].tools.map(\.id) == ["r0"])
        #expect(steps[2].tools.map(\.id) == ["r1"])
        #expect(steps[2].subAgentsSummary == "1 other agent, 1 step")
        #expect(steps[2].subAgents[0].title == "Scout")
        #expect(steps[3].tools.map(\.id) == ["r2"])
    }

    @Test func titlesStatusesAndEmptyNestedHelperStayAccurate() throws {
        let messages = [
            helperMessage(
                id: "m1",
                role: .assistant,
                toolCalls: [
                    helperCall(id: "hTask", name: "helper", argumentsJSON: #"{"task":"cd src && grep foo"}"#),
                    helperCall(id: "cTask", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .error, output: "Missing", parentCallID: "hTask"),
                    helperCall(id: "hBlank", name: "helper"),
                    helperCall(id: "cBlank", name: "ask_user", argumentsJSON: #"{"question":"Continue?"}"#, status: .waitingAnswer, parentCallID: "hBlank"),
                    helperCall(id: "hShell", name: "helper", helperName: "Shell"),
                    helperCall(id: "hStarting", name: "helper", status: .running, parentCallID: "hShell", helperName: "Starting"),
                    helperCall(id: "hDone", name: "helper", helperName: "Done"),
                    helperCall(id: "cDone", name: "read_file", argumentsJSON: #"{"path":"ok.swift"}"#, parentCallID: "hDone", helperName: "Done"),
                    helperCall(id: "hWaitRoot", name: "helper", helperName: "WaitRoot"),
                    helperCall(id: "hWaitApproval", name: "helper", status: .pendingApproval, parentCallID: "hWaitRoot", helperName: "Checker"),
                    helperCall(id: "hWaitAnswer", name: "helper", status: .waitingAnswer, parentCallID: "hWaitRoot", helperName: "Asker"),
                ]
            ),
        ]

        let steps = try #require(activities(in: Transcript.items(from: messages, state: .runningTool)).first?.steps)
        #expect(steps[0].subAgents[0].title == "grep foo")
        #expect(steps[0].subAgents[0].statusKind == .failed)
        #expect(steps[1].subAgents[0].title == "Other agent")
        #expect(steps[1].subAgents[0].statusKind == .waiting)
        #expect(steps[2].subAgentsSummary == "1 other agent, 0 steps")
        #expect(steps[2].subAgents[0].title == "Starting")
        #expect(steps[2].subAgents[0].statusKind == .working)
        #expect(steps[3].subAgentsSummary == "1 other agent, 1 step")
        #expect(steps[3].subAgents[0].statusKind == .arrived)
        #expect(!steps[3].subAgents[0].stoppedWithParent)
        #expect(steps[4].subAgents.map(\.statusKind) == [.waiting, .waiting])
    }

    @Test func stepAndSubAgentIDsStayStableAsChildrenArrive() throws {
        let h1Running = helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Outer"}"#, status: .running, helperName: "Outer")
        let h1Done = helperCall(id: "h1", name: "helper", argumentsJSON: #"{"task":"Outer"}"#, status: .completed, helperName: "Outer")
        let c1 = helperCall(id: "c1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed, parentCallID: "h1", helperName: "Outer")
        let h2Running = helperCall(id: "h2", name: "helper", argumentsJSON: #"{"task":"Inner"}"#, status: .running, parentCallID: "h1", helperName: "Inner")
        let h2Done = helperCall(id: "h2", name: "helper", argumentsJSON: #"{"task":"Inner"}"#, status: .completed, parentCallID: "h1", helperName: "Inner")
        let c2 = helperCall(id: "c2", name: "search_files", argumentsJSON: #"{"query":"x"}"#, status: .completed, parentCallID: "h2", helperName: "Inner")

        let snapshots: [([ToolCallItem], AgentState, [String])] = [
            ([h1Running], .runningTool, []),
            ([h1Running, c1], .runningTool, ["AGENT_h1_SELF"]),
            ([h1Running, c1, h2Running], .runningTool, ["AGENT_h1_SELF", "AGENT_h2"]),
            ([h1Done, c1, h2Done, c2], .idle, ["AGENT_h1_SELF", "AGENT_h2"]),
        ]

        for (tools, state, expectedIDs) in snapshots {
            let items = Transcript.items(from: [helperMessage(id: "m1", role: .assistant, toolCalls: tools)], state: state)
            let activity = try #require(activities(in: items).first)
            #expect(activity.id == "ACTIVITY_m1")
            #expect(activity.steps.map(\.id) == ["STEP_m1_h1"])
            #expect(activity.steps[0].subAgents.map(\.id) == expectedIDs)
        }
    }
}
