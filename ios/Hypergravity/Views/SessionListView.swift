import SwiftUI

struct SessionListView: View {
    @EnvironmentObject private var appState: AppState

    @State private var navPath: [SessionSummary] = []
    @State private var showWorkspacePicker: Bool = false
    @State private var showSettingsSheet: Bool = false
    @State private var showPairingSheet: Bool = false
    @State private var globalSheetSession: SessionSummary? = nil

    var body: some View {
        NavigationStack(path: $navPath) {
            List {
                connectionHeaderSection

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
                                    .font(.caption2)
                                    .foregroundStyle(HGTheme.textSecondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .listRowBackground(HGTheme.success.opacity(0.12))
                }

                if let error = appState.lastError {
                    Section {
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: "wifi.exclamationmark")
                                .foregroundStyle(HGTheme.danger)
                            Text(error)
                                .font(.footnote)
                                .foregroundStyle(HGTheme.danger)
                        }
                    }
                    .listRowBackground(HGTheme.danger.opacity(0.12))
                }

                sessionsSection
            }
            .listStyle(.insetGrouped)
            .scrollContentBackground(.hidden)
            .background(HGTheme.background.ignoresSafeArea())
            .navigationTitle("Hypergravity")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button {
                        showSettingsSheet = true
                    } label: {
                        Image(systemName: "cpu")
                            .foregroundStyle(HGTheme.cyan)
                    }
                    .accessibilityLabel("Mac and Models")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showWorkspacePicker = true
                    } label: {
                        Image(systemName: "plus")
                            .fontWeight(.semibold)
                            .foregroundStyle(HGTheme.accent)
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
            }
            .sheet(isPresented: $showPairingSheet) {
                PairingView(isModal: true)
                    .environmentObject(appState)
            }
            .onChange(of: appState.pairingGeneration) { _, _ in
                navPath.removeAll()
                showWorkspacePicker = false
                showSettingsSheet = false
            }
        }
    }

    // MARK: - Connection Header

    private var connectionHeaderSection: some View {
        Section {
            Button {
                showSettingsSheet = true
            } label: {
                VStack(alignment: .leading, spacing: 11) {
                    HStack(spacing: 8) {
                        Circle()
                            .fill(appState.isConnected ? HGTheme.success : HGTheme.danger)
                            .frame(width: 8.5, height: 8.5)
                        Text(appState.serverStatus?.hostname ?? appState.connectionConfig?.macName ?? "Mac")
                            .font(.headline)
                            .foregroundStyle(HGTheme.textPrimary)
                            .lineLimit(1)

                        Spacer()

                        if let route = appState.connectionConfig?.activeRoute {
                            StatusPill(
                                text: route.displayName,
                                systemImage: route.systemImage,
                                tint: appState.isConnected ? HGTheme.success : HGTheme.warning
                            )
                        }
                    }

                    HStack(spacing: 8) {
                        if let modelName = appState.loadedModelDisplayName {
                            StatusPill(text: modelName, systemImage: "cpu.fill", tint: HGTheme.cyan)
                        } else if appState.serverStatus?.lmStudioOnline == true {
                            StatusPill(text: "Tap to Load Local Model", systemImage: "moon.zzz", tint: HGTheme.textSecondary)
                        } else {
                            StatusPill(text: "LM Studio Offline", systemImage: "bolt.slash", tint: HGTheme.danger)
                        }

                        Spacer()

                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(HGTheme.textTertiary)
                    }

                    if let status = appState.serverStatus, status.hasMemoryTelemetry {
                        Divider().overlay(HGTheme.border)
                        MacMemoryBarView(status: status, compact: true)
                    }
                }
                .padding(.vertical, 4)
            }
            .buttonStyle(.plain)
            .listRowBackground(HGTheme.surface)
        }
    }

    // MARK: - Sessions List

    private var sessionsSection: some View {
        Section {
            if appState.sessions.isEmpty {
                VStack(spacing: 11) {
                    Image(systemName: "sparkles")
                        .font(.system(size: 30, weight: .semibold))
                        .foregroundStyle(HGTheme.brandGradient)
                    Text("No Sessions Yet")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                    Text("Pick any folder on your Mac and launch a local agent session powered by LM Studio.")
                        .font(.caption)
                        .foregroundStyle(HGTheme.textSecondary)
                        .multilineTextAlignment(.center)
                    Button("New Session") {
                        showWorkspacePicker = true
                    }
                    .buttonStyle(.borderedProminent)
                    .padding(.top, 4)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
                .listRowBackground(HGTheme.surface)
            } else {
                ForEach(appState.sessions) { session in
                    NavigationLink(value: session) {
                        sessionRow(session)
                    }
                    .listRowBackground(HGTheme.surface)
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
                Text("Sessions")
                Spacer()
                if appState.isRefreshing {
                    ProgressView().controlSize(.mini)
                }
            }
        }
    }

    private func sessionRow(_ session: SessionSummary) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(session.title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                    .lineLimit(1)
                Spacer()
                Text(TimestampFormatter.relativeString(from: session.updatedAt))
                    .font(.caption2)
                    .foregroundStyle(HGTheme.textTertiary)
            }

            HStack(spacing: 6) {
                StatusPill(
                    text: session.agentMode.label,
                    systemImage: session.agentMode.systemImage,
                    tint: HGTheme.color(for: session.agentMode)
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
                    StatusPill(text: "Approve", systemImage: "exclamationmark.shield.fill", tint: HGTheme.warning)
                } else if session.hasPendingQuestion {
                    StatusPill(text: "Question", systemImage: "questionmark.bubble.fill", tint: HGTheme.cyan)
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
                        .foregroundStyle(HGTheme.warning.opacity(0.85))
                }
            }
        }
        .padding(.vertical, 4)
    }
}
