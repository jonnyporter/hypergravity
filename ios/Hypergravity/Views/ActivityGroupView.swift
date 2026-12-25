import SwiftUI

struct ActivityStep: Identifiable, Equatable {
    enum Kind: Equatable {
        case thinking(
            messageID: String,
            text: String,
            isStreaming: Bool,
            durationSeconds: Double?,
            startedAt: Date?
        )
        case note(messageID: String, text: String)
        case tool(messageID: String, toolCall: ToolCallItem)
    }

    let id: String
    let kind: Kind
}

struct PendingToolAction: Identifiable, Equatable {
    let messageID: String
    let toolCall: ToolCallItem

    var id: String { "TOOL_\(messageID)_\(toolCall.id)" }
}

struct ActivityGroup: Identifiable, Equatable {
    let id: String
    var steps: [ActivityStep]
    var pendingActions: [PendingToolAction]

    enum Status: Equatable {
        case runningTool
        case streamingThinking
        case error
        case rejected
        case completed
    }

    var status: Status {
        var hasError = false
        var hasRejected = false
        var hasStreamingThinking = false

        for step in steps {
            switch step.kind {
            case let .thinking(_, _, isStreaming, _, _):
                if isStreaming {
                    hasStreamingThinking = true
                }
            case .note:
                break
            case let .tool(_, toolCall):
                switch toolCall.status {
                case .running:
                    return .runningTool
                case .error:
                    hasError = true
                case .rejected:
                    hasRejected = true
                case .completed, .pendingApproval, .waitingAnswer:
                    break
                }
            }
        }

        if hasStreamingThinking { return .streamingThinking }
        if hasError { return .error }
        if hasRejected { return .rejected }
        return .completed
    }

    var stepCount: Int {
        steps.reduce(0) { count, step in
            switch step.kind {
            case .thinking, .tool:
                return count + 1
            case .note:
                return count
            }
        }
    }

    var summaryText: String {
        var thinkingCount = 0
        var totalThinkingSeconds: Double = 0
        var hasThinkingDuration = false
        var hasStreamingThinking = false
        var toolCounts: [String: Int] = [:]
        var toolRunningOnly: [String: Bool] = [:]
        var toolOrder: [String] = []

        for step in steps {
            switch step.kind {
            case let .thinking(_, _, isStreaming, durationSeconds, _):
                thinkingCount += 1
                if isStreaming {
                    hasStreamingThinking = true
                }
                if let durationSeconds {
                    totalThinkingSeconds += durationSeconds
                    hasThinkingDuration = true
                }
            case .note:
                break
            case let .tool(_, toolCall):
                if toolCounts[toolCall.name] == nil {
                    toolOrder.append(toolCall.name)
                    toolRunningOnly[toolCall.name] = (toolCall.status == .running)
                } else if toolCall.status != .running {
                    toolRunningOnly[toolCall.name] = false
                }
                toolCounts[toolCall.name, default: 0] += 1
            }
        }

        if thinkingCount == 1 && toolOrder.isEmpty && hasThinkingDuration && !hasStreamingThinking {
            return "Thought for \(DurationFormatter.short(seconds: totalThinkingSeconds))"
        }

        var parts: [String] = []
        if thinkingCount > 0 {
            if hasThinkingDuration {
                parts.append("Thought for \(DurationFormatter.short(seconds: totalThinkingSeconds))")
            } else if hasStreamingThinking {
                parts.append("Thinking...")
            } else {
                parts.append(thinkingCount == 1 ? "Thinking" : "Thinking (\(thinkingCount))")
            }
        }
        for name in toolOrder {
            guard let count = toolCounts[name], count > 0 else { continue }
            let isOnlyRunning = toolRunningOnly[name] ?? false
            parts.append(Self.actionSummary(for: name, count: count, isOnlyRunning: isOnlyRunning))
        }

        let total = stepCount
        let countPrefix = total == 1 ? "1 step" : "\(total) steps"
        if parts.isEmpty {
            return countPrefix
        }
        if parts.count > 3 {
            let shown = parts.prefix(3).joined(separator: ", ")
            return "\(countPrefix) · \(shown), +\(parts.count - 3) more"
        }
        return "\(countPrefix) · \(parts.joined(separator: ", "))"
    }

