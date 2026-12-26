import SwiftUI

/// The project page inside the Mac main window.
struct ProjectView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let path: String

    private struct ExtrasLoadKey: Hashable {
        let id: ObjectIdentifier
        let projectsSupported: Bool
        let isFolderMissing: Bool
    }

    var body: some View {
        let _ = app.connectionGeneration
        let work = app.projectWork(for: path)
        let extras = app.projectExtras(for: path)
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

                projectBody(work: work, extras: extras, notice: notice)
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
        .task(id: extrasLoadKey(work: work, extras: extras)) {
            guard let work, let extras, work.capabilities.projects, !work.isFolderMissing else { return }
            await extras.load()
        }
        .onChange(of: app.isConnected) { _, connected in
            guard connected else { return }
            if let work = app.projectWork(for: path), work.connectionError != nil, !work.isLoading {
                Task { await work.load() }
            }
            if let work = app.projectWork(for: path),
               let extras = app.projectExtras(for: path),
               work.capabilities.projects,
               !work.isFolderMissing,
               extras.needsReloadOnReconnect {
                Task { await extras.load() }
            }
        }
        .sheet(
            item: Binding(
                get: { extras?.pendingTrust },
                set: { if $0 == nil { extras?.cancelTrust() } }
            )
        ) { pending in
            if let extras {
                ActionTrustSheet(
                    pending: pending,
                    projectPath: extras.path,
                    onCancel: { extras.cancelTrust() },
                    onConfirm: { _ = extras.triggerTrustAndRun() }
                )
            }
        }
        .sheet(
            isPresented: Binding(
                get: { extras?.pendingClearSpace != nil },
                set: { if !$0 { extras?.cancelClearCaches() } }
            )
        ) {
            if let extras, let pending = extras.pendingClearSpace {
                ClearCachesSheet(
                    space: pending,
                    onCancel: { extras.cancelClearCaches() },
                    onConfirm: { _ = extras.triggerClearCaches() }
                )
            }
        }
    }

    private func extrasLoadKey(work: ProjectWork?, extras: ProjectExtrasWork?) -> ExtrasLoadKey? {
        guard let work, let extras else { return nil }
        return ExtrasLoadKey(
            id: ObjectIdentifier(extras),
            projectsSupported: work.capabilities.projects,
            isFolderMissing: work.isFolderMissing
        )
    }

    private func projectBody(work: ProjectWork, extras: ProjectExtrasWork?, notice: HelperNotice?) -> some View {
        GeometryReader { proxy in
            let showsExtras = work.capabilities.projects
                && !work.isFolderMissing
                && extras?.hasVisibleContent == true
            let maxExtrasHeight = extras?.isAddFormOpen == true
                ? max(220, (proxy.size.height * 0.58).rounded(.down))
                : max(160, (proxy.size.height * 0.42).rounded(.down))
            VStack(spacing: 0) {
                ProjectPageView(
                    work: work,
                    sessions: app.sessions,
                    isHelperUnavailable: notice != nil,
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
                ) {
                    ProjectMergeView(
                        path: path, client: app.client, projectPicture: work.picture,
                        isQuiet: notice != nil || work.isMerging || work.mainButton(sessions: app.sessions) != nil,
                        isReadOnly: notice != nil, isLooking: work.picture?.isLooking == true,
                        onOpenSession: { id in
                            window.show(id)
                            if window.sessionID == id { window.openRequestTab() }
                        },
                        onRemoveCopy: { id in Task { await work.removeCopy(sessionID: id) } },
                        onOpenURL: { Outside.open($0) }
                    )
                    .id(app.connectionGeneration)
                }
                .id(ObjectIdentifier(work))
                // Disable mutating actions and mute the page's filled button while NoticeView is active.
                .disabled(notice != nil)
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                if showsExtras, let extras {
                    Rule()
                    ScrollViewReader { scrollProxy in
                        ScrollView {
                            ProjectExtrasView(extras: extras, isReadOnly: notice != nil)
                        }
                        .scrollBounceBehavior(.basedOnSize)
                        .onChange(of: extras.isAddFormOpen) { _, isOpen in
                            if isOpen {
                                scrollProxy.scrollTo("add-action-form", anchor: .top)
                            }
                        }
                    }
                    .frame(maxHeight: maxExtrasHeight)
                    .disabled(notice != nil)
                }
            }
            .frame(width: proxy.size.width, height: proxy.size.height)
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

/// Mac container for shared `Actions` and `Disk space` sections below `ProjectPageView`.
private struct ProjectExtrasView: View {
    @Bindable var extras: ProjectExtrasWork
    let isReadOnly: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 28) {
            if extras.showsActionsSection {
                VStack(alignment: .leading, spacing: 14) {
                    if let response = extras.actionsResponse {
                        ProjectActionsSection(
                            response: response,
                            isReadOnly: isReadOnly,
                            startingIDs: extras.startingActionIDs,
                            stoppingIDs: extras.stoppingActionIDs,
                            forceStopIDs: extras.forceStopActionIDs,
                            actionNotices: extras.actionNotices,
                            problem: extras.actionsProblem,
                            onRun: { action in
                                extras.requestRun(action)
                            },
                            onStop: { action, force in
                                _ = extras.triggerStop(action, force: force)
                            },
                            onOpenURL: { url in
                                Outside.open(url)
                            },
                            onAdd: {
                                extras.openAddForm()
                            },
                            onRetry: {
                                Task { await extras.loadActions() }
                            }
                        )
                    } else if let problem = extras.actionsProblem {
                        VStack(alignment: .leading, spacing: 8) {
                            MacLabel(Copy.Actions.title)
                            Text(problem)
                                .type(.macRow)
                                .foregroundStyle(HG.bad)
                                .textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                            Button(Copy.Files.tryAgain) {
                                Task { await extras.loadActions() }
                            }
                            .buttonStyle(.macPill(isFilled: false, height: 28))
                            .disabled(isReadOnly)
                            Rule()
                        }
                    }

                    if extras.isAddFormOpen {
                        AddActionForm(extras: extras, isReadOnly: isReadOnly)
                            .id("add-action-form")
                    }
                }
            }

            if extras.showsSpaceSection {
                VStack(alignment: .leading, spacing: 8) {
                    ProjectSpaceSection(
                        state: extras.spaceSectionState(isReadOnly: isReadOnly),
                        onClearCaches: { extras.requestClearCaches() },
                        onRetry: { Task { await extras.loadSpace() } }
                    )
                    if let spaceNotice = extras.spaceNotice {
                        ProblemLine(text: spaceNotice, isProblem: false) {
                            extras.dismissSpaceNotice()
                        }
                    }
                }
            }
        }
        .frame(maxWidth: 720, alignment: .leading)
        .padding(.horizontal, Sized.side)
        .padding(.vertical, 20)
        .frame(maxWidth: .infinity)
    }
}

