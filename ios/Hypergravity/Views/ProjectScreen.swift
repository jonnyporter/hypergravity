import SwiftUI

/// One project folder on the iPhone, backed by the shared `ProjectPageView`.
struct ProjectScreen: View {
    let path: String

    @EnvironmentObject private var appState: AppState

    var body: some View {
        if let work = appState.projectWork(for: path) {
            ProjectScreenBody(work: work, path: path)
        } else {
            VStack(spacing: 0) {
                ProjectBar(title: PathWords.name(path))
                if let issue = appState.connectionIssue, !appState.isConnected {
                    OutOfReach(issue: issue)
                } else {
                    Spacer(minLength: 0)
                }
            }
            .screen()
        }
    }
}

private struct ProjectScreenBody: View {
    @ObservedObject var work: ProjectWork
    let path: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var dismissedOfflineKey: String?

    private var isOnTop: Bool { navigator.path.last == .project(path) }
    private var offlineIssue: ConnectionIssue? { projectOfflineIssue(appState: appState, work: work) }

    var body: some View {
        VStack(spacing: 0) {
            ProjectBar(title: work.picture?.name ?? PathWords.name(path)) {
                if work.capabilities.projects, !work.isFolderMissing, offlineIssue == nil {
                    Button(Copy.Project.newSession) {
                        let draft = NewSessionDraft()
                        draft.folder = work.picture?.path ?? path
                        navigator.open(.newSession(draft))
                    }
                    .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                    .fixedSize()
                }
            }
            if let issue = offlineIssue, work.picture == nil {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: work.lastRefreshedAt ?? appState.lastHeardAt,
                        isRetrying: appState.isRefreshing || work.isLoading,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: { Task { await retryProject() } }
                    )
                }
                ProjectPageView(
                    work: work,
                    sessions: appState.sessions,
                    onOpenPiece: { pieceID in
                        navigator.open(.projectPiece(path: path, pieceID: pieceID))
                    },
                    onOpenCheckpoint: { checkpoint in
                        navigator.open(.projectCheckpoint(path: path, checkpoint: checkpoint))
                    },
                    onOpenURL: nil,
                    onBack: { navigator.back() },
                    onRetry: { Task { await retryProject() } }
                )
                .disabled(offlineIssue != nil)
                .pullForNews { await retryProject() }
            }
        }
        .screen()
        .onChange(of: appState.sessions, initial: true) { _, updated in
            if work.observeSessions(updated), offlineIssue == nil {
                Task { await work.refresh() }
            }
        }
        .task(id: scenePhase == .active && isOnTop) {
            guard scenePhase == .active, isOnTop else { return }
            if work.picture != nil, offlineIssue == nil {
                await work.refresh(includeCheckpoints: true)
            }
            guard !Task.isCancelled, appState.isConnected else { return }
            await appState.refreshSessions()
        }
        .task(id: scenePhase == .active && isOnTop && (work.isMerging || offlineIssue != nil)) {
            // HomeScreen stops polling while covered, so keep refreshing until merges settle or reach returns.
            guard scenePhase == .active, isOnTop, work.isMerging || offlineIssue != nil else { return }
            while !Task.isCancelled, work.isMerging || offlineIssue != nil {
                try? await Task.sleep(for: work.isMerging ? .milliseconds(2000) : .milliseconds(3500))
                guard !Task.isCancelled else { return }
                let wasConnected = appState.isConnected
                await appState.refreshLiveSilently()
                if !Task.isCancelled, wasConnected, appState.isConnected, work.connectionError != nil {
                    await work.load()
                }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected {
                dismissedOfflineKey = nil
                Task { await work.load() }
            }
        }
        .onChange(of: appState.isRefreshing) { wasRefreshing, isRefreshing in
            if wasRefreshing, !isRefreshing, appState.isConnected, work.picture == nil, work.connectionError != nil {
                Task { await work.load() }
            }
        }
    }

    private func retryProject() async {
        let wasConnected = appState.isConnected
        dismissedOfflineKey = nil
        await appState.refreshAll()
        guard !Task.isCancelled, wasConnected, appState.isConnected else { return }
        await work.load()
    }
}

/// Detail screen for one piece of work in a project.
struct ProjectPieceScreen: View {
    let path: String
    let pieceID: String

    @EnvironmentObject private var appState: AppState

    var body: some View {
        if let work = appState.projectWork(for: path) {
            ProjectPieceBody(work: work, path: path, pieceID: pieceID)
        } else {
            VStack(spacing: 0) {
                ScreenHead(title: PathWords.name(path), isQuiet: true)
                if let issue = appState.connectionIssue, !appState.isConnected {
                    OutOfReach(issue: issue)
                } else {
                    Spacer(minLength: 0)
                }
            }
            .screen()
        }
    }
}