    private static func actionSummary(for name: String, count: Int, isOnlyRunning: Bool) -> String {
        switch name {
        case "run_command":
            let verb = isOnlyRunning ? "Running" : "Ran"
            return count == 1 ? "\(verb) 1 command" : "\(verb) \(count) commands"
        case "read_file":
            let verb = isOnlyRunning ? "Reading" : "Read"
            return count == 1 ? "\(verb) 1 file" : "\(verb) \(count) files"
        case "edit_file":
            let verb = isOnlyRunning ? "Editing" : "Edited"
            return count == 1 ? "\(verb) 1 file" : "\(verb) \(count) files"
        case "write_file":
            let verb = isOnlyRunning ? "Writing" : "Wrote"
            return count == 1 ? "\(verb) 1 file" : "\(verb) \(count) files"
        case "list_dir":
            let verb = isOnlyRunning ? "Listing" : "Listed"
            return count == 1 ? "\(verb) 1 folder" : "\(verb) \(count) folders"
        case "search_files":
            let verb = isOnlyRunning ? "Searching" : "Searched"
            return count == 1 ? "\(verb) 1 time" : "\(verb) \(count) times"
        case "find_files":
            let verb = isOnlyRunning ? "Finding" : "Found"
            return count == 1 ? "\(verb) files" : "\(verb) files (\(count))"
        case "git_status":
            let verb = isOnlyRunning ? "Checking" : "Checked"
            return count == 1 ? "\(verb) git status" : "\(verb) git status (\(count))"
        case "git_diff":
            let verb = isOnlyRunning ? "Viewing" : "Viewed"
            return count == 1 ? "\(verb) git diff" : "\(verb) git diff (\(count))"
        case "update_plan":
            let verb = isOnlyRunning ? "Updating" : "Updated"
            return count == 1 ? "\(verb) plan" : "\(verb) plan (\(count))"
        case "update_focus":
            let verb = isOnlyRunning ? "Updating" : "Updated"
            return count == 1 ? "\(verb) focus" : "\(verb) focus (\(count))"
        case "ask_user":
            let verb = isOnlyRunning ? "Asking" : "Asked"
            return count == 1 ? "\(verb) 1 question" : "\(verb) \(count) questions"
        default:
            return count == 1 ? name : "\(name) (\(count))"
        }
    }
}

struct ActivityGroupView: View {
    let group: ActivityGroup
    let isExpanded: Bool
    @Binding var expandedReasoningIDs: Set<String>
    let pendingQuestionLookup: (ToolCallItem, String) -> UserQuestion?
    let pendingApprovalLookup: (ToolCallItem, String) -> ApprovalRequest?
    let submittingQuestionIDs: Set<String>
    let submittingApprovalIDs: Set<String>
    let onToggleExpanded: () -> Void
    let onAnswerQuestion: (String, String) async -> Bool
    let onApprovalDecision: (String, ApprovalDecision) -> Void

