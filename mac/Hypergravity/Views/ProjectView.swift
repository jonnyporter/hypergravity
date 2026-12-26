import SwiftUI

/// The project page inside the Mac main window.
struct ProjectView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let path: String

    var body: some View {
        let _ = app.connectionGeneration
        let work = app.projectWork(for: path)
        let notice = HelperNotice(app.supervisor.state)
        VStack(spacing: 0) {
            header(work: work)
            if let notice {
                NoticeView(notice: notice)
                    .frame(maxWidth: 720)
                    .padding(.horizontal, 24)
                    .padding(.top, 16)
            }
            if let work {
                if let client = app.client {
                    MultiRepoProjectReposSection(
                        model: MultiRepoProjectReposModel(path: path, client: client),
                        isReadOnly: notice != nil,
                        onSaved: { Task { await work.refresh(includeCheckpoints: true) } }
                    )
                    .id("\(path)#\(app.connectionGeneration)")
                }
                ProjectPageView(
                    work: work,
                    sessions: app.sessions,
                    onOpenPiece: { pieceID in
                        window.projectSide = .piece(pieceID)
                    },
                    onOpenCheckpoint: { checkpoint in
                        window.projectSide = .checkpoint(checkpoint)
                    },
                    onOpenURL: { url in
                        Outside.open(url)
                    },
                    onBack: {
                        window.startNew()
                    },
                    onRetry: {
                        Task { await work.load() }
                    }
                )
                .id(ObjectIdentifier(work))
                // Disable mutating actions and mute the page's filled button while NoticeView is active.
                .disabled(notice != nil)
                .onChange(of: app.sessions, initial: true) { _, updated in
                    work.syncSessions(updated)
                }
            } else if notice == nil {
                waitingForHelper
            } else {
                Spacer()
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task(id: work.map(ObjectIdentifier.init)) {
            // Fresh loads are started by ProjectPageView; revisiting a cached project refreshes quietly.
            guard let work, work.picture != nil, !work.isLoading else { return }
            await work.refresh(includeCheckpoints: true)
        }
        .onChange(of: app.isConnected) { _, connected in
            guard connected, let work = app.projectWork(for: path),
                  work.connectionError != nil, !work.isLoading else {
                return
            }
            Task { await work.load() }
        }
    }

    private func header(work: ProjectWork?) -> some View {
        let name = work?.picture?.name ?? PathWords.name(path)
        let shortPath = PathWords.short(work?.picture?.path ?? path)
        return TopBar(height: typeSize.isAccessibilitySize ? 68 : 52) {
            Group {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: name)
                            .type(.macBar)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Text(verbatim: shortPath)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Text(verbatim: name)
                            .type(.macBar)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .layoutPriority(1)
                        Text(verbatim: shortPath)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)

            Button(Copy.Project.newSession) {
                window.startNew(folder: work?.picture?.path ?? path)
            }
            .buttonStyle(.macQuiet())
            .fixedSize()
        }
    }

    private var waitingForHelper: some View {
        HStack(spacing: 12) {
            OrbitRing(size: 18, dotSize: 5)
            Text(Copy.Project.scanning)
                .type(.macRow)
                .foregroundStyle(HG.muted)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
    }
}

/// Right detail panel for inspecting a project piece or restoring a checkpoint.
struct ProjectSidePanel: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    @ObservedObject var work: ProjectWork
    let side: WindowModel.ProjectSide
    let covers: Bool

    var body: some View {
        let notice = HelperNotice(app.supervisor.state)
        let isQuiet = notice != nil || (!covers && (work.isMerging || work.mainButton(sessions: app.sessions) != nil))
        let isRestoringCurrent = Self.isRestoringCurrent(work: work, side: side)
        VStack(spacing: 0) {
            TopBar(isLeading: covers) {
                Text(verbatim: barTitle)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 0)
                CloseButton(label: covers ? Copy.Project.back : "Close panel") {
                    Self.close(work: work, side: side, window: window)
                }
                .disabled(isRestoringCurrent)
            }
            if covers, let notice {
                NoticeView(notice: notice)
                    .padding(.horizontal, 20)
                    .padding(.top, 16)
            }
            Group {
                switch side {
                case let .piece(pieceID):
                    let summary = work.picture?.pieces.first { $0.id == pieceID }
                    let session = summary?.session.flatMap(app.session)
                    ProjectPieceView(
                        project: work,
                        pieceID: pieceID,
                        summary: summary,
                        session: session,
                        isQuiet: isQuiet,
                        onOpenSession: { sessionID in
                            window.show(sessionID)
                        },
                        onMerge: { target in
                            Task { await work.mergeSession(target) }
                        },
                        onRemoveCopy: { sessionID in
                            Task { await work.removeCopy(sessionID: sessionID) }
                        },
                        onShowInFinder: { folderPath in
                            Outside.showInFinder(folderPath)
                        },
                        onOpenTerminal: { folderPath in
                            Outside.openTerminal(in: folderPath)
                        }
                    )
                    .id(pieceID)
                case let .checkpoint(checkpoint):
                    ProjectCheckpointsView(
                        project: work,
                        checkpoint: checkpoint,
                        isQuiet: isQuiet,
                        onClose: {
                            window.closeSide()
                        }
                    )
                    .id(checkpoint.id)
                }
            }
            .disabled(notice != nil)
        }
        .frame(maxHeight: .infinity, alignment: .top)
        .background(HG.background)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Side panel")
        .onChange(of: app.sessions, initial: true) { _, updated in
            work.syncSessions(updated)
        }
    }

    private var barTitle: String {
        switch side {
        case .piece:
            return work.picture?.name ?? PathWords.name(work.path)
        case .checkpoint:
            return Copy.Project.checkpoints
        }
    }

    static func isRestoringCurrent(work: ProjectWork, side: WindowModel.ProjectSide) -> Bool {
        guard case let .checkpoint(checkpoint) = side else { return false }
        return work.activeCheckpoint?.id == checkpoint.id && work.checkpointPhase == .restoring
    }

    @MainActor
    static func close(work: ProjectWork, side: WindowModel.ProjectSide, window: WindowModel) {
        switch side {
        case let .piece(pieceID):
            if work.selectedPieceID == pieceID { work.closePiece() }
        case let .checkpoint(checkpoint):
            guard !isRestoringCurrent(work: work, side: side) else { return }
            if work.activeCheckpoint?.id == checkpoint.id { work.closeCheckpoint() }
        }
        window.closeSide()
    }
}
