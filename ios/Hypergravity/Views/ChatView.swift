import SwiftUI
import PhotosUI

struct ChatView: View {
    @EnvironmentObject private var appState: AppState
    @StateObject private var socket: SessionSocket

    let apiClient: APIClient

    private static let maxAttachedImages = 4

    @State private var session: SessionSummary
    @State private var draftText: String = ""
    @State private var selectedPhotoItems: [PhotosPickerItem] = []
    @State private var attachedImageDataURLs: [String] = []
    @State private var isEncodingImages: Bool = false
    @State private var photoEncodingTask: Task<Void, Never>?
    @State private var showModelSettings: Bool = false
    @State private var showChangesSheet: Bool = false
    @State private var showModePickerDialog: Bool = false
    @State private var showAutoModeConfirmation: Bool = false
    @State private var expandedBannerApprovalID: String? = nil
    @State private var scrollToToolAnchorID: String? = nil
    @State private var pendingModelSwitch: (modelID: String, contextLength: Int)? = nil
    @State private var expandedReasoningIDs: Set<String> = []
    @FocusState private var isComposerFocused: Bool

    init(session: SessionSummary, apiClient: APIClient) {
        self.apiClient = apiClient
        _session = State(initialValue: session)
        _socket = StateObject(wrappedValue: SessionSocket(sessionID: session.id, apiClient: apiClient))
    }