private struct ProjectPieceBody: View {
    @ObservedObject var work: ProjectWork
    let path: String
    let pieceID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var dismissedOfflineKey: String?
    @State private var didMountOnline = false

    private var isOnTop: Bool { navigator.path.last == .projectPiece(path: path, pieceID: pieceID) }
    private var summary: ProjectPiece? { work.picture?.pieces.first(where: { $0.id == pieceID }) }
    private var session: SessionSummary? {
        summary?.session.flatMap { id in appState.sessions.first(where: { $0.id == id }) }
    }
    private var hasLoadedThisPiece: Bool { work.selectedPieceID == pieceID && work.selectedPiece != nil }
    private var offlineIssue: ConnectionIssue? { projectOfflineIssue(appState: appState, work: work) }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: work.picture?.name ?? PathWords.name(path), isQuiet: true)
            if let issue = offlineIssue, !(didMountOnline && hasLoadedThisPiece) {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: work.lastRefreshedAt ?? appState.lastHeardAt,
                        isRetrying: appState.isRefreshing || work.isLoadingPiece,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: { Task { await retryPiece() } }
                    )
                }
                ProjectPieceView(
                    project: work,
                    pieceID: pieceID,
                    summary: summary,
                    session: session,
                    onOpenSession: session == nil ? nil : { openSession(id: $0) },
                    onMerge: { target in Task { await work.mergeSession(target) } },
                    onRemoveCopy: { sessionID in Task { await work.removeCopy(sessionID: sessionID) } },
                    onShowInFinder: nil,
                    onOpenTerminal: nil
                )
                .disabled(offlineIssue != nil)
            }
        }
        .screen()
        .onChange(of: offlineIssue == nil, initial: true) { _, isOnline in
            if isOnline { didMountOnline = true }
        }
        .onChange(of: appState.sessions, initial: true) { _, updated in
            if work.observeSessions(updated), offlineIssue == nil {
                Task { await work.refresh() }
            }
        }
        .task(id: scenePhase == .active && isOnTop && (work.isMerging || offlineIssue != nil)) {
            guard scenePhase == .active, isOnTop, work.isMerging || offlineIssue != nil else { return }
            while !Task.isCancelled, work.isMerging || offlineIssue != nil {
                try? await Task.sleep(for: work.isMerging ? .milliseconds(2000) : .milliseconds(3500))
                guard !Task.isCancelled else { return }
                let wasConnected = appState.isConnected
                await appState.refreshLiveSilently()
                if !Task.isCancelled, wasConnected, appState.isConnected, work.connectionError != nil {
                    await work.load()
                }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected {
                dismissedOfflineKey = nil
                if didMountOnline, !hasLoadedThisPiece {
                    Task { await work.loadPiece(id: pieceID) }
                }
            }
        }
        .onChange(of: appState.isRefreshing) { wasRefreshing, isRefreshing in
            if wasRefreshing, !isRefreshing, appState.isConnected, !hasLoadedThisPiece, work.pieceProblem != nil {
                Task { await work.loadPiece(id: pieceID) }
            }
        }
    }

    private func openSession(id: String) {
        if let existing = navigator.path.compactMap(\.chat).first(where: { $0.session.id == id }) {
            navigator.back(to: { $0 == .chat(existing) })
            return
        }
        guard let matched = appState.sessions.first(where: { $0.id == id }),
              let chat = ChatModel(session: matched, appState: appState, tipJar: tipJar) else {
            return
        }
        navigator.open(.chat(chat))
    }

    private func retryPiece() async {
        let wasConnected = appState.isConnected
        dismissedOfflineKey = nil
        await appState.refreshAll()
        guard !Task.isCancelled, wasConnected, appState.isConnected else { return }
        await work.loadPiece(id: pieceID)
    }
}

/// Preview, selective restore, and undo screen for one project checkpoint.
struct ProjectCheckpointScreen: View {
    let path: String
    let checkpoint: ProjectCheckpoint

    @EnvironmentObject private var appState: AppState

    var body: some View {
        if let work = appState.projectWork(for: path) {
            ProjectCheckpointBody(work: work, path: path, checkpoint: checkpoint)
        } else {
            VStack(spacing: 0) {
                ScreenHead(title: PathWords.name(path), isQuiet: true)
                if let issue = appState.connectionIssue, !appState.isConnected {
                    OutOfReach(issue: issue)
                } else {
                    Spacer(minLength: 0)
                }
            }
            .screen()
        }
    }
}

private struct ProjectCheckpointBody: View {
    @ObservedObject var work: ProjectWork
    let path: String
    let checkpoint: ProjectCheckpoint

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var dismissedOfflineKey: String?
    @State private var didMountOnline = false