private struct AddActionForm: View {
    @Bindable var extras: ProjectExtrasWork
    let isReadOnly: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(Copy.Actions.addTitle)
                Text(Copy.Actions.addNote)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            field(label: Copy.Actions.nameField, placeholder: "Dev", text: $extras.actionDraft.name, isMono: false)
            field(label: Copy.Actions.commandField, placeholder: "pnpm dev", text: $extras.actionDraft.command, isMono: true)
            field(
                label: Copy.Actions.previewURLField,
                placeholder: Copy.Actions.previewURLPlaceholder,
                text: $extras.actionDraft.previewURL,
                isMono: true
            )

            VStack(spacing: 0) {
                SwitchRow(title: Copy.Actions.runOnCreate, hasRule: false, isOn: $extras.actionDraft.runOnCreate)
                SwitchRow(title: Copy.Actions.runAsync, isOn: $extras.actionDraft.isAsync)
                SwitchRow(title: Copy.Actions.stopOnSettle, isOn: $extras.actionDraft.stopOnSettle)
                SwitchRow(title: Copy.Actions.runOnSettle, isOn: $extras.actionDraft.runOnSettle)
            }
            .disabled(extras.isSavingAction || isReadOnly)

            if let problem = extras.addActionProblem {
                ProblemLine(text: problem) { extras.addActionProblem = nil }
            }

            HStack(spacing: 10) {
                Spacer(minLength: 0)
                Button(Copy.Actions.cancel) { extras.cancelAddForm() }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .disabled(extras.isSavingAction)
                Button(extras.isSavingAction ? Copy.Actions.saving : Copy.Actions.addSave) {
                    Task { await extras.saveAction() }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .disabled(extras.isSavingAction || isReadOnly)
            }
            Rule()
        }
    }

    private func field(label: String, placeholder: String, text: Binding<String>, isMono: Bool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label)
                .type(.macNote)
                .foregroundStyle(HG.dim)
            TextField("", text: text, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(isMono ? .macMono : .macBody)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .frame(height: 34)
                .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
                .disabled(extras.isSavingAction || isReadOnly)
                .accessibilityLabel(label)
        }
    }
}

private struct ActionTrustSheet: View {
    let pending: ProjectExtrasWork.PendingTrust
    let projectPath: String
    let onCancel: () -> Void
    let onConfirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Actions.trustAsk(pending.action.name))
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Actions.trustNote)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)

            ScrollView {
                Text(verbatim: pending.action.command)
                    .type(.macMono)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 220)
            .scrollBounceBehavior(.basedOnSize)
            .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
            .padding(.top, 14)

            Text(verbatim: PathWords.short(projectPath))
                .type(.macMonoSmall)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
                .truncationMode(.middle)
                .padding(.top, 10)

            if let previewURL = pending.action.safePreviewURL {
                Text(verbatim: previewURL.absoluteString)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .padding(.top, 4)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Actions.cancel, action: onCancel)
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(Copy.Actions.trustRun, action: onConfirm)
                    .buttonStyle(.macPill())
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}

private struct ClearCachesSheet: View {
    let space: ProjectSpace
    let onCancel: () -> Void
    let onConfirm: () -> Void

    var body: some View {
        let safeFolders = space.safeFolders
            .filter(\.isValidClearTarget)
            .sorted { lhs, rhs in
                if lhs.bytes != rhs.bytes { return lhs.bytes > rhs.bytes }
                return lhs.id < rhs.id
            }
        let visible = Array(safeFolders.prefix(ProjectSpace.topFolderLimit))
        let extra = max(0, safeFolders.count - visible.count)

        VStack(alignment: .leading, spacing: 0) {
            Text(space.clearConfirmationTitle)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Text("\(Copy.Space.clearNote) \(Copy.Space.reinstallNote)")
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)

            if !visible.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(visible.enumerated()), id: \.element.id) { index, folder in
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                Text(verbatim: folder.id)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.muted)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                    .help(folder.id)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                Text(verbatim: folder.formattedSize)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.ink)
                                    .fixedSize()
                            }
                            .padding(.vertical, 6)
                            .overlay(alignment: .top) { if index > 0 { Rule() } }
                        }
                        if extra > 0 {
                            Text(Copy.Space.andMore(extra))
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .padding(.vertical, 6)
                                .overlay(alignment: .top) { Rule() }
                        }
                        Rule()
                    }
                }
                .frame(maxHeight: 200)
                .scrollBounceBehavior(.basedOnSize)
                .padding(.top, 14)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Actions.cancel, action: onCancel)
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(Copy.Space.clearCaches, action: onConfirm)
                    .buttonStyle(.macPill(removes: true))
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 460, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}
