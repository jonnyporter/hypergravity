import SwiftUI

struct ModelSettingsSheet: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @Environment(\.dismiss) private var dismiss

    @Binding var session: SessionSummary?
    var onOpenPairing: (() -> Void)? = nil
    var onStreamLoadModel: ((String, Int) -> Void)? = nil

    enum ModelFilter: String, CaseIterable, Identifiable {
        case all = "All"
        case loaded = "Loaded"
        case vision = "Vision"
        case abliterated = "Abliterated"

        var id: String { rawValue }
    }

    @State private var searchText: String = ""
    @State private var selectedFilter: ModelFilter = .all
    @State private var selectedContextLength: ContextLengthOption = .k32
    @State private var loadingModelID: String?
    @State private var isUnloading: Bool = false
    @State private var isSavingSession: Bool = false
    @State private var statusMessage: String?
    @State private var errorMessage: String?
    @State private var showAutoModeConfirmation: Bool = false
    @State private var showTipJar: Bool = false

    private var filteredModels: [ModelInfo] {
        appState.models.filter { model in
            switch selectedFilter {
            case .all:
                break
            case .loaded:
                guard model.loaded else { return false }
            case .vision:
                guard model.isVision else { return false }
            case .abliterated:
                guard model.isAbliterated else { return false }
            }

            let q = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !q.isEmpty else { return true }
            return model.displayName.localizedCaseInsensitiveContains(q)
                || model.id.localizedCaseInsensitiveContains(q)
                || model.architecture.localizedCaseInsensitiveContains(q)
                || model.paramsLabel.localizedCaseInsensitiveContains(q)
                || model.quantFormat.localizedCaseInsensitiveContains(q)
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                CosmicBackgroundView(accentGlow: loadingModelID != nil ? HGTheme.cyan : HGTheme.accent)

                List {
                    if let status = appState.serverStatus, status.hasMemoryTelemetry {
                        memorySection(status)
                    }

                    if let currentSession = session {
                        sessionControlsSection(currentSession)
                    }

                    lmStudioModelsSection

                    if let onOpenPairing {
                        connectionSection(onOpenPairing: onOpenPairing)
                    }

                    supportSection

                    if let statusMessage {
                        Section {
                            Label(statusMessage, systemImage: "checkmark.circle.fill")
                                .font(.footnote)
                                .foregroundStyle(HGTheme.success)
                        }
                        .listRowBackground(HGTheme.success.opacity(0.14))
                    }

                    if let errorMessage {
                        Section {
                            Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                                .font(.footnote)
                                .foregroundStyle(HGTheme.danger)
                        }
                        .listRowBackground(HGTheme.danger.opacity(0.14))
                    }
                }
                .listStyle(.insetGrouped)
                .scrollContentBackground(.hidden)
            }
            .searchable(text: $searchText, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search local models...")
            .navigationTitle(session == nil ? "Mac & Models" : "Session & Models")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await appState.refreshModelsAndStatus() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                }
            }
            .onAppear {
                if let ctx = session?.contextLength {
                    selectedContextLength = ContextLengthOption.nearest(to: ctx)
                }
            }
            .task {
                await appState.refreshModelsAndStatus()
            }
            .alert("Enable Auto Mode?", isPresented: $showAutoModeConfirmation) {
                Button("Enable Auto Mode", role: .destructive) {
                    Task { await updateSession(agentMode: .auto) }
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("In Auto mode, Hypergravity runs shell commands and edits files on your Mac without per-action confirmation.")
            }
            .sheet(isPresented: $showTipJar) {
                TipJarSheet()
                    .environmentObject(tipJar)
            }
        }
    }

    // MARK: - Mac Memory Horizon Telemetry

    private var memoryHeaderBlackHoleMode: BlackHoleMode {
        if loadingModelID != nil {
            return .loading(0.62)
        }
        return appState.loadedModelDisplayName != nil ? .streaming : .idle
    }

    private func memorySection(_ status: ServerStatus) -> some View {
        Section {
            HStack(spacing: 12) {
                BlackHoleView(
                    mode: memoryHeaderBlackHoleMode,
                    size: 42,
                    interactive: false,
                    showStarfield: false,
                    isOccluded: showTipJar
                )

                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text(loadingModelID != nil ? "Loading into Unified Memory" : "Unified Memory Horizon")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Spacer()
                        if let hostname = appState.serverStatus?.hostname {
                            Text(hostname)
                                .font(.system(size: 10.5, design: .monospaced))
                                .foregroundStyle(HGTheme.textTertiary)
                                .lineLimit(1)
                        }
                    }

                    MacMemoryBarView(status: status)
                }
            }
            .padding(.vertical, 6)
            .listRowBackground(HGTheme.glassFillElevated)
        } header: {
            Text("Mac Unified Memory")
        }
    }

    // MARK: - Session Settings

    private func sessionControlsSection(_ currentSession: SessionSummary) -> some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("Agent Mode")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(HGTheme.textPrimary)
                    Spacer()
                    if isSavingSession {
                        ProgressView().controlSize(.mini)
                    }
                }
                Picker(
                    "Agent Mode",
                    selection: Binding(
                        get: { currentSession.agentMode },
                        set: { newMode in
                            if newMode == .auto && currentSession.agentMode != .auto {
                                showAutoModeConfirmation = true
                            } else {
                                Task { await updateSession(agentMode: newMode) }
                            }
                        }
                    )
                ) {
                    ForEach(AgentMode.allCases) { mode in
                        Text(mode.label).tag(mode)
                    }
                }
                .pickerStyle(.segmented)

                Text(currentSession.agentMode.shortDescription)
                    .font(.caption)
                    .foregroundStyle(HGTheme.textSecondary)
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)

            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    Text("Shell Sandbox")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(HGTheme.textPrimary)
                    Spacer()
                    Image(systemName: currentSession.sandboxPolicy.systemImage)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(HGTheme.color(for: currentSession.sandboxPolicy))
                }
                Picker(
                    "Shell Sandbox",
                    selection: Binding(
                        get: { currentSession.sandboxPolicy },
                        set: { newPolicy in
                            Task { await updateSession(sandboxPolicy: newPolicy) }
                        }
                    )
                ) {
                    ForEach(SandboxPolicy.allCases) { policy in
                        Text(policy.label).tag(policy)
                    }
                }
                .pickerStyle(.segmented)

                Text(currentSession.sandboxPolicy.shortDescription)
                    .font(.caption)
                    .foregroundStyle(HGTheme.textSecondary)
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)

            VStack(alignment: .leading, spacing: 8) {
                Text("Reasoning Effort")
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(HGTheme.textPrimary)
                Picker(
                    "Reasoning Effort",
                    selection: Binding(
                        get: { currentSession.reasoningEffort },
                        set: { newEffort in
                            Task { await updateSession(reasoningEffort: newEffort) }
                        }
                    )
                ) {
                    ForEach(ReasoningEffort.allCases) { effort in
                        Text(effort.label).tag(effort)
                    }
                }
                .pickerStyle(.segmented)
            }
            .padding(.vertical, 4)
            .listRowBackground(HGTheme.glassFill)

            Toggle(
                isOn: Binding(
                    get: { currentSession.autoApprove },
                    set: { newValue in
                        Task { await updateSession(autoApprove: newValue) }
                    }
                )
            ) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Auto-approve Session")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(HGTheme.textPrimary)
                    Text("Allow edit_file, write_file, and run_command without prompts.")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }
            .tint(HGTheme.warning)
            .listRowBackground(HGTheme.glassFill)

            VStack(alignment: .leading, spacing: 4) {
                Text("Workspace")
                    .font(.caption)
                    .foregroundStyle(HGTheme.textSecondary)
                Text(currentSession.workspacePath)
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(HGTheme.textPrimary)
            }
            .listRowBackground(HGTheme.glassFill)
        } header: {
            Text("Active Session")
        }
    }

    // MARK: - LM Studio Local Models

    private var lmStudioModelsSection: some View {
        Section {
            HStack {
                HStack(spacing: 8) {
                    Circle()
                        .fill(appState.serverStatus?.lmStudioOnline == true ? HGTheme.success : HGTheme.danger)
                        .frame(width: 8, height: 8)
                    Text(appState.serverStatus?.lmStudioOnline == true ? "LM Studio Online" : "LM Studio Offline")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(HGTheme.textPrimary)
                }
                Spacer()
                Button {
                    Task { await unloadAllModels() }
                } label: {
                    if isUnloading {
                        ProgressView().controlSize(.small)
                    } else {
                        Text("Unload All")
                            .font(.caption.weight(.semibold))
                    }
                }
                .buttonStyle(.bordered)
                .tint(HGTheme.danger)
                .disabled(isUnloading || loadingModelID != nil)
            }
            .listRowBackground(HGTheme.glassFill)

            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("Context Length")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(HGTheme.textPrimary)
                    Spacer()
                    Text("\(selectedContextLength.rawValue.formatted()) tokens")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(HGTheme.textSecondary)
                }
                Picker("Context Length", selection: $selectedContextLength) {
                    ForEach(ContextLengthOption.allCases) { opt in
                        Text(opt.label).tag(opt)
                    }
                }
                .pickerStyle(.segmented)
            }
            .padding(.vertical, 3)
            .listRowBackground(HGTheme.glassFill)

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(ModelFilter.allCases) { filter in
                        let isSelected = selectedFilter == filter
                        Button {
                            selectedFilter = filter
                        } label: {
                            Text(filter.rawValue)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(isSelected ? .black : HGTheme.textSecondary)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 6)
                                .background(isSelected ? HGTheme.cyan : HGTheme.surfaceElevated)
                                .clipShape(Capsule())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.vertical, 2)
            }
            .listRowInsets(EdgeInsets(top: 6, leading: 12, bottom: 6, trailing: 12))
            .listRowBackground(HGTheme.glassFill)

            if filteredModels.isEmpty {
                Text(appState.models.isEmpty ? "No local models returned by LM Studio." : "No models match your filter.")
                    .font(.footnote)
                    .foregroundStyle(HGTheme.textSecondary)
                    .listRowBackground(HGTheme.glassFill)
            } else {
                ForEach(filteredModels) { model in
                    modelRow(model)
                        .listRowBackground(HGTheme.glassFill)
                }
            }
        } header: {
            Text("Local LM Studio Models (\(filteredModels.count))")
        } footer: {
            Text("Loading a model unloads other models first to stay inside Mac unified memory, then loads with the selected context window.")
        }
    }

    private func modelRow(_ model: ModelInfo) -> some View {
        let isSessionModel = session?.modelID == model.id
        let isThisLoading = loadingModelID == model.id

        return VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text(model.displayName)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(2)
                    if isSessionModel {
                        Image(systemName: "checkmark.circle.fill")
                            .font(.caption)
                            .foregroundStyle(HGTheme.cyan)
                    }
                    Spacer(minLength: 4)
                    if !model.formattedSize.isEmpty {
                        Text(model.formattedSize)
                            .font(.caption.weight(.semibold).monospacedDigit())
                            .foregroundStyle(HGTheme.textSecondary)
                    }
                }

                Text(model.id)
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundStyle(HGTheme.textTertiary)
                    .lineLimit(1)
                    .truncationMode(.middle)

                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        if model.loaded {
                            StatusPill(text: "Loaded", systemImage: "bolt.fill", tint: HGTheme.success)
                        }
                        if !model.quantFormat.isEmpty {
                            StatusPill(text: model.quantFormat, tint: HGTheme.accent)
                        }
                        if !model.paramsLabel.isEmpty {
                            StatusPill(text: model.paramsLabel, tint: HGTheme.textSecondary)
                        }
                        if model.isVision {
                            StatusPill(text: "Vision", systemImage: "eye", tint: HGTheme.info)
                        }
                        if model.isAbliterated {
                            StatusPill(text: "Abliterated", tint: HGTheme.violet)
                        }
                        StatusPill(
                            text: model.fitsInMemory ? "Fits" : "Tight RAM",
                            systemImage: model.fitsInMemory ? "checkmark.shield" : "exclamationmark.triangle",
                            tint: model.fitsInMemory ? HGTheme.success : HGTheme.warning
                        )
                    }
                }
            }

            HStack(spacing: 8) {
                if session != nil && (!isSessionModel || session?.contextLength != selectedContextLength.rawValue) {
                    Button {
                        Task {
                            await updateSession(
                                modelID: model.id,
                                contextLength: selectedContextLength.rawValue
                            )
                        }
                    } label: {
                        Text("Use without Loading")
                            .font(.caption.weight(.semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 7)
                    }
                    .buttonStyle(.bordered)
                    .tint(HGTheme.accent)
                    .disabled(loadingModelID != nil || isUnloading || isSavingSession)
                }

                Button {
                    Task { await loadOrSwitchModel(model) }
                } label: {
                    HStack(spacing: 6) {
                        if isThisLoading {
                            ProgressView().controlSize(.mini)
                        }
                        Text(loadButtonTitle(for: model, isLoading: isThisLoading))
                            .font(.caption.weight(.semibold))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 7)
                }
                .buttonStyle(.borderedProminent)
                .tint(model.loaded ? HGTheme.surfaceElevated : HGTheme.accent)
                .disabled(loadingModelID != nil || isUnloading)
            }
        }
        .padding(.vertical, 4)
    }

    private func loadButtonTitle(for model: ModelInfo, isLoading: Bool) -> String {
        if isLoading { return "Loading..." }
        if model.loaded { return "Reload (\(selectedContextLength.label))" }
        if session != nil { return "Switch & Load (\(selectedContextLength.label))" }
        return "Load (\(selectedContextLength.label))"
    }

    private func connectionSection(onOpenPairing: @escaping () -> Void) -> some View {
        Section {
            if let cfg = appState.connectionConfig {
                let isWormhole = cfg.activeRoute == .wormhole
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(cfg.macName)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Text(cfg.preferredBaseURL ?? "")
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(HGTheme.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    Spacer()
                    StatusPill(
                        text: isWormhole ? "Wormhole E2EE" : cfg.activeRoute.displayName,
                        systemImage: cfg.activeRoute.systemImage,
                        tint: appState.isConnected
                            ? (isWormhole ? HGTheme.cyan : HGTheme.success)
                            : HGTheme.warning
                    )
                }
                .listRowBackground(HGTheme.glassFill)

                if cfg.hasValidWormhole || appState.serverStatus?.wormholeURL != nil {
                    HStack(spacing: 8) {
                        Image(systemName: "lock.shield.fill")
                            .font(.caption)
                            .foregroundStyle(HGTheme.cyan)
                        Text("Wormhole LTE Relay")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(HGTheme.textSecondary)
                        Spacer()
                        let online = appState.serverStatus?.wormholeConnected == true || (appState.isConnected && isWormhole)
                        StatusPill(
                            text: online ? "Online" : "Configured",
                            tint: online ? HGTheme.success : HGTheme.textSecondary
                        )
                    }
                    .listRowBackground(HGTheme.glassFill)
                }
            }

            Button {
                dismiss()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    onOpenPairing()
                }
            } label: {
                Label("Edit Mac Connection / Re-pair", systemImage: "qrcode")
                    .foregroundStyle(HGTheme.cyan)
            }
            .listRowBackground(HGTheme.glassFill)
        } header: {
            Text("Mac Daemon Connection")
        }
    }

    private var supportSection: some View {
        Section {
            Button {
                showTipJar = true
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: tipJar.hasDonated ? "heart.fill" : "heart")
                        .foregroundStyle(tipJar.hasDonated ? HGTheme.amberGold : HGTheme.cyan)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(tipJar.hasDonated ? "Hypergravity Supporter" : "Support Hypergravity")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Text(
                            tipJar.hasDonated
                                ? "Thank you for helping keep the free Wormhole relay running."
                                : "Leave a tip ($1+) to support the free Wormhole LTE relay."
                        )
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(HGTheme.textTertiary)
                }
            }
            .listRowBackground(HGTheme.glassFill)
        } header: {
            Text("Tip Jar")
        }
    }

    // MARK: - Actions

    private func updateSession(
        modelID: String? = nil,
        reasoningEffort: ReasoningEffort? = nil,
        agentMode: AgentMode? = nil,
        sandboxPolicy: SandboxPolicy? = nil,
        contextLength: Int? = nil,
        autoApprove: Bool? = nil
    ) async {
        guard let current = session else { return }
        isSavingSession = true
        errorMessage = nil
        defer { isSavingSession = false }

        do {
            let updated = try await appState.updateSession(
                id: current.id,
                modelID: modelID,
                reasoningEffort: reasoningEffort,
                agentMode: agentMode,
                sandboxPolicy: sandboxPolicy,
                contextLength: contextLength,
                autoApprove: autoApprove
            )
            session = updated
            if let modelID {
                statusMessage = "Session switched to \(appState.displayName(for: modelID))."
            }
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func loadOrSwitchModel(_ model: ModelInfo) async {
        errorMessage = nil
        statusMessage = nil

        // Do NOT PATCH session model/context before the load succeeds (M04).
        // When invoked from ChatView, stream load progress and let ChatView commit the session
        // update only after the load completes successfully.
        if let onStreamLoadModel {
            onStreamLoadModel(model.id, selectedContextLength.rawValue)
            dismiss()
            return
        }

        loadingModelID = model.id
        defer { loadingModelID = nil }

        do {
            try await appState.loadModel(modelID: model.id, contextLength: selectedContextLength.rawValue)
            if session != nil {
                await updateSession(modelID: model.id, contextLength: selectedContextLength.rawValue)
            }
            statusMessage = "Loaded \(model.displayName) (\(selectedContextLength.label))."
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func unloadAllModels() async {
        isUnloading = true
        errorMessage = nil
        statusMessage = nil
        defer { isUnloading = false }

        do {
            try await appState.unloadModels()
            statusMessage = "Unloaded all models from LM Studio."
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
