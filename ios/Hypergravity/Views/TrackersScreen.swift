import SwiftUI

/// Read-only view of configured Git hosts and issue trackers; sign-in and keys stay on the Mac.
struct TrackersScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    @State private var model = TrackerListModel()
    @State private var hasLoaded = false
    @State private var isLoading = false
    @State private var loadFailed = false
    @State private var problem: String?
    @State private var dismissedOfflineKey: String?
    @State private var loadedGeneration: Int?
    @State private var loadGeneration: UInt64 = 0

    private var isOnTop: Bool { navigator.path.last == .trackers }

    private var offlineIssue: ConnectionIssue? {
        guard MovingInPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        ) else {
            return nil
        }
        return appState.connectionIssue
    }

    private var isOffline: Bool { offlineIssue != nil }
    private var capabilities: TrackerListModel.Capabilities {
        TrackerListModel.Capabilities.forDevice(.phone, isReachable: !isOffline)
    }

    private var filterBinding: Binding<TrackerListModel.Filter> {
        Binding(
            get: { model.filter },
            set: { model.setFilter($0) }
        )
    }

    private var mode: MovingInPhoneEntry.TrackersScreenMode {
        MovingInPhoneEntry.trackersScreenMode(
            isSupported: appState.trackersSupport.isSupported,
            hasChecked: appState.trackersSupport.hasChecked,
            isOffline: isOffline,
            hasLoaded: hasLoaded,
            isLoading: isLoading,
            loadFailed: loadFailed,
            adapters: model.adapters,
            filtered: model.filteredAdapters
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.MovingIn.trackersTitle)
            if let issue = offlineIssue, mode == .outOfReach {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: appState.lastHeardAt,
                        isRetrying: appState.isRefreshing,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: {
                            dismissedOfflineKey = nil
                            // Reconnection triggers `.onChange(of: appState.isConnected)` for the single reload.
                            Task { await appState.refreshAll() }
                        }
                    )
                }
                ScreenPage {
                    pageContent
                }
                .pullForNews {
                    let wasOffline = isOffline
                    if wasOffline {
                        dismissedOfflineKey = nil
                        await appState.refreshAll()
                        return
                    }
                    await loadHosts()
                }
            }
        }
        .screen()
        .task(id: "\(isOnTop)-\(appState.pairingGeneration)") {
            await synchronizeWithPairingAndLoad()
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            guard isConnected else { return }
            dismissedOfflineKey = nil
            guard isOnTop else { return }
            Task { await loadHosts() }
        }
        .onChange(of: appState.pairingGeneration) { _, generation in
            if loadedGeneration != generation {
                resetForNewPairing()
            }
        }
    }

    @ViewBuilder
    private var pageContent: some View {
        VStack(alignment: .leading, spacing: 0) {
            if mode == .unsupported {
                VStack(alignment: .leading, spacing: 14) {
                    NoteBox(text: Copy.MovingIn.trackersUpdateMac)
                    Button(Copy.MovingIn.tryAgain) {
                        Task { await loadHosts() }
                    }
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                }
                .padding(.top, 12)
            } else {
                Text(Copy.MovingIn.trackersAuthNote)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 6)
                if isOffline {
                    Text(Copy.MovingIn.trackersOfflineCached)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 6)
                }
                if let problem {
                    NoticeLine(text: problem, isProblem: true) {
                        self.problem = nil
                    }
                    .padding(.top, 8)
                }
                if !model.adapters.isEmpty {
                    SegmentRow(
                        label: Copy.MovingIn.trackersTitle,
                        options: TrackerListModel.Filter.allCases,
                        selection: filterBinding
                    ) { MovingInPhoneEntry.trackerFilterTitle($0) }
                    .padding(.top, 14)
                    .padding(.bottom, 6)
                }
                stateBody
                    .opacity(isOffline ? 0.6 : 1)
                if mode != .loading && mode != .failed {
                    Text(capabilities.macOnlyNote ?? Copy.MovingIn.macOnly)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 16)
                }
            }
        }
        .padding(.horizontal, Space.side)
    }

    @ViewBuilder
    private var stateBody: some View {
        switch mode {
        case .loading:
            HStack(spacing: 12) {
                OrbitRing(size: 18)
                Text(Copy.MovingIn.trackersChecking)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .padding(.vertical, 24)
        case .failed:
            VStack(alignment: .leading, spacing: 14) {
                Text(Copy.MovingIn.trackersLoadFailed)
                    .type(.small)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                Button(Copy.MovingIn.tryAgain) {
                    Task { await loadHosts() }
                }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
            }
            .padding(.vertical, 16)
        case .empty:
            Text(Copy.MovingIn.trackersEmpty)
                .type(.body)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 20)
                .overlay(alignment: .top) { Rule() }
                .padding(.top, 10)
        case .noMatch:
            Text(Copy.MovingIn.trackersNoMatch)
                .type(.body)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 20)
                .overlay(alignment: .top) { Rule() }
                .padding(.top, 10)
        case .ready:
            groupedAdapters
        case .unsupported, .outOfReach:
            EmptyView()
        }
    }

    private var groupedAdapters: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(model.groups.enumerated()), id: \.element.id) { index, group in
                let heading = group.kind == .connected
                    ? Copy.MovingIn.trackersConnectedHeading
                    : Copy.MovingIn.trackersAvailableHeading
                SectionLabel(heading)
                    .padding(.top, index == 0 ? 14 : 22)
                    .padding(.bottom, 8)
                ForEach(group.adapters) { adapter in
                    trackerRow(adapter)
                }
                Rule()
            }
        }
    }

    private func trackerRow(_ adapter: TrackerAdapter) -> some View {
        let statusColor: Color = adapter.needsAttention
            ? HG.bad
            : (adapter.isConnected ? HG.accentText : HG.muted)
        let host = adapter.safeURL?.host
        return VStack(alignment: .leading, spacing: 3) {
            Text(adapter.name)
                .type(.rowStrong)
                .foregroundStyle(isOffline ? HG.muted : HG.ink)
            Text(adapter.statusLabel)
                .type(.label)
                .foregroundStyle(statusColor)
                .fixedSize(horizontal: false, vertical: true)
            if !adapter.capabilityLabel.isEmpty {
                Text(adapter.capabilityLabel)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let host, !host.isEmpty {
                Text(host)
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(1)
                    .truncationMode(.middle)
            } else if adapter.authKind == .cli, let cli = adapter.cli {
                Text(cli)
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, minHeight: 62, alignment: .leading)
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }

    private func resetForNewPairing() {
        loadGeneration &+= 1
        model = TrackerListModel()
        hasLoaded = false
        isLoading = false
        loadFailed = false
        problem = nil
        dismissedOfflineKey = nil
        loadedGeneration = nil
    }

    private func synchronizeWithPairingAndLoad() async {
        let generation = appState.pairingGeneration
        if loadedGeneration != generation {
            resetForNewPairing()
            loadedGeneration = generation
            if let cached = appState.trackersSnapshot {
                model = TrackerListModel(adapters: cached.hosts)
                hasLoaded = true
            }
        }
        guard isOnTop, !isOffline else { return }
        await loadHosts()
    }

    private func loadHosts() async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        loadGeneration &+= 1
        let token = loadGeneration
        isLoading = true
        loadFailed = false
        defer {
            if loadGeneration == token {
                isLoading = false
            }
        }
        do {
            let result = try await client.fetchHostsStatus()
            guard !Task.isCancelled,
                  loadGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else {
                return
            }
            guard result.isSupported else {
                appState.markTrackersUnsupported()
                model = TrackerListModel()
                hasLoaded = true
                return
            }
            hasLoaded = true
            loadFailed = false
            problem = nil
            if let snapshot = result.snapshot {
                model.adapters = snapshot.hosts
                appState.takeTrackersSnapshot(snapshot)
            }
        } catch {
            guard !error.isCancellation,
                  loadGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else {
                return
            }
            if model.adapters.isEmpty {
                loadFailed = true
            }
            problem = appState.message(for: error) ?? Copy.MovingIn.trackersLoadFailed
        }
    }
}