    private var highlightColor: Color? {
        switch group.status {
        case .runningTool:
            return HGTheme.cyan.opacity(0.45)
        case .streamingThinking:
            return HGTheme.violet.opacity(0.45)
        case .error:
            return HGTheme.danger.opacity(0.45)
        case .rejected:
            return HGTheme.amberGold.opacity(0.4)
        case .completed:
            return nil
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !group.steps.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    Button(action: onToggleExpanded) {
                        HStack(spacing: 9) {
                            statusIndicator
                                .frame(width: 16, height: 16)

                            Text(group.summaryText)
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(HGTheme.textSecondary)
                                .lineLimit(1)
                                .truncationMode(.tail)

                            Spacer(minLength: 6)

                            Image(systemName: "chevron.down")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(HGTheme.textTertiary)
                                .rotationEffect(.degrees(isExpanded ? 180 : 0))
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 9)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)

                    if isExpanded {
                        Rectangle()
                            .fill(HGTheme.border)
                            .frame(height: 0.75)

                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(group.steps) { step in
                                stepRow(step)
                            }
                        }
                        .padding(10)
                        .transition(.opacity)
                    }
                }
                .cosmicGlassCard(
                    cornerRadius: 14,
                    elevated: group.status == .runningTool || group.status == .streamingThinking,
                    highlightColor: highlightColor
                )
            }

            if !group.pendingActions.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(group.pendingActions) { action in
                        pendingActionRow(action)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var statusIndicator: some View {
        switch group.status {
        case .runningTool:
            ProgressView()
                .controlSize(.mini)
                .tint(HGTheme.cyan)
        case .streamingThinking:
            ProgressView()
                .controlSize(.mini)
                .tint(HGTheme.violet)
        case .completed:
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 12.5, weight: .semibold))
                .foregroundStyle(HGTheme.success)
        case .error:
            Circle()
                .fill(HGTheme.danger)
                .frame(width: 8, height: 8)
                .shadow(color: HGTheme.danger.opacity(0.75), radius: 3)
        case .rejected:
            Circle()
                .fill(HGTheme.amberGold)
                .frame(width: 8, height: 8)
                .shadow(color: HGTheme.amberGold.opacity(0.75), radius: 3)
        }
    }

    @ViewBuilder
    private func stepRow(_ step: ActivityStep) -> some View {
        switch step.kind {
        case let .thinking(messageID, text, isStreaming, durationSeconds, startedAt):
            ActivityThinkingRow(
                messageID: messageID,
                reasoning: text,
                isStreaming: isStreaming,
                durationSeconds: durationSeconds,
                startedAt: startedAt,
                expandedReasoningIDs: $expandedReasoningIDs
            )
        case let .note(_, text):
            Text(text)
                .font(.footnote)
                .foregroundStyle(HGTheme.textSecondary)
                .textSelection(.enabled)
                .padding(.horizontal, 4)
        case let .tool(messageID, toolCall):
            ToolCallCardView(
                toolCall: toolCall,
                approval: nil,
                isSubmittingApproval: false,
                onDecision: nil
            )
            .id("TOOL_\(messageID)_\(toolCall.id)")
        }
    }

    @ViewBuilder
    private func pendingActionRow(_ action: PendingToolAction) -> some View {
        if let matchingQuestion = pendingQuestionLookup(action.toolCall, action.messageID) {
            QuestionCardView(
                question: matchingQuestion,
                isSubmitting: submittingQuestionIDs.contains(matchingQuestion.id)
            ) { answer in
                await onAnswerQuestion(matchingQuestion.id, answer)
            }
            .id(action.id)
        } else {
            let matchingApproval = pendingApprovalLookup(action.toolCall, action.messageID)
            let approvalID = action.toolCall.approvalID ?? matchingApproval?.id
            ToolCallCardView(
                toolCall: action.toolCall,
                approval: matchingApproval,
                isSubmittingApproval: approvalID.map { submittingApprovalIDs.contains($0) } ?? false,
                onDecision: onApprovalDecision
            )
            .id(action.id)
        }
    }
}

private struct ActivityThinkingRow: View {
    let messageID: String
    let reasoning: String
    let isStreaming: Bool
    let durationSeconds: Double?
    let startedAt: Date?
    @Binding var expandedReasoningIDs: Set<String>

    private var isExpanded: Bool {
        expandedReasoningIDs.contains(messageID)
    }

    private var completedTitle: String {
        if let durationSeconds {
            return "Thought for \(DurationFormatter.short(seconds: durationSeconds))"
        }
        return "Thinking"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(.easeInOut(duration: 0.16)) {
                    if isExpanded {
                        expandedReasoningIDs.remove(messageID)
                    } else {
                        expandedReasoningIDs.insert(messageID)
                    }
                }
            } label: {
                HStack(spacing: 7) {
                    Image(systemName: "brain")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(HGTheme.violet)
                    if isStreaming {
                        if let startedAt {
                            TimelineView(.periodic(from: .now, by: 1)) { context in
                                Text("Thinking... \(DurationFormatter.elapsed(since: startedAt, now: context.date))")
                                    .font(.system(size: 12, weight: .semibold))
                                    .monospacedDigit()
                                    .foregroundStyle(HGTheme.textSecondary)
                            }
                        } else {
                            Text("Thinking...")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(HGTheme.textSecondary)
                        }
                        ProgressView()
                            .controlSize(.mini)
                            .tint(HGTheme.violet)
                    } else {
                        Text(completedTitle)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(HGTheme.textSecondary)
                    }
                    Spacer()
                    Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(HGTheme.textTertiary)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isExpanded {
                Divider().overlay(HGTheme.border)
                Text(reasoning)
                    .font(.system(size: 12.5, design: .monospaced))
                    .foregroundStyle(HGTheme.textSecondary)
                    .textSelection(.enabled)
                    .padding(11)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .cosmicGlassCard(
            cornerRadius: 13,
            highlightColor: isStreaming ? HGTheme.violet.opacity(0.65) : nil
        )
    }
}
