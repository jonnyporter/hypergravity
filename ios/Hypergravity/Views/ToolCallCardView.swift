import SwiftUI

struct ToolCallCardView: View {
    let toolCall: ToolCallItem
    let approval: ApprovalRequest?
    let isSubmittingApproval: Bool
    let onDecision: ((String, ApprovalDecision) -> Void)?

    @State private var isExpanded: Bool = false

    private var effectiveApprovalID: String? {
        toolCall.approvalID ?? approval?.id
    }

    private var effectiveDiff: String? {
        if let d = toolCall.diffPreview, !d.isEmpty { return d }
        if let d = approval?.diffPreview, !d.isEmpty { return d }
        return nil
    }

    private var effectiveTargetPath: String? {
        if let path = toolCall.parsedArguments["path"] as? String, !path.isEmpty {
            return path
        }
        return nil
    }

    private var effectiveCommand: String? {
        if let cmd = approval?.command, !cmd.isEmpty { return cmd }
        if toolCall.name == "run_command", let cmd = toolCall.parsedArguments["command"] as? String {
            return cmd
        }
        return nil
    }

    private var isLiveStreamingShell: Bool {
        toolCall.name == "run_command" && toolCall.status == .running
    }

    private var shouldShowBody: Bool {
        isExpanded || toolCall.status == .pendingApproval || isLiveStreamingShell
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            headerButton

            if shouldShowBody {
                Divider()
                    .overlay(HGTheme.border)

                VStack(alignment: .leading, spacing: 10) {
                    if let command = effectiveCommand {
                        staticTerminalBox(title: "COMMAND", text: "$ \(command)", accent: HGTheme.cyan, maxHeight: 110)
                    }

                    if let diff = effectiveDiff {
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 6) {
                                Text("DIFF PREVIEW")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(HGTheme.textTertiary)
                                    .tracking(0.6)
                                if let targetPath = effectiveTargetPath {
                                    Text(targetPath)
                                        .font(.system(size: 11, design: .monospaced))
                                        .foregroundStyle(HGTheme.textSecondary)
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                }
                            }
                            UnifiedDiffView(diff: diff)
                        }
                    }

                    if effectiveCommand == nil && effectiveDiff == nil && !toolCall.argumentsJSON.isEmpty && toolCall.argumentsJSON != "{}" {
                        staticTerminalBox(
                            title: "ARGUMENTS",
                            text: prettyJSON(toolCall.argumentsJSON),
                            accent: HGTheme.textSecondary,
                            maxHeight: 130
                        )
                    }

                    if let output = toolCall.output, !output.isEmpty {
                        liveTerminalOutputBox(
                            title: isLiveStreamingShell ? "LIVE OUTPUT" : "OUTPUT",
                            text: output,
                            isStreaming: isLiveStreamingShell,
                            isError: toolCall.status == .error
                        )
                    } else if isLiveStreamingShell {
                        HStack(spacing: 8) {
                            ProgressView()
                                .controlSize(.mini)
                                .tint(HGTheme.cyan)
                            Text("Streaming stdout/stderr...")
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(HGTheme.textSecondary)
                        }
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(HGTheme.codeBackground)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }

                    if toolCall.status == .pendingApproval, let approvalID = effectiveApprovalID, let onDecision {
                        approvalControls(approvalID: approvalID, onDecision: onDecision)
                    }
                }
                .padding(12)
            }
        }
        .cosmicGlassCard(
            cornerRadius: 15,
            elevated: toolCall.status == .pendingApproval || isLiveStreamingShell,
            highlightColor: cardHighlightColor,
            borderWidth: toolCall.status == .pendingApproval ? 1.45 : 1
        )
        .onAppear {
            if toolCall.status == .pendingApproval || toolCall.status == .error || isLiveStreamingShell {
                isExpanded = true
            }
        }
        .onChange(of: toolCall.status) { _, newStatus in
            if newStatus == .pendingApproval || newStatus == .error || (toolCall.name == "run_command" && newStatus == .running) {
                isExpanded = true
            }
        }
    }

    private var headerButton: some View {
        Button {
            withAnimation(.easeInOut(duration: 0.18)) {
                isExpanded.toggle()
            }
        } label: {
            HStack(spacing: 10) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(statusColor.opacity(0.14))
                        .frame(width: 30, height: 30)
                    Image(systemName: toolIcon)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(statusColor)
                }

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(toolCall.name)
                            .font(.system(size: 13, weight: .semibold, design: .monospaced))
                            .foregroundStyle(HGTheme.textPrimary)
                        statusBadge
                    }
                    Text(approval?.summary ?? toolCall.conciseSummary)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(HGTheme.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }

                Spacer(minLength: 4)

                Image(systemName: shouldShowBody ? "chevron.up" : "chevron.down")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(HGTheme.textTertiary)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private var statusBadge: some View {
        HStack(spacing: 4) {
            if toolCall.status == .running {
                ProgressView()
                    .controlSize(.mini)
                    .tint(statusColor)
            }
            Text(toolCall.status.displayLabel)
                .font(.system(size: 10, weight: .semibold))
        }
        .foregroundStyle(statusColor)
        .padding(.horizontal, 7)
        .padding(.vertical, 2.5)
        .background(statusColor.opacity(0.14))
        .clipShape(Capsule())
    }

    private func staticTerminalBox(
        title: String,
        text: String,
        accent: Color,
        maxHeight: CGFloat = 140
    ) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title)
                .font(.system(size: 10, weight: .semibold, design: .monospaced))
                .foregroundStyle(HGTheme.textTertiary)
                .tracking(0.6)

            ScrollView([.horizontal, .vertical], showsIndicators: true) {
                Text(text)
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(accent == HGTheme.textSecondary ? HGTheme.textPrimary : accent)
                    .textSelection(.enabled)
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: maxHeight)
            .background(HGTheme.codeBackground)
            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .stroke(HGTheme.border, lineWidth: 1)
            )
        }
    }

    private func liveTerminalOutputBox(
        title: String,
        text: String,
        isStreaming: Bool,
        isError: Bool
    ) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                Text(title)
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .foregroundStyle(isStreaming ? HGTheme.cyan : HGTheme.textTertiary)
                    .tracking(0.6)
                if isStreaming {
                    Circle()
                        .fill(HGTheme.cyan)
                        .frame(width: 6, height: 6)
                }
            }

            ScrollViewReader { proxy in
                ScrollView([.horizontal, .vertical], showsIndicators: true) {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(text)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(isError ? HGTheme.danger : HGTheme.textPrimary)
                            .textSelection(.enabled)
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)

                        Color.clear
                            .frame(height: 1)
                            .id("TERMINAL_BOTTOM")
                    }
                }
                .onChange(of: text.count) { _, _ in
                    if isStreaming {
                        proxy.scrollTo("TERMINAL_BOTTOM", anchor: .bottom)
                    }
                }
            }
            .frame(maxHeight: 230)
            .background(HGTheme.codeBackground)
            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .stroke(isStreaming ? HGTheme.cyan.opacity(0.35) : HGTheme.border, lineWidth: 1)
            )
        }
    }

    private func approvalControls(
        approvalID: String,
        onDecision: @escaping (String, ApprovalDecision) -> Void
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Button {
                    onDecision(approvalID, .approve)
                } label: {
                    HStack(spacing: 6) {
                        if isSubmittingApproval {
                            ProgressView()
                                .controlSize(.small)
                                .tint(.black)
                        } else {
                            Image(systemName: "checkmark")
                                .font(.system(size: 12, weight: .bold))
                        }
                        Text("Approve")
                            .font(.subheadline.weight(.semibold))
                    }
                    .foregroundStyle(.black)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .background(HGTheme.success)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                .disabled(isSubmittingApproval)

                Button {
                    onDecision(approvalID, .reject)
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "xmark")
                            .font(.system(size: 12, weight: .bold))
                        Text("Reject")
                            .font(.subheadline.weight(.semibold))
                    }
                    .foregroundStyle(HGTheme.danger)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .background(HGTheme.danger.opacity(0.14))
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .stroke(HGTheme.danger.opacity(0.4), lineWidth: 1)
                    )
                }
                .disabled(isSubmittingApproval)
            }

            Button {
                onDecision(approvalID, .approveSession)
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "bolt.shield")
                        .font(.system(size: 12, weight: .semibold))
                    Text("Auto-approve Session")
                        .font(.caption.weight(.semibold))
                }
                .foregroundStyle(HGTheme.amberGold)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .background(HGTheme.amberGoldSoft)
                .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .stroke(HGTheme.amberGold.opacity(0.42), lineWidth: 1)
                )
            }
            .disabled(isSubmittingApproval)
        }
        .padding(.top, 2)
    }

    private var toolIcon: String {
        switch toolCall.name {
        case "run_command": return "terminal"
        case "edit_file": return "pencil.and.outline"
        case "write_file": return "doc.badge.plus"
        case "read_file": return "doc.text"
        case "search_files": return "magnifyingglass"
        case "find_files": return "doc.text.magnifyingglass"
        case "list_dir": return "folder"
        case "git_status", "git_diff": return "arrow.triangle.branch"
        case "update_plan": return "list.bullet.clipboard"
        case "update_focus": return "scope"
        case "ask_user": return "questionmark.bubble"
        default: return "wrench.and.screwdriver"
        }
    }

    private var statusColor: Color {
        switch toolCall.status {
        case .pendingApproval: return HGTheme.amberGold
        case .waitingAnswer: return HGTheme.amberGold
        case .running: return HGTheme.cyan
        case .completed: return HGTheme.success
        case .rejected: return HGTheme.textSecondary
        case .error: return HGTheme.danger
        }
    }

    private var cardHighlightColor: Color? {
        switch toolCall.status {
        case .pendingApproval: return HGTheme.amberGold
        case .waitingAnswer: return HGTheme.amberGold.opacity(0.85)
        case .running: return HGTheme.cyan.opacity(0.55)
        case .error: return HGTheme.danger.opacity(0.75)
        default: return nil
        }
    }

    private func prettyJSON(_ raw: String) -> String {
        guard let data = raw.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data),
              let pretty = try? JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys]),
              let result = String(data: pretty, encoding: .utf8) else {
            return raw
        }
        return result
    }
}