    var body: some View {
        VStack(spacing: 0) {
            compactStatusStrip

            if let loadProgress = socket.modelLoadProgress {
                modelLoadProgressBanner(loadProgress)
            } else if socket.agentState == .loadingModel {
                modelLoadProgressBanner(
                    ModelLoadProgress(
                        modelID: session.modelID,
                        progress: 0.15,
                        detail: socket.statusDetail ?? "Loading model into Mac memory..."
                    )
                )
            }

            if hasPlanOrFocus {
                PlanChecklistView(
                    focus: socket.currentFocus,
                    steps: socket.planSteps,
                    isAgentActive: socket.agentState.isActive
                )
            }

            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        if socket.isLoadingHistory && socket.messages.isEmpty {
                            HStack(spacing: 10) {
                                ProgressView()
                                    .tint(HGTheme.cyan)
                                Text("Loading conversation...")
                                    .font(.subheadline)
                                    .foregroundStyle(HGTheme.textSecondary)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.top, 48)
                        } else if socket.messages.isEmpty {
                            emptyChatPrompt
                        } else {
                            ForEach(socket.messages) { message in
                                messageRow(message)
                                    .id(message.id)
                            }
                        }

                        Color.clear
                            .frame(height: 1)
                            .id("BOTTOM_ANCHOR")
                    }
                    .padding(.horizontal, 14)
                    .padding(.top, 12)
                    .padding(.bottom, 16)
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: socket.streamRevision) { _, _ in
                    withAnimation(.easeOut(duration: 0.16)) {
                        proxy.scrollTo("BOTTOM_ANCHOR", anchor: .bottom)
                    }
                }
                .onChange(of: socket.messages.count) { _, _ in
                    withAnimation(.easeOut(duration: 0.18)) {
                        proxy.scrollTo("BOTTOM_ANCHOR", anchor: .bottom)
                    }
                }
                .onChange(of: scrollToToolAnchorID) { _, targetID in
                    guard let targetID else { return }
                    withAnimation(.easeInOut(duration: 0.25)) {
                        proxy.scrollTo(targetID, anchor: .center)
                    }
                    scrollToToolAnchorID = nil
                }
            }

            if let error = socket.lastError {
                errorBanner(error)
            }

            if let firstQuestion = socket.pendingQuestions.first {
                stickyQuestionBanner(firstQuestion)
            }

            if !socket.pendingApprovals.isEmpty {
                stickyApprovalBanner
            }

            if !socket.queuedSteers.isEmpty {
                queuedSteersStrip
            }

            if shouldShowSlashStrip {
                slashCommandStrip
            }

            composerBar
        }
        .background(HGTheme.background.ignoresSafeArea())
        .navigationTitle(session.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button {
                    showChangesSheet = true
                } label: {
                    Image(systemName: "arrow.triangle.branch")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(HGTheme.cyan)
                }
                .accessibilityLabel("Workspace Changes")

                Button {
                    showModelSettings = true
                } label: {
                    Image(systemName: "slider.horizontal.3")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                }
                .accessibilityLabel("Model and Settings")
            }
        }
        .sheet(isPresented: $showModelSettings) {
            ModelSettingsSheet(
                session: Binding(
                    get: { session },
                    set: { updated in
                        if let updated {
                            session = updated
                        }
                    }
                ),
                onStreamLoadModel: { modelID, contextLength in
                    pendingModelSwitch = (modelID: modelID, contextLength: contextLength)
                    Task {
                        await socket.requestModelLoad(modelID: modelID, contextLength: contextLength)
                    }
                }
            )
            .environmentObject(appState)
        }
        .sheet(isPresented: $showChangesSheet) {
            WorkspaceChangesSheet(session: session, apiClient: apiClient)
        }
        .confirmationDialog("Select Agent Mode", isPresented: $showModePickerDialog, titleVisibility: .visible) {
            ForEach(AgentMode.allCases) { mode in
                Button(mode == session.agentMode ? "\(mode.label) (Active)" : mode.label) {
                    requestAgentModeChange(mode)
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Choose how Hypergravity handles workspace reads, edits, and shell commands.")
        }
        .alert("Enable Auto Mode?", isPresented: $showAutoModeConfirmation) {
            Button("Enable Auto Mode", role: .destructive) {
                Task { await switchAgentMode(.auto) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("In Auto mode, Hypergravity runs shell commands and edits files on your Mac without per-action confirmation.")
        }
        .onChange(of: selectedPhotoItems) { _, newItems in
            guard !newItems.isEmpty else { return }
            photoEncodingTask?.cancel()
            photoEncodingTask = Task { await encodePickedPhotos(newItems) }
        }
        .onAppear {
            configureSocketCallbacks()
            socket.start()
        }
        .onDisappear {
            photoEncodingTask?.cancel()
            photoEncodingTask = nil
            socket.disconnect()
        }
    }

    // MARK: - Top Compact Status Strip

    private var compactStatusStrip: some View {
        HStack(spacing: 8) {
            // Active model quick-switch pill
            Button {
                showModelSettings = true
            } label: {
                HStack(spacing: 5) {
                    if socket.agentState.isActive {
                        ProgressView()
                            .controlSize(.mini)
                            .tint(agentStatusColor)
                    } else {
                        Circle()
                            .fill(socket.connectionState.isConnected ? HGTheme.success : HGTheme.warning)
                            .frame(width: 6.5, height: 6.5)
                    }

                    Text(socket.connectionState.isConnected ? shortModelLabel : socket.connectionState.label)
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(1)

                    Image(systemName: "chevron.down")
                        .font(.system(size: 8.5, weight: .bold))
                        .foregroundStyle(HGTheme.textTertiary)
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(HGTheme.surfaceElevated)
                .clipShape(Capsule())
                .overlay(
                    Capsule().stroke(HGTheme.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)

            // Active mode quick-switch menu pill
            Menu {
                ForEach(AgentMode.allCases) { mode in
                    Button {
                        requestAgentModeChange(mode)
                    } label: {
                        Label(
                            mode == session.agentMode ? "\(mode.label) (Active)" : mode.label,
                            systemImage: mode.systemImage
                        )
                    }
                }
            } label: {
                let modeColor = HGTheme.color(for: session.agentMode)
                HStack(spacing: 4) {
                    Image(systemName: session.agentMode.systemImage)
                        .font(.system(size: 10, weight: .semibold))
                    Text(session.agentMode.label)
                        .font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(modeColor)
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(modeColor.opacity(0.14))
                .clipShape(Capsule())
                .overlay(
                    Capsule().stroke(modeColor.opacity(0.32), lineWidth: 1)
                )
            }

            Spacer(minLength: 4)

            HStack(spacing: 4) {
                Image(systemName: "folder")
                    .font(.system(size: 10))
                Text(session.workspaceName)
                    .font(.system(size: 11, design: .monospaced))
                    .lineLimit(1)
            }
            .foregroundStyle(HGTheme.textTertiary)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(HGTheme.surface)
        .overlay(alignment: .bottom) {
            Divider().overlay(HGTheme.border)
        }
    }

    private func modelLoadProgressBanner(_ progress: ModelLoadProgress) -> some View {
        let modelLabel = appState.displayName(for: progress.modelID)
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                ProgressView()
                    .controlSize(.mini)
                    .tint(HGTheme.cyan)
                Text("Loading \(modelLabel)...")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                    .lineLimit(1)
                Spacer()
                Text(progress.percentText)
                    .font(.system(size: 11.5, weight: .bold, design: .monospaced))
                    .foregroundStyle(HGTheme.cyan)
            }

            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(HGTheme.surfaceElevated)
                    Capsule()
                        .fill(HGTheme.progressGradient)
                        .frame(width: max(12, geo.size.width * progress.clampedProgress))
                        .animation(.easeInOut(duration: 0.25), value: progress.clampedProgress)
                }
            }
            .frame(height: 5)

            if let detail = progress.detail, !detail.isEmpty {
                Text(detail)
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundStyle(HGTheme.textSecondary)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .background(HGTheme.surface.opacity(0.96))
        .overlay(alignment: .bottom) {
            Divider().overlay(HGTheme.cyan.opacity(0.35))
        }
    }

    private var hasPlanOrFocus: Bool {
        if !socket.planSteps.isEmpty { return true }
        if let focus = socket.currentFocus, !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return true
        }
        return false
    }

    private var shortModelLabel: String {
        appState.displayName(for: session.modelID)
    }

    private var agentStatusColor: Color {
        switch socket.agentState {
        case .idle: return HGTheme.success
        case .loadingModel: return HGTheme.cyan
        case .thinking: return HGTheme.violet
        case .streaming: return HGTheme.accent
        case .waitingApproval: return HGTheme.warning
        case .waitingAnswer: return HGTheme.cyan
        case .runningTool: return HGTheme.cyan
        }
    }

    // MARK: - Empty State

    private var emptyChatPrompt: some View {
        VStack(spacing: 12) {
            ZStack {
                Circle()
                    .fill(HGTheme.accentSoft)
                    .frame(width: 58, height: 58)
                Image(systemName: "sparkles")
                    .font(.system(size: 24, weight: .semibold))
                    .foregroundStyle(HGTheme.brandGradient)
            }
            Text(shortModelLabel)
                .font(.headline)
                .foregroundStyle(HGTheme.textPrimary)
                .multilineTextAlignment(.center)
            Text("Working in \(session.workspacePath)")
                .font(.system(size: 11.5, design: .monospaced))
                .foregroundStyle(HGTheme.textSecondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)

            HStack(spacing: 8) {
                StatusPill(
                    text: session.agentMode.label,
                    systemImage: session.agentMode.systemImage,
                    tint: HGTheme.color(for: session.agentMode)
                )
                StatusPill(text: session.reasoningEffort.fullLabel, tint: HGTheme.accent)
                StatusPill(
                    text: ContextLengthOption.nearest(to: session.contextLength).label,
                    tint: HGTheme.cyan
                )
            }
            .padding(.top, 2)

            Text(session.agentMode.shortDescription)
                .font(.caption)
                .foregroundStyle(HGTheme.textTertiary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 28)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 48)
    }

    // MARK: - Message Rendering

    @ViewBuilder
    private func messageRow(_ message: ChatMessage) -> some View {
        switch message.role {
        case .user:
            userBubble(message)
        case .steer:
            steerCallout(message)
        case .assistant:
            assistantMessageBlock(message)
        case .tool:
            EmptyView()
        }
    }

    private func userBubble(_ message: ChatMessage) -> some View {
        HStack {
            Spacer(minLength: 44)
            VStack(alignment: .trailing, spacing: 8) {
                if !message.imageDataURLs.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            ForEach(Array(message.imageDataURLs.enumerated()), id: \.offset) { _, dataURL in
                                DataURLThumbnailView(dataURL: dataURL, size: 92)
                            }
                        }
                    }
                }

                if !message.content.isEmpty {
                    Text(message.content)
                        .font(.system(size: 15))
                        .foregroundStyle(.white)
                        .textSelection(.enabled)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .background(HGTheme.accent.opacity(0.9))
                        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                }
            }
        }
    }

    private func steerCallout(_ message: ChatMessage) -> some View {
        HStack(spacing: 0) {
            Rectangle()
                .fill(HGTheme.cyan)
                .frame(width: 3)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 5) {
                    Image(systemName: "arrow.triangle.turn.up.right.diamond.fill")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(HGTheme.cyan)
                    Text("STEERED")
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(HGTheme.cyan)
                        .tracking(0.6)
                    Spacer()
                    let time = TimestampFormatter.shortTime(from: message.createdAt)
                    if !time.isEmpty {
                        Text(time)
                            .font(.caption2)
                            .foregroundStyle(HGTheme.textTertiary)
                    }
                }

                Text(message.content)
                    .font(.system(size: 13.5, weight: .medium))
                    .foregroundStyle(HGTheme.textPrimary)
                    .textSelection(.enabled)
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 8)
        }
        .background(HGTheme.cyanSoft.opacity(0.6))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(HGTheme.cyan.opacity(0.28), lineWidth: 1)
        )
    }

    private func assistantMessageBlock(_ message: ChatMessage) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if let reasoning = message.reasoningContent,
               !reasoning.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                thinkingDisclosure(
                    messageID: message.id,
                    reasoning: reasoning,
                    isStreamingReasoning: socket.agentState == .thinking && message.id == socket.messages.last?.id
                )
            }

            if !message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                MarkdownContentView(text: message.content)
            }

            if !message.toolCalls.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(message.toolCalls) { toolCall in
                        if let matchingQuestion = socket.pendingQuestion(for: toolCall, inMessageID: message.id) {
                            QuestionCardView(
                                question: matchingQuestion,
                                isSubmitting: socket.submittingQuestionIDs.contains(matchingQuestion.id)
                            ) { answer in
                                Task { await socket.answerQuestion(questionID: matchingQuestion.id, answer: answer) }
                            }
                            .id("TOOL_\(message.id)_\(toolCall.id)")
                        } else {
                            let matchingApproval = socket.pendingApproval(for: toolCall, inMessageID: message.id)
                            let approvalID = toolCall.approvalID ?? matchingApproval?.id
                            ToolCallCardView(
                                toolCall: toolCall,
                                approval: matchingApproval,
                                isSubmittingApproval: approvalID.map { socket.submittingApprovalIDs.contains($0) } ?? false
                            ) { id, decision in
                                Task { await socket.sendApproval(approvalID: id, decision: decision) }
                            }
                            .id("TOOL_\(message.id)_\(toolCall.id)")
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 2)
    }

    private func thinkingDisclosure(messageID: String, reasoning: String, isStreamingReasoning: Bool) -> some View {
        let isExpanded = expandedReasoningIDs.contains(messageID)
        return VStack(alignment: .leading, spacing: 0) {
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
                    Text(isStreamingReasoning ? "Thinking..." : "Thinking")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(HGTheme.textSecondary)
                    if isStreamingReasoning {
                        ProgressView()
                            .controlSize(.mini)
                            .tint(HGTheme.violet)
                    }
                    Spacer()
                    Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(HGTheme.textTertiary)
                }
                .padding(.horizontal, 11)
                .padding(.vertical, 8)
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
        .background(HGTheme.surface.opacity(0.75))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(HGTheme.border, lineWidth: 1)
        )
    }

    // MARK: - Sticky Pending Question & Approval Banners

    private func stickyQuestionBanner(_ question: UserQuestion) -> some View {
        QuestionCardView(
            question: question,
            isSubmitting: socket.submittingQuestionIDs.contains(question.id)
        ) { answer in
            Task { await socket.answerQuestion(questionID: question.id, answer: answer) }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(HGTheme.background.opacity(0.95))
    }

    private var stickyApprovalBanner: some View {
        let approval = socket.pendingApprovals[0]
        let isSubmitting = socket.submittingApprovalIDs.contains(approval.id)
        let isReviewExpanded = expandedBannerApprovalID == approval.id

        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Image(systemName: "exclamationmark.shield.fill")
                    .foregroundStyle(HGTheme.warning)
                VStack(alignment: .leading, spacing: 2) {
                    Text(socket.pendingApprovals.count == 1
                         ? "Approval Required (\(approval.toolName))"
                         : "\(socket.pendingApprovals.count) Approvals Pending (\(approval.toolName))")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(HGTheme.warning)
                    Text(approval.summary)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(isReviewExpanded ? nil : 2)
                }
                Spacer()
                if isReviewExpanded {
                    Button {
                        withAnimation(.easeInOut(duration: 0.16)) {
                            expandedBannerApprovalID = nil
                        }
                    } label: {
                        Image(systemName: "chevron.down")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(HGTheme.textSecondary)
                            .padding(6)
                    }
                    .buttonStyle(.plain)
                }
            }

            // Full review details must be inspected before positive approval is enabled (H18).
            if isReviewExpanded {
                VStack(alignment: .leading, spacing: 8) {
                    if let cmd = approval.command, !cmd.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("FULL COMMAND")
                                .font(.system(size: 9.5, weight: .bold, design: .monospaced))
                                .foregroundStyle(HGTheme.textTertiary)
                            ScrollView([.horizontal, .vertical], showsIndicators: true) {
                                Text("$ \(cmd)")
                                    .font(.system(size: 11.5, design: .monospaced))
                                    .foregroundStyle(HGTheme.cyan)
                                    .textSelection(.enabled)
                                    .padding(8)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            .frame(maxHeight: 110)
                            .background(HGTheme.codeBackground)
                            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .stroke(HGTheme.border, lineWidth: 1)
                            )
                        }
                    }

                    if let diff = approval.diffPreview, !diff.isEmpty {
                        UnifiedDiffView(diff: diff, maxHeight: 160)
                    } else if approval.command == nil && !approval.argumentsJSON.isEmpty && approval.argumentsJSON != "{}" {
                        ScrollView([.horizontal, .vertical], showsIndicators: true) {
                            Text(approval.argumentsJSON)
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(HGTheme.textPrimary)
                                .textSelection(.enabled)
                                .padding(8)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .frame(maxHeight: 110)
                        .background(HGTheme.codeBackground)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .stroke(HGTheme.border, lineWidth: 1)
                        )
                    }
                }

                HStack(spacing: 8) {
                    Button {
                        Task { await socket.sendApproval(approvalID: approval.id, decision: .approve) }
                    } label: {
                        Text("Approve")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(.black)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 8)
                            .background(HGTheme.success)
                            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .disabled(isSubmitting)

                    Button {
                        Task { await socket.sendApproval(approvalID: approval.id, decision: .reject) }
                    } label: {
                        Text("Reject")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(HGTheme.danger)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 8)
                            .background(HGTheme.danger.opacity(0.16))
                            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .disabled(isSubmitting)

                    Button {
                        Task { await socket.sendApproval(approvalID: approval.id, decision: .approveSession) }
                    } label: {
                        Text("Auto")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(HGTheme.warning)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(HGTheme.warning.opacity(0.15))
                            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .disabled(isSubmitting)
                }
            } else {
                HStack(spacing: 8) {
                    Button {
                        withAnimation(.easeInOut(duration: 0.18)) {
                            expandedBannerApprovalID = approval.id
                        }
                        if let msgID = socket.owningMessageID(forApprovalID: approval.id) {
                            scrollToToolAnchorID = "TOOL_\(msgID)_\(approval.toolCallID)"
                        }
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "eye.fill")
                                .font(.caption2.weight(.bold))
                            Text("Review & Approve")
                                .font(.caption.weight(.bold))
                        }
                        .foregroundStyle(.black)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                        .background(HGTheme.warning)
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .disabled(isSubmitting)

                    Button {
                        Task { await socket.sendApproval(approvalID: approval.id, decision: .reject) }
                    } label: {
                        Text("Reject")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(HGTheme.danger)
                            .padding(.horizontal, 18)
                            .padding(.vertical, 8)
                            .background(HGTheme.danger.opacity(0.16))
                            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .disabled(isSubmitting)
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(HGTheme.surfaceElevated)
        .overlay(alignment: .top) {
            Rectangle().fill(HGTheme.warning.opacity(0.6)).frame(height: 1.5)
        }
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.caption)
                .foregroundStyle(HGTheme.danger)
            Text(message)
                .font(.caption)
                .foregroundStyle(HGTheme.danger)
                .lineLimit(2)
            Spacer()
            Button {
                socket.lastError = nil
            } label: {
                Image(systemName: "xmark")
                    .font(.caption2.bold())
                    .foregroundStyle(HGTheme.textSecondary)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(HGTheme.danger.opacity(0.12))
    }

    // MARK: - Queued Steers Strip

    private var queuedSteersStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(socket.queuedSteers) { steer in
                    HStack(spacing: 6) {
                        Image(systemName: steer.mode == .interrupt ? "bolt.fill" : "clock.arrow.circlepath")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(HGTheme.cyan)
                        Text("Queued steer: \"\(steer.content)\"")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(HGTheme.textPrimary)
                            .lineLimit(1)
                            .frame(maxWidth: 230, alignment: .leading)
                        let isCancelling = socket.cancellingSteerIDs.contains(steer.id)
                        Button {
                            Task { await socket.cancelSteer(steerID: steer.id) }
                        } label: {
                            if isCancelling {
                                ProgressView()
                                    .controlSize(.mini)
                                    .tint(HGTheme.cyan)
                            } else {
                                Image(systemName: "xmark.circle.fill")
                                    .font(.system(size: 13))
                                    .foregroundStyle(HGTheme.textSecondary)
                            }
                        }
                        .buttonStyle(.plain)
                        .disabled(isCancelling)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(HGTheme.cyanSoft)
                    .clipShape(Capsule())
                    .overlay(
                        Capsule().stroke(HGTheme.cyan.opacity(0.4), lineWidth: 1)
                    )
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
        }
        .background(HGTheme.surface)
        .overlay(alignment: .top) {
            Divider().overlay(HGTheme.border)
        }
    }

    // MARK: - Slash Command Quick Strip

    private struct SlashCommandItem: Identifiable {
        let id: String
        let command: String
        let icon: String
        let hint: String
    }

    private var allSlashCommands: [SlashCommandItem] {
        [
            SlashCommandItem(id: "model", command: "/model", icon: "cpu", hint: "Switch model"),
            SlashCommandItem(id: "diff", command: "/diff", icon: "arrow.triangle.branch", hint: "Git diff"),
            SlashCommandItem(id: "mode", command: "/mode", icon: "sparkles", hint: "Switch mode"),
            SlashCommandItem(id: "stop", command: "/stop", icon: "stop.circle", hint: "Stop run")
        ]
    }

    private var filteredSlashCommands: [SlashCommandItem] {
        let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix("/") {
            let lowered = trimmed.lowercased()
            let matches = allSlashCommands.filter { $0.command.hasPrefix(lowered) }
            return matches.isEmpty ? allSlashCommands : matches
        }
        return allSlashCommands
    }

    private var shouldShowSlashStrip: Bool {
        let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.hasPrefix("/") || (trimmed.isEmpty && attachedImageDataURLs.isEmpty)
    }

    private var slashCommandStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 7) {
                ForEach(filteredSlashCommands) { item in
                    Button {
                        executeSlashCommand(item.command)
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: item.icon)
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundStyle(HGTheme.cyan)
                            Text(item.command)
                                .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                .foregroundStyle(HGTheme.textPrimary)
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(HGTheme.surfaceElevated)
                        .clipShape(Capsule())
                        .overlay(
                            Capsule().stroke(HGTheme.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
        }
        .background(HGTheme.surface.opacity(0.95))
        .overlay(alignment: .top) {
            Divider().overlay(HGTheme.border)
        }
    }

    // MARK: - Mid-Turn Steering Composer Bar

    private var composerBar: some View {
        VStack(spacing: 8) {
            if !attachedImageDataURLs.isEmpty || isEncodingImages {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(Array(attachedImageDataURLs.enumerated()), id: \.offset) { idx, dataURL in
                            ZStack(alignment: .topTrailing) {
                                DataURLThumbnailView(dataURL: dataURL, size: 58)
                                Button {
                                    attachedImageDataURLs.remove(at: idx)
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .font(.system(size: 17))
                                        .foregroundStyle(.white, .black.opacity(0.75))
                                }
                                .offset(x: 5, y: -5)
                            }
                            .padding(.top, 5)
                            .padding(.trailing, 5)
                        }
                        if isEncodingImages {
                            ProgressView()
                                .frame(width: 58, height: 58)
                        }
                    }
                    .padding(.horizontal, 14)
                }
            }

            HStack(alignment: .bottom, spacing: 8) {
                let remainingSlots = max(0, Self.maxAttachedImages - attachedImageDataURLs.count)
                PhotosPicker(
                    selection: $selectedPhotoItems,
                    maxSelectionCount: max(1, remainingSlots),
                    matching: .images
                ) {
                    Image(systemName: "photo.badge.plus")
                        .font(.system(size: 18, weight: .medium))
                        .foregroundStyle(remainingSlots == 0 ? HGTheme.textTertiary : HGTheme.textSecondary)
                        .frame(width: 36, height: 36)
                        .background(HGTheme.surfaceElevated)
                        .clipShape(Circle())
                }
                .disabled(socket.agentState.isActive || remainingSlots == 0 || isEncodingImages)

                TextField(
                    socket.agentState.canSteer ? "Steer agent mid-turn..." : "Message Hypergravity...",
                    text: $draftText,
                    axis: .vertical
                )
                .font(.system(size: 15))
                .foregroundStyle(HGTheme.textPrimary)
                .lineLimit(1...5)
                .focused($isComposerFocused)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(HGTheme.surfaceElevated)
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 18, style: .continuous)
                        .stroke(
                            socket.agentState.canSteer ? HGTheme.cyan.opacity(0.4) : HGTheme.border,
                            lineWidth: 1
                        )
                )

                if socket.agentState.canSteer {
                    if hasDraftText {
                        // Queue steering note (default send arrow)
                        Button {
                            sendSteerDraft(mode: .queue)
                        } label: {
                            Image(systemName: "arrow.up")
                                .font(.system(size: 14, weight: .bold))
                                .foregroundStyle(.black)
                                .frame(width: 34, height: 34)
                                .background(HGTheme.cyan)
                                .clipShape(Circle())
                        }
                        .accessibilityLabel("Queue steering note")

                        // Steer Now (interrupt and redirect immediately)
                        Button {
                            sendSteerDraft(mode: .interrupt)
                        } label: {
                            Image(systemName: "bolt.fill")
                                .font(.system(size: 14, weight: .bold))
                                .foregroundStyle(.white)
                                .frame(width: 34, height: 34)
                                .background(HGTheme.violet)
                                .clipShape(Circle())
                        }
                        .accessibilityLabel("Steer Now")
                    }

                    // Always-available Stop button while active
                    Button {
                        Task { await socket.stopGeneration() }
                    } label: {
                        Image(systemName: "stop.fill")
                            .font(.system(size: 13, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 34, height: 34)
                            .background(HGTheme.danger)
                            .clipShape(Circle())
                    }
                    .accessibilityLabel("Stop Generation")
                } else {
                    Button {
                        sendCurrentDraft()
                    } label: {
                        Image(systemName: "arrow.up")
                            .font(.system(size: 15, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 36, height: 36)
                            .background(canSend ? HGTheme.accent : HGTheme.surfaceElevated)
                            .clipShape(Circle())
                    }
                    .disabled(!canSend)
                }
            }
            .padding(.horizontal, 12)
            .padding(.bottom, 10)
            .padding(.top, 8)
        }
        .background(HGTheme.surface)
        .overlay(alignment: .top) {
            Divider().overlay(HGTheme.border)
        }
    }

    private var hasDraftText: Bool {
        !draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var canSend: Bool {
        (hasDraftText || !attachedImageDataURLs.isEmpty) && !isEncodingImages
    }

    // MARK: - Actions

    private func sendCurrentDraft() {
        let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix("/") && attachedImageDataURLs.isEmpty {
            if handleTypedSlashCommand(trimmed) {
                draftText = ""
                isComposerFocused = false
                return
            }
        }

        let text = draftText
        let images = attachedImageDataURLs
        draftText = ""
        attachedImageDataURLs = []
        isComposerFocused = false

        Task {
            let sent = await socket.sendMessage(content: text, images: images)
            if !sent {
                // Preserve draft and attachments if sending failed (M03).
                if draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    draftText = text
                }
                if attachedImageDataURLs.isEmpty && !images.isEmpty {
                    attachedImageDataURLs = images
                }
            }
        }
    }

    private func sendSteerDraft(mode: SteerMode) {
        let trimmed = draftText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if trimmed.hasPrefix("/") && handleTypedSlashCommand(trimmed) {
            draftText = ""
            isComposerFocused = false
            return
        }

        let originalText = draftText
        draftText = ""
        isComposerFocused = false
        Task {
            let sent = await socket.sendSteer(content: trimmed, mode: mode)
            if !sent && draftText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                draftText = originalText
            }
        }
    }

    private func executeSlashCommand(_ command: String) {
        draftText = ""
        isComposerFocused = false
        _ = handleTypedSlashCommand(command)
    }

    private func handleTypedSlashCommand(_ raw: String) -> Bool {
        let parts = raw.split(separator: " ").map(String.init)
        guard let cmd = parts.first?.lowercased() else { return false }

        switch cmd {
        case "/model":
            showModelSettings = true
            return true
        case "/diff":
            showChangesSheet = true
            return true
        case "/stop":
            Task { await socket.stopGeneration() }
            return true
        case "/mode":
            // Never cycle modes on missing or unrecognized args (H16).
            if parts.count == 1 {
                showModePickerDialog = true
            } else if parts.count == 2, let target = AgentMode(rawValue: parts[1].lowercased()) {
                requestAgentModeChange(target)
            } else {
                let provided = parts.dropFirst().joined(separator: " ")
                socket.lastError = "Unknown mode \"\(provided)\". Valid modes: ask, plan, agent, auto."
            }
            return true
        default:
            return false
        }
    }

    private func requestAgentModeChange(_ mode: AgentMode) {
        guard mode != session.agentMode else { return }
        if mode == .auto {
            showAutoModeConfirmation = true
        } else {
            Task { await switchAgentMode(mode) }
        }
    }

    private func switchAgentMode(_ mode: AgentMode) async {
        guard mode != session.agentMode else { return }
        do {
            let updated = try await appState.updateSession(id: session.id, agentMode: mode)
            session = updated
        } catch {
            socket.lastError = error.localizedDescription
        }
    }

    private func encodePickedPhotos(_ items: [PhotosPickerItem]) async {
        isEncodingImages = true
        defer {
            isEncodingImages = false
            selectedPhotoItems = []
        }

        var failedCount = 0
        var skippedOverLimitCount = 0

        for item in items {
            if Task.isCancelled { return }
            guard attachedImageDataURLs.count < Self.maxAttachedImages else {
                skippedOverLimitCount += 1
                continue
            }

            do {
                guard let data = try await item.loadTransferable(type: Data.self) else {
                    failedCount += 1
                    continue
                }
                guard let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: data) else {
                    failedCount += 1
                    continue
                }
                if Task.isCancelled { return }
                guard attachedImageDataURLs.count < Self.maxAttachedImages else {
                    skippedOverLimitCount += 1
                    continue
                }
                if !attachedImageDataURLs.contains(encoded) {
                    attachedImageDataURLs.append(encoded)
                }
            } catch {
                failedCount += 1
            }
        }

        if failedCount > 0 && skippedOverLimitCount > 0 {
            socket.lastError = "\(failedCount) photo(s) failed to encode, and \(skippedOverLimitCount) skipped (max \(Self.maxAttachedImages) images)."
        } else if failedCount > 0 {
            socket.lastError = "Could not load or encode \(failedCount) selected photo(s)."
        } else if skippedOverLimitCount > 0 {
            socket.lastError = "You can attach up to \(Self.maxAttachedImages) images per message."
        }
    }

    private func configureSocketCallbacks() {
        socket.onSessionUpdated = { updated in
            session = updated
            appState.upsertLocalSession(updated)
        }
        socket.onTurnCompleted = { _ in
            Task {
                await appState.refreshSessions()
                if let refreshed = appState.sessions.first(where: { $0.id == session.id }) {
                    session = refreshed
                }
            }
        }
        socket.onAutoApproveEnabled = {
            session.autoApprove = true
            appState.upsertLocalSession(session)
        }
        socket.onPendingApprovalsChanged = { hasPending in
            session.hasPendingApproval = hasPending
            appState.setPendingApprovalFlag(sessionID: session.id, hasPending: hasPending)
            if !hasPending {
                expandedBannerApprovalID = nil
            }
        }
        socket.onPendingQuestionsChanged = { hasPending in
            session.hasPendingQuestion = hasPending
            appState.setPendingQuestionFlag(sessionID: session.id, hasPending: hasPending)
        }
        socket.onModelLoaded = { loadedModelID in
            Task {
                // Commit session model/context PATCH only after the model load succeeded (M04).
                if let pending = pendingModelSwitch, pending.modelID == loadedModelID {
                    pendingModelSwitch = nil
                    do {
                        let updated = try await appState.updateSession(
                            id: session.id,
                            modelID: pending.modelID,
                            contextLength: pending.contextLength
                        )
                        session = updated
                    } catch {
                        socket.lastError = error.localizedDescription
                    }
                }
                await appState.refreshModelsAndStatus()
            }
        }
        socket.onModelLoadFailed = { failedModelID in
            if pendingModelSwitch?.modelID == failedModelID {
                pendingModelSwitch = nil
            }
        }
    }
}