    private var isOnTop: Bool {
        navigator.path.last == .projectCheckpoint(path: path, checkpoint: checkpoint)
    }
    private var hasLoadedThisPreview: Bool {
        work.activeCheckpoint?.id == checkpoint.id && work.checkpointPreview != nil
    }
    private var offlineIssue: ConnectionIssue? { projectOfflineIssue(appState: appState, work: work) }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: work.picture?.name ?? PathWords.name(path), isQuiet: true)
            if let issue = offlineIssue, !(didMountOnline && hasLoadedThisPreview) {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: work.lastRefreshedAt ?? appState.lastHeardAt,
                        isRetrying: appState.isRefreshing,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: { Task { await retryCheckpoint() } }
                    )
                }
                ProjectCheckpointsView(
                    project: work,
                    checkpoint: checkpoint,
                    onClose: { navigator.back() }
                )
                .disabled(offlineIssue != nil)
            }
        }
        .screen()
        .onChange(of: offlineIssue == nil, initial: true) { _, isOnline in
            if isOnline { didMountOnline = true }
        }
        .task(id: scenePhase == .active && isOnTop && offlineIssue != nil) {
            guard scenePhase == .active, isOnTop, offlineIssue != nil else { return }
            while !Task.isCancelled, offlineIssue != nil {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                let wasConnected = appState.isConnected
                await appState.refreshLiveSilently()
                if !Task.isCancelled, wasConnected, appState.isConnected, work.connectionError != nil {
                    await work.load()
                }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected {
                dismissedOfflineKey = nil
                if didMountOnline, !hasLoadedThisPreview {
                    Task { await work.openCheckpoint(checkpoint) }
                }
            }
        }
        .onChange(of: appState.isRefreshing) { wasRefreshing, isRefreshing in
            if wasRefreshing, !isRefreshing, appState.isConnected, !hasLoadedThisPreview,
               case .failed = work.checkpointPhase {
                Task { await work.openCheckpoint(checkpoint) }
            }
        }
        .onDisappear {
            if !navigator.path.contains(.projectCheckpoint(path: path, checkpoint: checkpoint)),
               work.activeCheckpoint?.id == checkpoint.id,
               work.checkpointPhase != .restoring {
                work.closeCheckpoint()
            }
        }
    }

    private func retryCheckpoint() async {
        let wasConnected = appState.isConnected
        dismissedOfflineKey = nil
        await appState.refreshAll()
        guard !Task.isCancelled, wasConnected, appState.isConnected else { return }
        await work.openCheckpoint(checkpoint)
    }
}

/// Top banner shown above a cached read-only project snapshot when the Mac cannot be reached.
struct OfflineProjectBanner: View {
    let issue: ConnectionIssue
    let lastUpdated: Date?
    let isRetrying: Bool
    @Binding var dismissedKey: String?
    let onRetry: () -> Void

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    private var text: String {
        let timestamp = lastUpdated.map { Copy.Project.lastUpdated(TimestampFormatter.short($0)) }
        return SentenceWords.joined([issue.title, timestamp])
    }

    var body: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
            : AnyLayout(HStackLayout(spacing: 16))
        VStack(alignment: .leading, spacing: 0) {
            if dismissedKey != issue.title {
                NoticeLine(text: text, isProblem: false) { dismissedKey = issue.title }
                    .padding(.horizontal, Space.side)
            }
            layout {
                if issue.isFixedByPairing {
                    Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }
                        .plainButton(HG.accentText, isStrong: true)
                } else {
                    Button(isRetrying ? "Retrying" : Copy.Files.tryAgain, action: onRetry)
                        .plainButton(HG.accentText, isStrong: true)
                        .disabled(isRetrying)
                }
                Button("Connection") { navigator.open(.connection) }
                    .plainButton()
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, Space.side)
            .overlay(alignment: .bottom) { Rule() }
        }
        .frame(maxWidth: ScreenWidth.column, alignment: .leading)
        .frame(maxWidth: .infinity)
    }
}

private struct ProjectBar<Trailing: View>: View {
    let title: String
    @ViewBuilder var trailing: Trailing

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                BackButton { navigator.back() }
                Text(verbatim: title)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                if !typeSize.isAccessibilitySize {
                    trailing
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                }
            }
            .frame(minHeight: 44)
            if typeSize.isAccessibilitySize {
                trailing
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .padding(.leading, 52)
            }
        }
        .padding(.top, 3)
        .padding(.leading, 12)
        .padding(.trailing, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }
}

extension ProjectBar where Trailing == EmptyView {
    init(title: String) {
        self.init(title: title) { EmptyView() }
    }
}

@MainActor
private func projectOfflineIssue(appState: AppState, work: ProjectWork) -> ConnectionIssue? {
    if let issue = appState.connectionIssue, !appState.isConnected {
        return issue
    }
    if let error = work.connectionError {
        return appState.connectionIssue(for: error)
    }
    return nil
}
