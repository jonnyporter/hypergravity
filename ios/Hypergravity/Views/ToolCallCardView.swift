import SwiftUI

struct ToolCallCardView: View {
    let toolCall: ToolCallItem
    let approval: ApprovalRequest?
    let isSubmittingApproval: Bool
    let onDecision: ((String, ApprovalDecision) -> Void)?

    @State private var isExpanded: Bool = false

    private var isPendingApproval: Bool { toolCall.status == .pendingApproval }

    private var isRunningCommand: Bool {
        toolCall.name == "run_command" && toolCall.status == .running
    }

    /// Anything waiting on a decision, or still producing output, always shows its details.
    private var showsBody: Bool {
        isExpanded || isPendingApproval || isRunningCommand
    }

    private var highlight: Color? {
        switch toolCall.status {
        case .pendingApproval, .waitingAnswer: return HGTheme.amberGold
        case .error: return HGTheme.danger
        case .running, .completed, .rejected: return nil
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(.snappy(duration: 0.22)) { isExpanded.toggle() }
            } label: {
                ToolCallHeader(
                    name: toolCall.name,
                    status: toolCall.status,
                    summary: approval?.summary ?? toolCall.conciseSummary,
                    showsBody: showsBody
                )
            }
            .buttonStyle(.plain)

            if showsBody {
                VStack(alignment: .leading, spacing: 12) {
                    ToolCallDetails(toolCall: toolCall, approval: approval)

                    if isPendingApproval,
                       let approvalID = toolCall.approvalID ?? approval?.id,
                       let onDecision {
                        ApprovalActions(
                            isSubmitting: isSubmittingApproval,
                            allowsAutoApprove: toolCall.name != "run_command"
                        ) { decision in
                            onDecision(approvalID, decision)
                        }
                    }
                }
                .padding(.horizontal, 14)
                .padding(.bottom, 14)
                .transition(.opacity)
            }
        }
        .cosmicGlassCard(
            cornerRadius: 16,
            elevated: isPendingApproval || isRunningCommand,
            highlightColor: highlight
        )
        .onAppear {
            if toolCall.status == .error { isExpanded = true }
        }
        .onChange(of: toolCall.status) { oldStatus, newStatus in
            // Leave output open for someone who was just watching it stream.
            let wasStreaming = toolCall.name == "run_command" && oldStatus == .running
            if newStatus == .error || wasStreaming { isExpanded = true }
        }
    }
}

// MARK: - Header

private struct ToolCallHeader: View {
    let name: String
    let status: ToolCallStatus
    let summary: String
    let showsBody: Bool

    private var title: String {
        switch name {
        case "run_command": return "Run command"
        case "edit_file": return "Edit file"
        case "write_file": return "Write file"
        case "read_file": return "Read file"
        case "search_files": return "Search files"
        case "find_files": return "Find files"
        case "list_dir": return "List folder"
        case "git_status": return "Git status"
        case "git_diff": return "Git diff"
        case "update_plan": return "Update plan"
        case "update_focus": return "Update focus"
        case "ask_user": return "Ask a question"
        default: return name
        }
    }

    private var icon: String {
        switch name {
        case "run_command": return "terminal"
        case "edit_file": return "pencil"
        case "write_file": return "doc.badge.plus"
        case "read_file": return "doc.text"
        case "search_files": return "magnifyingglass"
        case "find_files": return "doc.text.magnifyingglass"
        case "list_dir": return "folder"
        case "git_status", "git_diff": return "arrow.triangle.branch"
        case "update_plan": return "checklist"
        case "update_focus": return "scope"
        case "ask_user": return "questionmark.bubble"
        default: return "wrench.and.screwdriver"
        }
    }

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(HGTheme.textSecondary)
                .frame(width: 22)

            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                Text(summary)
                    .font(.system(.caption, design: .monospaced))
                    .foregroundStyle(HGTheme.textSecondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            ToolStatusIndicator(status: status)

            Image(systemName: "chevron.down")
                .font(.caption2.weight(.semibold))
                .foregroundStyle(HGTheme.textTertiary)
                .rotationEffect(.degrees(showsBody ? 180 : 0))
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityValue(status.displayLabel)
    }
}

/// Finished calls get a quiet mark. Words are saved for states that need attention.
private struct ToolStatusIndicator: View {
    let status: ToolCallStatus

    var body: some View {
        switch status {
        case .running:
            ProgressView().controlSize(.mini).tint(HGTheme.cyan)
        case .completed:
            Image(systemName: "checkmark")
                .font(.caption.weight(.bold))
                .foregroundStyle(HGTheme.success)
        case .pendingApproval:
            StatusPill(text: "Review", tint: HGTheme.amberGold)
        case .waitingAnswer:
            StatusPill(text: "Waiting", tint: HGTheme.amberGold)
        case .rejected:
            StatusPill(text: "Rejected", tint: HGTheme.textSecondary)
        case .error:
            StatusPill(text: "Failed", tint: HGTheme.danger)
        }
    }
}

