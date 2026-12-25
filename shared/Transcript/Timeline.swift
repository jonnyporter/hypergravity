import Foundation

/// A stretch of work between two messages.
struct TranscriptActivity: Identifiable, Equatable, Sendable {
    let id: String
    var steps: [TranscriptStep]
}

/// What a conversation shows, from top to bottom. Changes to approve and questions are not in
/// here: each has one place of its own, below the conversation.
enum TranscriptItem: Identifiable, Equatable, Sendable {
    /// A message of yours, or something the model wrote.
    case message(ChatMessage)
    case activity(TranscriptActivity)

    var id: String {
        switch self {
        case let .message(message): return message.id
        case let .activity(activity): return activity.id
        }
    }
}

enum Transcript {
    /// Sorts messages, tools and thoughts into what the conversation shows.
    ///
    /// - Parameters:
    ///   - isPending: whether a tool waits for an approval or an answer, and so is shown
    ///     elsewhere.
    static func items(
        from messages: [ChatMessage],
        state: AgentState,
        startedAt: Date? = nil,
        thinkingStartedAt: [String: Date] = [:],
        isPending: (ToolCallItem, String) -> Bool = { _, _ in false }
    ) -> [TranscriptItem] {
        let visible = messages.filter { $0.role != .tool }
        let lastID = visible.last?.id
        // Only the newest answer can have work under way, and only while the session works.
        let workingID = state == .idle ? nil : visible.last(where: { $0.role == .assistant })?.id
        var items: [TranscriptItem] = []
        var steps: [TranscriptStep] = []
        var waitingThoughts: [Thought] = []
        var waitingRemarks: [String] = []
        var activityID = ""

        func flush() {
            if !waitingThoughts.isEmpty || !waitingRemarks.isEmpty {
                let id = waitingThoughts.first?.id ?? "REMARK_\(steps.count)_\(activityID)"
                steps.append(TranscriptStep(id: id, thoughts: waitingThoughts, remarks: waitingRemarks))
                waitingThoughts = []
                waitingRemarks = []
            }
            if !steps.isEmpty {
                items.append(.activity(TranscriptActivity(id: "ACTIVITY_\(activityID)", steps: steps)))
                steps = []
            }
        }

        for (index, message) in visible.enumerated() {
            guard message.role == .assistant else {
                flush()
                items.append(.message(message))
                continue
            }

            let words = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            let reasoning = message.reasoningContent?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if words.isEmpty, reasoning.isEmpty, message.toolCalls.isEmpty { continue }
            if steps.isEmpty, waitingThoughts.isEmpty, waitingRemarks.isEmpty { activityID = message.id }

            if !reasoning.isEmpty {
                let isRunning = state == .thinking && message.id == lastID && words.isEmpty && message.toolCalls.isEmpty
                waitingThoughts.append(Thought(
                    id: "THOUGHT_\(message.id)",
                    text: reasoning,
                    isRunning: isRunning,
                    seconds: message.thinkingSeconds,
                    startedAt: isRunning ? (thinkingStartedAt[message.id] ?? startedAt) : nil
                ))
            }

            if !words.isEmpty {
                let isFollowed = index + 1 < visible.count && visible[index + 1].role == .assistant
                let isRemark = !message.toolCalls.isEmpty && isFollowed && !steps.isEmpty && isShortRemark(words)
                if isRemark {
                    waitingRemarks.append(words)
                } else {
                    flush()
                    var prose = message
                    prose.reasoningContent = nil
                    prose.toolCalls = []
                    items.append(.message(prose))
                    activityID = "\(message.id)_TOOLS"
                }
            }

            for tool in message.toolCalls where !isPending(tool, message.id) {
                let tool = message.id == workingID ? tool : ended(tool)
                let isLook = StepWords.isLook(tool.name)
                if isLook, waitingRemarks.isEmpty, var last = steps.last,
                   !last.tools.isEmpty, last.tools.allSatisfy({ StepWords.isLook($0.name) }) {
                    last.tools.append(tool)
                    last.thoughts += waitingThoughts
                    if tool.status == .running { last.startedAt = startedAt }
                    steps[steps.count - 1] = last
                } else {
                    steps.append(TranscriptStep(
                        id: "STEP_\(message.id)_\(tool.id)",
                        tools: [tool],
                        thoughts: waitingThoughts,
                        remarks: waitingRemarks,
                        startedAt: tool.status == .running ? startedAt : nil
                    ))
                }
                waitingThoughts = []
                waitingRemarks = []
            }
        }

        // A thought under way is a line of its own with a clock.
        if let running = waitingThoughts.last, running.isRunning {
            let earlier = waitingThoughts.dropLast()
            waitingThoughts = []
            if !earlier.isEmpty { steps.append(TranscriptStep(id: earlier[0].id, thoughts: Array(earlier))) }
            steps.append(TranscriptStep(id: running.id, thoughts: [running], remarks: waitingRemarks, startedAt: running.startedAt))
            waitingRemarks = []
        }

        flush()
        return items
    }

    /// A step that still says it is open although nothing works on it any more, for instance
    /// because the Mac was switched off in the middle of it. What it had written stays.
    private static func ended(_ tool: ToolCallItem) -> ToolCallItem {
        guard [.running, .pendingApproval, .waitingAnswer].contains(tool.status) else { return tool }
        var tool = tool
        tool.status = .rejected
        tool.output = ["Interrupted.", tool.output].compactMap(\.self).joined(separator: "\n")
        return tool
    }

    /// One plain sentence between two tools belongs to the step it announces.
    private static func isShortRemark(_ text: String) -> Bool {
        guard text.count <= 160, !text.contains("\n"), !text.contains("```") else { return false }
        return !["#", "- ", "* ", "> "].contains { text.hasPrefix($0) }
    }

    /// What it said before it asked for this approval, to tell why it wants the change.
    static func reason(for approval: ApprovalRequest, in messages: [ChatMessage]) -> String? {
        guard let index = messages.lastIndex(where: { message in
            message.toolCalls.contains { $0.id == approval.toolCallID }
        }) else { return nil }
        for (position, message) in messages[...index].enumerated().reversed() {
            guard message.role == .assistant else {
                if message.role == .tool { continue }
                return nil
            }
            // Words from before another change or command were about that one.
            if position < index, message.toolCalls.contains(where: { !StepWords.isLook($0.name) }) { return nil }
            let words = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
            if words.isEmpty { continue }
            let last = words.components(separatedBy: "\n\n").last ?? words
            return last.count <= 400 && !last.contains("```") ? last : nil
        }
        return nil
    }
}
