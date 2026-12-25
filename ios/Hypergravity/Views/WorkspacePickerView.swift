import SwiftUI

struct WorkspacePickerView: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    let onSessionCreated: (SessionSummary) -> Void

    @State private var workspaceResponse: WorkspaceResponse?
    @State private var selectedPath: String = ""
    @State private var selectedModelID: String = ""
    @State private var agentMode: AgentMode = .agent
    @State private var sandboxPolicy: SandboxPolicy = .workspace
    @State private var reasoningEffort: ReasoningEffort = .medium
    @State private var contextLength: ContextLengthOption = .k32
    @State private var autoApprove: Bool = false
    @State private var modelSearch: String = ""
    @State private var isLoadingFolder: Bool = false
    @State private var isCreating: Bool = false
    @State private var errorMessage: String?
    @State private var fallbackNotice: String?
    @State private var browseTask: Task<Void, Never>?
    @State private var activeBrowseRequestID: UUID?
    @State private var showAutoModeConfirmation: Bool = false

    private var filteredModels: [ModelInfo] {
        let q = modelSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return appState.models }
        return appState.models.filter {
            $0.displayName.localizedCaseInsensitiveContains(q)
            || $0.id.localizedCaseInsensitiveContains(q)
            || $0.quantFormat.localizedCaseInsensitiveContains(q)
            || $0.paramsLabel.localizedCaseInsensitiveContains(q)
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                CosmicBackgroundView()

                List {
                    workspaceSection
                    agentModeSection
                    sandboxPolicySection
                    modelSection
                    advancedControlsSection

                    if let fallbackNotice {
                        Section {
                            HStack(alignment: .top, spacing: 8) {
                                Image(systemName: "info.circle.fill")
                                    .foregroundStyle(HGTheme.amberGold)
                                Text(fallbackNotice)
                                    .font(.footnote)
                                    .foregroundStyle(HGTheme.amberGold)
                            }
                        }
                        .listRowBackground(HGTheme.amberGoldSoft)
                    }

                    if let errorMessage {
                        Section {
                            VStack(alignment: .leading, spacing: 8) {
                                Text(errorMessage)
                                    .font(.footnote)
                                    .foregroundStyle(HGTheme.danger)
                                Button("Browse Home Folder") {
                                    triggerLoadDirectory(path: nil, allowFallbackToDefault: false)
                                }
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(HGTheme.cyan)
                            }
                        }
                        .listRowBackground(HGTheme.danger.opacity(0.14))
                    }
                }
                .listStyle(.insetGrouped)
                .scrollContentBackground(.hidden)
            }
            .navigationTitle("New Session")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button {
                        Task { await createSession() }
                    } label: {
                        if isCreating {
                            ProgressView()
                        } else {
                            Text("Start")
                                .fontWeight(.semibold)
                        }
                    }
                    .disabled(selectedPath.isEmpty || isLoadingFolder || errorMessage != nil || isCreating)
                }
            }
            .alert("Enable Auto Mode?", isPresented: $showAutoModeConfirmation) {
                Button("Enable Auto Mode", role: .destructive) {
                    agentMode = .auto
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("In Auto mode, Hypergravity runs shell commands and edits files on your Mac without per-action confirmation.")
            }
            .task {
                if selectedModelID.isEmpty {
                    selectedModelID = appState.preferredDefaultModelID
                }
                if appState.models.isEmpty {
                    await appState.refreshModelsAndStatus()
                    if selectedModelID.isEmpty {
                        selectedModelID = appState.preferredDefaultModelID
                    }
                }
                let initialPath = appState.serverStatus?.defaultWorkspace
                triggerLoadDirectory(path: initialPath, allowFallbackToDefault: true)
            }
            .onDisappear {
                browseTask?.cancel()
                browseTask = nil
            }
        }
    }

    // MARK: - Sections

    private var workspaceSection: some View {
        Section {
            if let quickPaths = workspaceResponse?.quickPaths, !quickPaths.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(quickPaths) { quick in
                            let isSelected = selectedPath == quick.path
                            Button {
                                triggerLoadDirectory(path: quick.path)
                            } label: {
                                HStack(spacing: 5) {
                                    Image(systemName: "folder.fill")
                                        .font(.caption)
                                    Text(quick.name)
                                        .font(.caption.weight(.semibold))
                                }
                                .foregroundStyle(isSelected ? .black : HGTheme.textPrimary)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 7)
                                .background(isSelected ? HGTheme.cyan : HGTheme.glassFillElevated)
                                .clipShape(Capsule())
                                .overlay(
                                    Capsule().stroke(isSelected ? Color.white.opacity(0.35) : HGTheme.border, lineWidth: 0.85)
                                )
                                .shadow(color: isSelected ? HGTheme.cyan.opacity(0.4) : .clear, radius: 7)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.vertical, 4)
                }
                .listRowInsets(EdgeInsets(top: 6, leading: 12, bottom: 6, trailing: 12))
                .listRowBackground(HGTheme.glassFill)
            }

            HStack(spacing: 10) {
                Image(systemName: "terminal")
                    .foregroundStyle(HGTheme.cyan)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Selected Workspace")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                    Text(selectedPath.isEmpty ? "Loading..." : selectedPath)
                        .font(.system(size: 12.5, design: .monospaced))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(2)
                }
                Spacer()
                if isLoadingFolder {
                    ProgressView()
                }
            }
            .listRowBackground(HGTheme.glassFill)

            if let parent = workspaceResponse?.parentPath, !parent.isEmpty, parent != workspaceResponse?.currentPath {
                Button {
                    triggerLoadDirectory(path: parent)
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "arrow.turn.left.up")
                            .foregroundStyle(HGTheme.textSecondary)
                        Text("Up to \((parent as NSString).lastPathComponent.isEmpty ? "/" : (parent as NSString).lastPathComponent)")
                            .font(.subheadline)
                            .foregroundStyle(HGTheme.textSecondary)
                    }
                }
                .listRowBackground(HGTheme.glassFill)
            }

            if let entries = workspaceResponse?.entries {
                if entries.isEmpty {
                    Text("No subfolders here")
                        .font(.footnote)
                        .foregroundStyle(HGTheme.textTertiary)
                        .listRowBackground(HGTheme.glassFill)
                } else {
                    ForEach(entries.filter(\.isDir)) { entry in
                        Button {
                            triggerLoadDirectory(path: entry.path)
                        } label: {
                            HStack(spacing: 10) {
                                Image(systemName: "folder")
                                    .foregroundStyle(HGTheme.accent)
                                Text(entry.name)
                                    .font(.subheadline)
                                    .foregroundStyle(HGTheme.textPrimary)
                                Spacer()
                                Image(systemName: "chevron.right")
                                    .font(.caption2)
                                    .foregroundStyle(HGTheme.textTertiary)
                            }
                        }
                        .listRowBackground(HGTheme.glassFill)
                    }
                }
            }
        } header: {
            Text("Mac Workspace")
        }
    }

    private var agentModeSection: some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                Picker(
                    "Agent Mode",
                    selection: Binding(
                        get: { agentMode },
                        set: { newMode in
                            if newMode == .auto && agentMode != .auto {
                                showAutoModeConfirmation = true
                            } else {
                                agentMode = newMode
                            }
                        }
                    )
                ) {
                    ForEach(AgentMode.allCases) { mode in
                        Text(mode.label).tag(mode)
                    }
                }
                .pickerStyle(.segmented)

                HStack(spacing: 6) {
                    Image(systemName: agentMode.systemImage)
                        .font(.caption)
                        .foregroundStyle(HGTheme.color(for: agentMode))
                    Text(agentMode.shortDescription)
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)
        } header: {
            Text("Agent Mode")
        }
    }

    private var sandboxPolicySection: some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                Picker("Shell Sandbox", selection: $sandboxPolicy) {
                    ForEach(SandboxPolicy.allCases) { policy in
                        Text(policy.label).tag(policy)
                    }
                }
                .pickerStyle(.segmented)

                HStack(spacing: 6) {
                    Image(systemName: sandboxPolicy.systemImage)
                        .font(.caption)
                        .foregroundStyle(HGTheme.color(for: sandboxPolicy))
                    Text(sandboxPolicy.shortDescription)
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)
        } header: {
            Text("Shell Sandbox")
        }
    }

    private var modelSection: some View {
        Section {
            if appState.models.count > 5 {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textTertiary)
                    TextField("Filter local models...", text: $modelSearch)
                        .font(.subheadline)
                        .foregroundStyle(HGTheme.textPrimary)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                .listRowBackground(HGTheme.glassFill)
            }

            if appState.models.isEmpty {
                HStack {
                    Text(selectedModelID.isEmpty ? "muse-glimmer-1.5-30b-mlx" : selectedModelID)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(HGTheme.textPrimary)
                    Spacer()
                    StatusPill(text: "Default", tint: HGTheme.textSecondary)
                }
                .listRowBackground(HGTheme.glassFill)
            } else {
                ForEach(filteredModels) { model in
                    let isSelected = selectedModelID == model.id
                    Button {
                        selectedModelID = model.id
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(isSelected ? HGTheme.cyan : HGTheme.textTertiary)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(model.displayName)
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(HGTheme.textPrimary)
                                    .lineLimit(2)

                                HStack(spacing: 6) {
                                    if model.loaded {
                                        StatusPill(text: "Loaded", systemImage: "bolt.fill", tint: HGTheme.success)
                                    }
                                    if !model.quantFormat.isEmpty {
                                        Text(model.quantFormat)
                                            .font(.caption2.weight(.semibold))
                                            .foregroundStyle(HGTheme.accent)
                                    }
                                    if !model.paramsLabel.isEmpty {
                                        Text(model.paramsLabel)
                                            .font(.caption2.monospacedDigit())
                                            .foregroundStyle(HGTheme.textSecondary)
                                    }
                                    if !model.formattedSize.isEmpty {
                                        Text(model.formattedSize)
                                            .font(.caption2.monospacedDigit())
                                            .foregroundStyle(HGTheme.textTertiary)
                                    }
                                    if model.isVision {
                                        Image(systemName: "eye")
                                            .font(.caption2)
                                            .foregroundStyle(HGTheme.info)
                                    }
                                    if model.isAbliterated {
                                        Text("Abliterated")
                                            .font(.caption2.weight(.medium))
                                            .foregroundStyle(HGTheme.violet)
                                    }
                                }
                            }
                            Spacer()
                        }
                    }
                    .listRowBackground(HGTheme.glassFill)
                }
            }
        } header: {
            Text("Local Model")
        }
    }

    private var advancedControlsSection: some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                Text("Reasoning Effort")
                    .font(.subheadline)
                    .foregroundStyle(HGTheme.textPrimary)
                Picker("Reasoning Effort", selection: $reasoningEffort) {
                    ForEach(ReasoningEffort.allCases) { effort in
                        Text(effort.label).tag(effort)
                    }
                }
                .pickerStyle(.segmented)
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)

            VStack(alignment: .leading, spacing: 8) {
                Text("Context Length")
                    .font(.subheadline)
                    .foregroundStyle(HGTheme.textPrimary)
                Picker("Context Length", selection: $contextLength) {
                    ForEach(ContextLengthOption.allCases) { opt in
                        Text(opt.label).tag(opt)
                    }
                }
                .pickerStyle(.segmented)
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)

            Toggle(isOn: $autoApprove) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Auto-approve File Edits & Shell")
                        .font(.subheadline)
                        .foregroundStyle(HGTheme.textPrimary)
                    Text("Off by default: Hypergravity asks before running commands or modifying files.")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }
            .tint(HGTheme.warning)
            .listRowBackground(HGTheme.glassFill)
        } header: {
            Text("Agent Controls")
        }
    }

    // MARK: - Actions

    private func triggerLoadDirectory(path: String?, allowFallbackToDefault: Bool = false) {
        browseTask?.cancel()
        let requestID = UUID()
        activeBrowseRequestID = requestID
        // Invalidate previous selection synchronously so Start cannot submit a stale directory (M08).
        selectedPath = ""
        isLoadingFolder = true
        errorMessage = nil
        if !allowFallbackToDefault {
            fallbackNotice = nil
        }

        browseTask = Task {
            await loadDirectory(
                path: path,
                requestID: requestID,
                allowFallbackToDefault: allowFallbackToDefault
            )
        }
    }

    private func loadDirectory(
        path: String?,
        requestID: UUID,
        allowFallbackToDefault: Bool
    ) async {
        guard let client = appState.apiClient else {
            if activeBrowseRequestID == requestID {
                isLoadingFolder = false
                errorMessage = APIError.notConfigured.localizedDescription
            }
            return
        }

        do {
            let response = try await client.fetchWorkspaces(path: path)
            guard !Task.isCancelled, activeBrowseRequestID == requestID else { return }
            workspaceResponse = response
            selectedPath = response.currentPath
            errorMessage = nil
            isLoadingFolder = false
        } catch is CancellationError {
            return
        } catch {
            guard !Task.isCancelled, activeBrowseRequestID == requestID else { return }

            // On 400/403/404 for the initial default path, retry once without `path` so
            // a missing default folder never blocks session creation (M07).
            if allowFallbackToDefault,
               let requestedPath = path, !requestedPath.isEmpty,
               shouldFallbackToHome(for: error) {
                fallbackNotice = "Default folder \"\(requestedPath)\" is unavailable. Showing Home directory instead."
                await loadDirectory(path: nil, requestID: requestID, allowFallbackToDefault: false)
                return
            }

            selectedPath = ""
            errorMessage = error.localizedDescription
            isLoadingFolder = false
        }
    }

    private func shouldFallbackToHome(for error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        if let code = apiError.statusCode {
            return code == 400 || code == 403 || code == 404
        }
        return false
    }

    private func createSession() async {
        let targetPath = selectedPath
        guard !targetPath.isEmpty, !isLoadingFolder, errorMessage == nil else { return }

        isCreating = true
        defer { isCreating = false }
        errorMessage = nil

        let modelID = selectedModelID.isEmpty ? appState.preferredDefaultModelID : selectedModelID
        do {
            let created = try await appState.createSession(
                title: nil,
                workspacePath: targetPath,
                modelID: modelID,
                reasoningEffort: reasoningEffort,
                agentMode: agentMode,
                sandboxPolicy: sandboxPolicy,
                contextLength: contextLength.rawValue,
                autoApprove: autoApprove
            )
            dismiss()
            onSessionCreated(created)
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