// MARK: - Details

private struct ToolCallDetails: View {
    let toolCall: ToolCallItem
    let approval: ApprovalRequest?

    private var command: String? {
        if let command = approval?.command, !command.isEmpty { return command }
        guard toolCall.name == "run_command" else { return nil }
        return toolCall.parsedArguments["command"] as? String
    }

    private var diff: String? {
        [toolCall.diffPreview, approval?.diffPreview]
            .compactMap { $0 }
            .first { !$0.isEmpty }
    }

    private var targetPath: String? {
        guard let path = toolCall.parsedArguments["path"] as? String, !path.isEmpty else { return nil }
        return path
    }

    private var isRunningCommand: Bool {
        toolCall.name == "run_command" && toolCall.status == .running
    }

    var body: some View {
        if let command {
            VStack(alignment: .leading, spacing: 6) {
                CodeCaption(text: "Command")
                TerminalTextBox(text: command, maxHeight: 160)
                if approval?.sandboxed == false {
                    UnsandboxedWarning()
                }
            }
        }

        if let diff {
            VStack(alignment: .leading, spacing: 6) {
                CodeCaption(text: targetPath ?? "Changes")
                    .lineLimit(1)
                    .truncationMode(.middle)
                UnifiedDiffView(diff: diff)
            }
        }

        if command == nil, diff == nil, !toolCall.argumentsJSON.isEmpty, toolCall.argumentsJSON != "{}" {
            VStack(alignment: .leading, spacing: 6) {
                CodeCaption(text: "Input")
                TerminalTextBox(text: Self.prettyJSON(toolCall.argumentsJSON), maxHeight: 140)
            }
        }

        if let output = toolCall.output, !output.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                CodeCaption(text: "Output")
                TerminalOutputView(
                    text: output,
                    isStreaming: isRunningCommand,
                    isError: toolCall.status == .error
                )
            }
        } else if isRunningCommand {
            Text("Waiting for output…")
                .font(.caption)
                .foregroundStyle(HGTheme.textTertiary)
        }
    }

    static func prettyJSON(_ raw: String) -> String {
        guard let data = raw.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data),
              let pretty = try? JSONSerialization.data(
                withJSONObject: object,
                options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
              ),
              let result = String(data: pretty, encoding: .utf8) else {
            return raw
        }
        return result
    }
}

/// Unwrapped terminal output. Follows the newest line while a command is running.
private struct TerminalOutputView: View {
    let text: String
    let isStreaming: Bool
    let isError: Bool

    @ScaledMetric(relativeTo: .caption) private var lineHeight: CGFloat = 16
    private static let bottomID = "TERMINAL_BOTTOM"

    private var height: CGFloat {
        let lines = text.utf8.reduce(1) { $0 + ($1 == 0x0A ? 1 : 0) }
        return min(CGFloat(lines) * lineHeight + 20, 240)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView([.horizontal, .vertical]) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(text)
                        .font(.system(.caption, design: .monospaced))
                        .foregroundStyle(isError ? HGTheme.danger : HGTheme.textPrimary.opacity(0.9))
                        .textSelection(.enabled)
                        .fixedSize(horizontal: true, vertical: true)
                        .padding(10)
                    Color.clear.frame(height: 1).id(Self.bottomID)
                }
            }
            .onChange(of: text.utf8.count) { _, _ in
                if isStreaming {
                    proxy.scrollTo(Self.bottomID, anchor: .bottomLeading)
                }
            }
        }
        .frame(height: height)
        .codeSurface(border: isStreaming ? HGTheme.cyan.opacity(0.35) : HGTheme.border)
    }
}

// MARK: - Approval Actions

struct ApprovalActions: View {
    let isSubmitting: Bool
    /// Shell commands outside Auto mode are always confirmed one at a time, so offering to
    /// approve them automatically would be a promise the Mac does not keep.
    let allowsAutoApprove: Bool
    let onDecision: (ApprovalDecision) -> Void

    var body: some View {
        VStack(spacing: 8) {
            HStack(spacing: 8) {
                Button("Reject") { onDecision(.reject) }
                    .buttonStyle(.hg(.tinted, tint: HGTheme.danger, compact: true))
                Button {
                    onDecision(.approve)
                } label: {
                    HStack(spacing: 6) {
                        if isSubmitting { ProgressView().controlSize(.mini) }
                        Text("Approve")
                    }
                }
                .buttonStyle(.hg(.filled, tint: HGTheme.success, compact: true))
            }
            if allowsAutoApprove {
                Button("Approve and allow file edits in this session") {
                    onDecision(.approveSession)
                }
                .buttonStyle(.hg(.plain, tint: HGTheme.amberGold, compact: true))
            }
        }
        .disabled(isSubmitting)
    }
}
