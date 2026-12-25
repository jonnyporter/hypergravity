import SwiftUI

struct SessionListView: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @Environment(\.scenePhase) private var scenePhase

    @State private var navPath: [SessionSummary] = []
    @State private var showWorkspacePicker: Bool = false
    @State private var showSettingsSheet: Bool = false
    @State private var showPairingSheet: Bool = false
    @State private var showTipJarSheet: Bool = false
    @State private var globalSheetSession: SessionSummary? = nil
    @State private var pulseAttention: Bool = false

    private struct LivePollKey: Equatable {
        let isActive: Bool
        let pairingGeneration: Int
    }

    private var isSheetOccluding: Bool {
        showWorkspacePicker || showSettingsSheet || showPairingSheet || showTipJarSheet
    }

    private var isHomeOccluded: Bool {
        isSheetOccluding || !navPath.isEmpty
    }

    private var livePollKey: LivePollKey {
        LivePollKey(
            isActive: appState.isPaired && scenePhase == .active && navPath.isEmpty && !isSheetOccluding,
            pairingGeneration: appState.pairingGeneration
        )
    }

    private var headerBlackHoleMode: BlackHoleMode {
        if appState.sessions.contains(where: { $0.hasPendingApproval || $0.hasPendingQuestion }) {
            return .waitingApproval
        }
        let activeSessions = appState.sessions.filter(\.isActive)
        if !activeSessions.isEmpty {
            if activeSessions.contains(where: { $0.activeState == .waitingApproval || $0.activeState == .waitingAnswer }) {
                return .waitingApproval
            }
            if activeSessions.contains(where: { $0.activeState == .runningTool }) {
                return .runningTool
            }
            if activeSessions.contains(where: { $0.activeState == .streaming }) {
                return .streaming
            }
            if activeSessions.contains(where: { $0.activeState == .thinking }) {
                return .thinking
            }
            if activeSessions.contains(where: { $0.activeState == .loadingModel }) {
                return .loading(nil)
            }
            return .thinking
        }
        if appState.isConnected && appState.loadedModelDisplayName != nil {
            return .streaming
        }
        return .idle
    }

    var body: some View {
        NavigationStack(path: $navPath) {
            ZStack {
                CosmicBackgroundView()

                List {
                    missionControlSection
                        .listRowInsets(EdgeInsets(top: 10, leading: 16, bottom: 8, trailing: 16))
                        .listRowBackground(Color.clear)
                        .listRowSeparator(.hidden)

                    if let banner = appState.deepLinkBanner {
                        Section {
                            HStack(spacing: 8) {
                                Image(systemName: "checkmark.seal.fill")
                                    .foregroundStyle(HGTheme.success)
                                Text(banner)
                                    .font(.footnote.weight(.medium))
                                    .foregroundStyle(HGTheme.success)
                                Spacer()
                                Button {
                                    appState.deepLinkBanner = nil
                                } label: {
                                    Image(systemName: "xmark")
                                        .font(.caption2.bold())
                                        .foregroundStyle(HGTheme.textSecondary)
                                }
                                .buttonStyle(.plain)
                            }
                            .padding(13)
                            .cosmicGlassCard(cornerRadius: 14, highlightColor: HGTheme.success)
                        }
                        .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                        .listRowBackground(Color.clear)
                        .listRowSeparator(.hidden)
                    }

                    if let issue = appState.connectionIssue {
                        Section {
                            NoticeCard(
                                systemImage: issue.systemImage,
                                title: issue.title,
                                message: issue.message,
                                tint: HGTheme.amberGold,
                                actionTitle: issue.isFixedByPairing ? issue.pairingActionTitle : "Retry",
                                isBusy: appState.isRefreshing,
                                action: {
                                    if issue.isFixedByPairing {
                                        showPairingSheet = true
                                    } else {
                                        Task { await appState.refreshAll() }
                                    }
                                }
                            )
                        }
                        .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                        .listRowBackground(Color.clear)
                        .listRowSeparator(.hidden)
                    }

                    if let error = appState.lastError {
                        Section {
                            HStack(alignment: .top, spacing: 9) {
                                Image(systemName: "wifi.exclamationmark")
                                    .foregroundStyle(HGTheme.danger)
                                Text(error)
                                    .font(.footnote)
                                    .foregroundStyle(HGTheme.danger)
                                Spacer(minLength: 0)
                            }
                            .padding(13)
                            .cosmicGlassCard(cornerRadius: 14, highlightColor: HGTheme.danger)
                        }
                        .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                        .listRowBackground(Color.clear)
                        .listRowSeparator(.hidden)
                    }

                    sessionsSection
                }
                .listStyle(.plain)
                .scrollContentBackground(.hidden)
            }
            .navigationTitle("Hypergravity")
            .navigationBarTitleDisplayMode(.large)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbar {
                ToolbarItemGroup(placement: .topBarLeading) {
                    Button {
                        showSettingsSheet = true
                    } label: {
                        Image(systemName: "cpu")
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(HGTheme.cyan)
                            .frame(width: 32, height: 32)
                            .background(HGTheme.glassFillElevated)
                            .clipShape(Circle())
                            .overlay(
                                Circle().stroke(HGTheme.specularBorderGradient, lineWidth: 0.85)
                            )
                    }
                    .accessibilityLabel("Mac and Models")

                    Button {
                        showTipJarSheet = true
                    } label: {
                        Image(systemName: tipJar.hasDonated ? "heart.fill" : "heart")
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(tipJar.hasDonated ? HGTheme.amberGold : HGTheme.textSecondary)
                            .frame(width: 32, height: 32)
                            .background(HGTheme.glassFillElevated)
                            .clipShape(Circle())
                            .overlay(
                                Circle().stroke(
                                    tipJar.hasDonated
                                        ? AnyShapeStyle(HGTheme.amberGold.opacity(0.45))
                                        : AnyShapeStyle(HGTheme.specularBorderGradient),
                                    lineWidth: 0.85
                                )
                            )
                    }
                    .accessibilityLabel(tipJar.hasDonated ? "Hypergravity Supporter" : "Tip Jar")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showWorkspacePicker = true
                    } label: {
                        Image(systemName: "plus")
                            .font(.system(size: 14, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 32, height: 32)
                            .background(
                                LinearGradient(
                                    colors: [HGTheme.accent, HGTheme.cyan],
                                    startPoint: .topLeading,
                                    endPoint: .bottomTrailing
                                )
                            )
                            .clipShape(Circle())
                            .overlay(
                                Circle().stroke(Color.white.opacity(0.35), lineWidth: 0.85)
                            )
                            .shadow(color: HGTheme.cyan.opacity(0.45), radius: 8, x: 0, y: 0)
                    }
                    .accessibilityLabel("New Session")
                }
            }
            .navigationDestination(for: SessionSummary.self) { summary in
                if let client = appState.apiClient {
                    ChatView(session: summary, apiClient: client)
                }
            }
            .refreshable {
                await appState.refreshAll()
            }
            .task {
                await appState.refreshAll()
            }
            .task(id: livePollKey) {
                guard livePollKey.isActive else { return }
                await appState.refreshLiveSilently()
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 3_500_000_000)
                    guard !Task.isCancelled else { break }
                    await appState.refreshLiveSilently()
                }
            }
            .onAppear {
                withAnimation(.easeInOut(duration: 1.4).repeatForever(autoreverses: true)) {
                    pulseAttention = true
                }
            }
            .sheet(isPresented: $showWorkspacePicker) {
                WorkspacePickerView { created in
                    navPath.append(created)
                }
                .environmentObject(appState)
            }
            .sheet(isPresented: $showSettingsSheet) {
                ModelSettingsSheet(session: $globalSheetSession) {
                    showPairingSheet = true
                }
                .environmentObject(appState)
                .environmentObject(tipJar)
            }
            .sheet(isPresented: $showPairingSheet) {
                PairingView(isModal: true)
                    .environmentObject(appState)
            }
            .sheet(isPresented: $showTipJarSheet) {
                TipJarSheet()
                    .environmentObject(tipJar)
            }
            .onChange(of: appState.pairingGeneration) { _, _ in
                navPath.removeAll()
                showWorkspacePicker = false
                showSettingsSheet = false
            }
            .onChange(of: scenePhase) { _, newPhase in
                if newPhase == .active, appState.isPaired {
                    Task { await appState.refreshAll() }
                }
            }
        }
    }

    // MARK: - Mission Control Header Card

    private var missionControlSection: some View {
        Section {
            Button {
                showSettingsSheet = true
            } label: {
                VStack(alignment: .leading, spacing: 13) {
                    HStack(spacing: 12) {
                        ZStack(alignment: .bottomTrailing) {
                            BlackHoleView(
                                mode: headerBlackHoleMode,
                                size: 54,
                                interactive: false,
                                showStarfield: false,
                                isOccluded: isHomeOccluded
                            )

                            Circle()
                                .fill(appState.isConnected ? HGTheme.success : HGTheme.danger)
                                .frame(width: 10, height: 10)
                                .overlay(
                                    Circle()
                                        .stroke(HGTheme.obsidianDeep, lineWidth: 2)
                                )
                                .shadow(color: (appState.isConnected ? HGTheme.success : HGTheme.danger).opacity(0.8), radius: 4)
                                .offset(x: -2, y: -2)
                        }

                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 6) {
                                Text(appState.serverStatus?.hostname ?? appState.connectionConfig?.macName ?? "Mac")
                                    .font(.headline)
                                    .foregroundStyle(HGTheme.textPrimary)
                                    .lineLimit(1)

                                Spacer(minLength: 4)

                                if let route = appState.connectionConfig?.activeRoute {
                                    let isWormhole = route == .wormhole
                                    StatusPill(
                                        text: isWormhole ? "Wormhole E2EE" : route.displayName,
                                        systemImage: route.systemImage,
                                        tint: appState.isConnected
                                            ? (isWormhole ? HGTheme.cyan : HGTheme.success)
                                            : HGTheme.amberGold
                                    )
                                }
                            }

                            HStack(spacing: 6) {
                                if let modelName = appState.loadedModelDisplayName {
                                    StatusPill(text: modelName, systemImage: "cpu.fill", tint: HGTheme.cyan)
                                } else if appState.serverStatus?.lmStudioOnline == true {
                                    StatusPill(text: "Tap to Load Local Model", systemImage: "moon.zzz", tint: HGTheme.textSecondary)
                                } else {
                                    StatusPill(text: "LM Studio Offline", systemImage: "bolt.slash", tint: HGTheme.danger)
                                }

                                Spacer(minLength: 4)

                                Image(systemName: "chevron.right")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(HGTheme.textTertiary)
                            }
                        }
                    }

                    if let status = appState.serverStatus, status.hasMemoryTelemetry {
                        Divider().overlay(HGTheme.border)
                        MacMemoryBarView(status: status, compact: true)
                    }
                }
                .padding(15)
                .cosmicGlassCard(
                    cornerRadius: 20,
                    elevated: true,
                    highlightColor: appState.isConnected ? nil : HGTheme.danger.opacity(0.65)
                )
            }
            .buttonStyle(.plain)
        }
    }

    // MARK: - Sessions List

    private var sessionsSection: some View {
        Section {
            if appState.sessions.isEmpty {
                VStack(spacing: 14) {
                    BlackHoleView(
                        mode: .hero,
                        size: 124,
                        interactive: true,
                        showStarfield: true,
                        isOccluded: isHomeOccluded
                    )

                    Text("No Sessions Yet")
                        .font(.headline)
                        .foregroundStyle(HGTheme.textPrimary)

                    Text("Pick any folder on your Mac and launch a local agent session powered by LM Studio.")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 12)

                    Button {
                        showWorkspacePicker = true
                    } label: {
                        HStack(spacing: 7) {
                            Image(systemName: "plus")
                                .font(.system(size: 13, weight: .bold))
                            Text("New Session")
                                .font(.subheadline.weight(.semibold))
                        }
                        .foregroundStyle(.white)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 11)
                        .background(
                            LinearGradient(
                                colors: [HGTheme.accent, HGTheme.cyan],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                        .clipShape(Capsule())
                        .overlay(
                            Capsule().stroke(Color.white.opacity(0.32), lineWidth: 1)
                        )
                        .shadow(color: HGTheme.cyan.opacity(0.35), radius: 10)
                    }
                    .buttonStyle(.plain)
                    .padding(.top, 2)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 26)
                .padding(.horizontal, 18)
                .cosmicGlassCard(cornerRadius: 20)
                .listRowInsets(EdgeInsets(top: 6, leading: 16, bottom: 12, trailing: 16))
                .listRowBackground(Color.clear)
                .listRowSeparator(.hidden)
            } else {
                ForEach(appState.sessions) { session in
                    ZStack {
                        sessionRow(session)
                        NavigationLink(value: session) {
                            EmptyView()
                        }
                        .opacity(0)
                    }
                    .listRowInsets(EdgeInsets(top: 5, leading: 16, bottom: 5, trailing: 16))
                    .listRowBackground(Color.clear)
                    .listRowSeparator(.hidden)
                }
                .onDelete { offsets in
                    let toDelete = offsets.map { appState.sessions[$0] }
                    for item in toDelete {
                        Task { await appState.deleteSession(id: item.id) }
                    }
                }
            }
        } header: {
            HStack {
                Text("SESSIONS")
                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                    .tracking(1.1)
                    .foregroundStyle(HGTheme.textTertiary)
                Spacer()
                if appState.isRefreshing {
                    ProgressView()
                        .controlSize(.mini)
                        .tint(HGTheme.cyan)
                }
            }
            .padding(.horizontal, 4)
            .padding(.top, 4)
        }
    }

    private func activeVisuals(for state: AgentState) -> (label: String, systemImage: String, color: Color) {
        switch state {
        case .thinking:
            return ("Thinking", "brain", HGTheme.violet)
        case .runningTool:
            return ("Running tool", "terminal", HGTheme.cyan)
        case .streaming:
            return ("Streaming", "waveform", HGTheme.cyan)
        case .loadingModel:
            return ("Loading", "cpu", HGTheme.accent)
        case .waitingApproval:
            return ("Approve", "exclamationmark.shield.fill", HGTheme.amberGold)
        case .waitingAnswer:
            return ("Question", "questionmark.bubble.fill", HGTheme.amberGold)
        case .idle:
            return ("Working", "sparkles", HGTheme.violet)
        }
    }

    private func sessionRow(_ session: SessionSummary) -> some View {
        let modeColor = HGTheme.color(for: session.agentMode)
        let needsAttention = session.hasPendingApproval || session.hasPendingQuestion
        let activeInfo = activeVisuals(for: session.activeState)
        let isActivelyRunning = session.isActive && !needsAttention
        let accentBarColor: Color = needsAttention
            ? HGTheme.amberGold
            : (isActivelyRunning ? activeInfo.color : modeColor)
        let highlight: Color? = session.hasPendingApproval
            ? HGTheme.amberGold
            : (session.hasPendingQuestion
                ? HGTheme.amberGold.opacity(0.82)
                : (isActivelyRunning ? activeInfo.color.opacity(0.55) : nil))

        return HStack(spacing: 0) {
            // Subtle luminous mode accent bar
            RoundedRectangle(cornerRadius: 2, style: .continuous)
                .fill(accentBarColor)
                .frame(width: 3)
                .padding(.vertical, 10)
                .shadow(color: accentBarColor.opacity(0.75), radius: 5)

            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(session.title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                        .lineLimit(1)
                    Spacer()
                    Text(TimestampFormatter.relativeString(from: session.updatedAt))
                        .font(.caption2)
                        .foregroundStyle(HGTheme.textTertiary)
                    Image(systemName: "chevron.right")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(HGTheme.textTertiary.opacity(0.75))
                }

                HStack(spacing: 6) {
                    StatusPill(
                        text: session.agentMode.label,
                        systemImage: session.agentMode.systemImage,
                        tint: modeColor
                    )

                    HStack(spacing: 4) {
                        Image(systemName: "folder.fill")
                            .font(.system(size: 9.5))
                            .foregroundStyle(HGTheme.textTertiary)
                        Text(session.workspaceName)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(HGTheme.textSecondary)
                            .lineLimit(1)
                    }

                    Spacer(minLength: 4)

                    if session.hasPendingApproval {
                        StatusPill(
                            text: "Approve",
                            systemImage: "exclamationmark.shield.fill",
                            tint: HGTheme.amberGold
                        )
                        .shadow(color: HGTheme.amberGold.opacity(pulseAttention ? 0.65 : 0.2), radius: pulseAttention ? 8 : 3)
                    } else if session.hasPendingQuestion {
                        StatusPill(
                            text: "Question",
                            systemImage: "questionmark.bubble.fill",
                            tint: HGTheme.amberGold
                        )
                        .shadow(color: HGTheme.amberGold.opacity(pulseAttention ? 0.65 : 0.2), radius: pulseAttention ? 8 : 3)
                    } else if session.isActive {
                        if let startedAt = session.activeStartedAt.flatMap(TimestampFormatter.parse) {
                            TimelineView(.periodic(from: .now, by: 1)) { context in
                                StatusPill(
                                    text: "\(activeInfo.label) · \(DurationFormatter.elapsed(since: startedAt, now: context.date))",
                                    systemImage: activeInfo.systemImage,
                                    tint: activeInfo.color
                                )
                                .monospacedDigit()
                            }
                        } else {
                            StatusPill(
                                text: activeInfo.label,
                                systemImage: activeInfo.systemImage,
                                tint: activeInfo.color
                            )
                        }
                    }
                }

                HStack(spacing: 6) {
                    Image(systemName: "cpu")
                        .font(.system(size: 9.5))
                        .foregroundStyle(HGTheme.textTertiary)
                    Text(appState.displayName(for: session.modelID))
                        .font(.system(size: 11))
                        .foregroundStyle(HGTheme.textTertiary)
                        .lineLimit(1)
                    Spacer()
                    if session.autoApprove {
                        Image(systemName: "bolt.shield.fill")
                            .font(.caption2)
                            .foregroundStyle(HGTheme.amberGold.opacity(0.9))
                    }
                }
            }
            .padding(.leading, 11)
            .padding(.trailing, 13)
            .padding(.vertical, 12)
        }
        .padding(.leading, 5)
        .cosmicGlassCard(
            cornerRadius: 17,
            elevated: needsAttention || isActivelyRunning,
            highlightColor: highlight,
            borderWidth: needsAttention ? 1.25 : (isActivelyRunning ? 1.15 : 1)
        )
    }
}
