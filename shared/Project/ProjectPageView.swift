import SwiftUI

/// Shared project page body used inside the Mac project window and the iPhone project screen.
struct ProjectPageView<Sections: View, Extras: View>: View {
    @ObservedObject var work: ProjectWork
    let sessions: [SessionSummary]
    var isHelperUnavailable = false
    var canRevokeCommands = true
    let onOpenPiece: (String) -> Void
    let onOpenCheckpoint: (ProjectCheckpoint) -> Void
    /// Supplied on Mac to open local server ports and root HTML pages in the browser.
    var onOpenURL: ((URL) -> Void)?
    var onBack: (() -> Void)?
    var onRetry: (() -> Void)?
    @ViewBuilder var projectSections: () -> Sections
    @ViewBuilder var projectExtras: () -> Extras

    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var filterText = ""
    @State private var foldState = ProjectGraph.GroupState()
    @State private var isConfirmingStartGit = false
    @State private var isChoosingChecks = false
    @State private var tickedChecks: Set<String> = []
    @State private var customCheckCommand = ""
    @State private var isSavingCheckpointFormOpen = false
    @State private var folderNames = ""
    @State private var editingFolders = false
    @State private var ignoredNames = ""
    @State private var checkpointLabel = ""

    private struct PollKey: Hashable {
        let path: String
        let isLooking: Bool
        let hasError: Bool
    }

    private var isReadOnly: Bool { isHelperUnavailable || work.connectionError != nil }

    private var columnMaxWidth: CGFloat {
        #if os(macOS)
        720
        #else
        ScreenWidth.column
        #endif
    }

    var body: some View {
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                content
            }
            .frame(maxWidth: columnMaxWidth, alignment: .leading)
            .frame(maxWidth: .infinity)
        } foot: {
            EmptyView()
        }
        .onChange(of: work.path) { _, _ in
            resetLocalState()
        }
        .task(id: work.path) {
            if work.picture == nil && !work.isLoading {
                await work.load()
            }
        }
        .task(id: PollKey(
            path: work.path,
            isLooking: scenePhase == .active && work.picture?.isLooking == true,
            hasError: work.problem != nil || work.connectionError != nil
        )) {
            if scenePhase == .active { await work.pollIfLooking() }
        }
        .onChange(of: sessions, initial: true) { _, updated in
            if isHelperUnavailable {
                _ = work.observeSessions(updated)
            } else {
                work.syncSessions(updated)
            }
        }
    }

    private func resetLocalState() {
        filterText = ""
        foldState = ProjectGraph.GroupState()
        isConfirmingStartGit = false
        isChoosingChecks = false
        tickedChecks = []
        customCheckCommand = ""
        isSavingCheckpointFormOpen = false
        checkpointLabel = ""
    }

    @ViewBuilder
    private var content: some View {
        if !work.capabilities.projects {
            WorkHead(title: Copy.Project.updateMac)
        } else if work.isFolderMissing {
            missingFolderState
        } else if let picture = work.picture {
            loadedState(picture)
        } else if let problem = work.problem, !work.isLoading {
            errorState(problem)
        } else {
            scanningState
        }
    }

    private var scanningState: some View {
        HStack(spacing: 12) {
            OrbitRing(size: 18, dotSize: 5)
            Text(Copy.Project.scanning)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, Sized.top)
        .accessibilityElement(children: .combine)
    }

    private var missingFolderState: some View {
        VStack(alignment: .leading, spacing: 16) {
            WorkHead(title: work.picture?.name ?? PathWords.name(work.path))
            if let problem = work.problem, !problem.isEmpty {
                WorkProblem(text: problem)
                    .padding(.horizontal, Sized.side)
            }
            if let onBack {
                WorkButtons {} main: {
                    Button(Copy.Project.back, action: onBack)
                        .mainButton(isFilled: false)
                }
                .padding(.horizontal, Sized.side)
            }
        }
    }

    private func errorState(_ problem: String) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            WorkHead(title: PathWords.name(work.path))
            WorkProblem(text: problem)
                .padding(.horizontal, Sized.side)
            WorkButtons {} main: {
                Button(Copy.Files.tryAgain) { retry() }
                    .mainButton(isFilled: false)
            }
            .padding(.horizontal, Sized.side)
        }
    }

    private func loadedState(_ picture: ProjectPicture) -> some View {
        let isFirstScan = ProjectGraph.isFirstScan(picture)
        let graph = ProjectGraph(picture: picture, filter: filterText, foldState: foldState)
        let webPages: [(name: String, url: URL)] = onOpenURL == nil
            ? []
            : picture.webPages.compactMap { page in
                ProjectGraph.webPageURL(projectPath: picture.path, page: page).map { (page, $0) }
            }
        let showsGraph = picture.hasGit && (graph.totalGraphPieces > 0 || graph.moreLandedText != nil)
        let showsCleanUp = picture.hasGit && !graph.cleanUpPieces.isEmpty
        let showsRunning = picture.runningProblem != nil || !picture.programs.isEmpty || !webPages.isEmpty
        let showsLandingPreference = picture.hasGit && picture.takesRequests
        let showsPreferences = showsLandingPreference || !picture.alwaysAllowed.isEmpty

        return VStack(alignment: .leading, spacing: 0) {
            if isReadOnly {
                offlineNotice
                    .padding(.horizontal, Sized.side)
                    .padding(.top, Sized.top)
            }

            if isFirstScan && picture.headline == Copy.Project.scanning {
                firstScanHead(picture)
            } else {
                WorkHead(title: picture.headline, note: picture.detail)

                if picture.isLooking {
                    HStack(spacing: 10) {
                        OrbitRing(size: 14, dotSize: 4)
                        Text(Copy.Project.scanning)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 8)
                    .accessibilityElement(children: .combine)
                }
            }

            if let landingProblem = work.landingProblem {
                WorkProblem(text: landingProblem)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 12)
            }

            if let problem = work.problem, !isReadOnly {
                VStack(alignment: .leading, spacing: 8) {
                    WorkProblem(text: problem)
                    Button(Copy.Files.tryAgain) { retry() }
                        .plainButton()
                }
                .padding(.horizontal, Sized.side)
                .padding(.top, 12)
            }

            if !isFirstScan {
                mainAction(picture)
            }

            if showsGraph {
                ProjectGraphView(
                    graph: graph,
                    filter: $filterText,
                    foldState: $foldState,
                    onSelectPiece: onOpenPiece
                )
                .padding(.horizontal, Sized.side)
                .padding(.top, 24)
            }

            if showsCleanUp {
                cleanUpSection(graph)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 28)
            }

            if showsRunning {
                runningSection(programs: picture.programs, problem: picture.runningProblem, webPages: webPages)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 28)
            }

            if picture.hasGit {
                checksSection(picture)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 28)
            }

            if picture.hasGit && work.capabilities.checkpoints {
                checkpointsSection
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 28)
            }

            if !isFirstScan && picture.hasGit {
                projectSections()
                    .padding(.horizontal, Sized.side)
            }

            projectExtras()

            if showsPreferences {
                preferencesSection(picture, showsLandingPreference: showsLandingPreference)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 28)
            }
        }
    }

    private func firstScanHead(_ picture: ProjectPicture) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .center, spacing: 12) {
                OrbitRing(size: 18, dotSize: 5)
                    .accessibilityHidden(true)
                Text.marked(picture.headline, code: Sized.mono)
                    .type(Sized.title)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
            }
            if let note = picture.detail, !note.isEmpty {
                Text.marked(note, code: Sized.mono)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Sized.side)
        .padding(.top, Sized.top)
    }

    private var offlineNotice: some View {
        let updated = work.lastRefreshedAt.map { Copy.Project.lastUpdated(TimestampFormatter.short($0)) }
        let note = [Copy.Project.offlineNote, updated].compactMap { $0 }.joined(separator: " ")
        let message = Text(note)
            .type(Sized.note)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
        let retryButton = Button(Copy.Files.tryAgain) { retry() }
            .plainButton()
            .fixedSize()
        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 0) {
                    message
                    retryButton
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    message
                    retryButton
                }
            }
        }
        .padding(.bottom, 4)
    }

    // MARK: - Single main button

    @ViewBuilder
    private func mainAction(_ picture: ProjectPicture) -> some View {
        let action = work.mainButton(sessions: sessions)
        if isConfirmingStartGit && !picture.hasGit && work.capabilities.initGit {
            VStack(alignment: .leading, spacing: 12) {
                Text(Copy.Project.startGitTitle(picture.name))
                    .type(Sized.strong)
                    .foregroundStyle(HG.ink)
                Text(Copy.Project.startGitNote)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                WorkButtons {
                    Button(Copy.Git.notNow) { isConfirmingStartGit = false }
                        .disabled(work.isStartingGit)
                } main: {
                    Button(work.isStartingGit ? Copy.Project.startingGit : Copy.Project.startGit) {
                        Task {
                            await work.startGit()
                            if work.picture?.hasGit == true || !work.capabilities.initGit {
                                isConfirmingStartGit = false
                            }
                        }
                    }
                    .mainButton(isFilled: !isReadOnly)
                    .disabled(work.isStartingGit || isReadOnly)
                }
            }
            .padding(.horizontal, Sized.side)
            .padding(.top, 20)
        } else if work.isMerging {
            Button(Copy.Project.merging) {}
                .mainButton(isFilled: !isReadOnly)
                .disabled(true)
                .padding(.horizontal, Sized.side)
                .padding(.top, 20)
        } else if let action {
            Group {
                switch action {
                case .startGit:
                    Button(work.isStartingGit ? Copy.Project.startingGit : Copy.Project.startGit) {
                        isConfirmingStartGit = true
                    }
                    .mainButton(isFilled: !isReadOnly)
                    .disabled(work.isStartingGit || isReadOnly)

                case let .showMissingLines(pieceID):
                    Button(Copy.Project.showMissingLines) {
                        onOpenPiece(pieceID)
                    }
                    .mainButton(isFilled: !isReadOnly)

                case let .merge(sessionIDs, branch):
                    let title = sessionIDs.count == 1
                        ? Copy.Project.landsByMerge(branch)
                        : Copy.Project.mergeReady(sessionIDs.count)
                    Button(title) {
                        Task { await work.mergeReady(sessions: sessions) }
                    }
                    .mainButton(isFilled: !isReadOnly)
                    .disabled(work.isMerging || isReadOnly)
                }
            }
            .padding(.horizontal, Sized.side)
            .padding(.top, 20)
        }
    }

    // MARK: - To clean up

    private func cleanUpSection(_ graph: ProjectGraph) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Project.toCleanUp)
                .padding(.bottom, 6)
            ForEach(Array(graph.cleanUpPieces.enumerated()), id: \.element.id) { index, piece in
                cleanUpRow(piece, hasRule: index > 0)
            }
            if let fold = graph.cleanUpFold {
                Button(fold.title) { foldState.toggle(fold.group) }
                    .plainButton()
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .overlay(alignment: .top) { if fold.hasRule { Rule() } }
            }
            Rule()
        }
    }

    @ViewBuilder
    private func cleanUpRow(_ piece: ProjectPiece, hasRule: Bool) -> some View {
        let canRemoveCopy = piece.stage == .landed && piece.session != nil
        let sessionID = piece.session
        let isRemoving = sessionID.map { work.removingCopySessionIDs.contains($0) } ?? false

        Group {
            if canRemoveCopy, let sessionID {
                let removeButton = Button(isRemoving ? Copy.Project.removing : Copy.Project.removeCopy) {
                    Task { await work.removeCopy(sessionID: sessionID) }
                }
                .plainButton()
                .disabled(isRemoving || isReadOnly)
                .fixedSize()

                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 0) {
                        Button { onOpenPiece(piece.id) } label: {
                            WorkLine(title: piece.title, note: piece.note, hasRule: false)
                        }
                        .buttonStyle(.row)
                        removeButton
                    }
                } else {
                    HStack(alignment: .center, spacing: 12) {
                        Button { onOpenPiece(piece.id) } label: {
                            WorkLine(title: piece.title, note: piece.note, hasRule: false)
                        }
                        .buttonStyle(.row)
                        removeButton
                    }
                }
            } else {
                Button { onOpenPiece(piece.id) } label: {
                    WorkLine(title: piece.title, note: piece.note, hasRule: false)
                }
                .buttonStyle(.row)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    // MARK: - Running

    private func runningSection(programs: [ProjectProgram], problem: String?, webPages: [(name: String, url: URL)]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if !programs.isEmpty || problem != nil {
                SectionLabel(Copy.Project.running)
                    .padding(.bottom, 6)
                if let problem { WorkProblem(text: problem) }
                ForEach(Array(programs.enumerated()), id: \.element.id) { index, program in
                    programRow(program, hasRule: index > 0)
                }
                Rule()
            }

            if !webPages.isEmpty {
                SectionLabel(Copy.Project.webPages)
                    .padding(.top, programs.isEmpty ? 0 : 16)
                    .padding(.bottom, 6)
                ForEach(Array(webPages.enumerated()), id: \.element.name) { index, page in
                    webPageRow(name: page.name, url: page.url, hasRule: index > 0)
                }
                Rule()
            }
        }
    }

    private func programRow(_ program: ProjectProgram, hasRule: Bool) -> some View {
        let isStopping = work.stoppingProgramIDs.contains(program.id)
        let needsForceStop = work.forceStopProgramIDs.contains(program.id)
        let portLinks = onOpenURL == nil ? [] : ProjectGraph.portLinks(for: program.ports)
        let stackActions = typeSize.isAccessibilitySize || portLinks.count > 1

        let portsText: String?
        if program.ports.count == 1 {
            portsText = Copy.Project.port(program.ports[0])
        } else if program.ports.count > 1 {
            portsText = Copy.Project.ports(program.ports.map(String.init).joined(separator: ", "))
        } else {
            portsText = nil
        }
        let age = program.seconds > 0 ? DurationFormatter.short(seconds: Double(program.seconds)) : nil
        let meta = [program.repoID, portsText, Copy.Project.pid(program.pid), age].compactMap { $0 }.joined(separator: ", ")

        return VStack(alignment: .leading, spacing: 0) {
            if stackActions {
                WorkLine(title: program.name, note: meta, isStrong: true, hasRule: false)
            } else {
                HStack(alignment: .center, spacing: 12) {
                    WorkLine(title: program.name, note: meta, isStrong: true, hasRule: false)
                    HStack(spacing: 12) {
                        programActionButtons(
                            program,
                            portLinks: portLinks,
                            isStopping: isStopping,
                            needsForceStop: needsForceStop
                        )
                    }
                }
            }
            if !program.command.isEmpty {
                Text(verbatim: program.command)
                    .type(Sized.mono)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, !stackActions && program.note == nil && work.programNotices[program.id] == nil ? 8 : 2)
            }
            if stackActions {
                Flow(spacing: 12, lineSpacing: 0) {
                    programActionButtons(
                        program,
                        portLinks: portLinks,
                        isStopping: isStopping,
                        needsForceStop: needsForceStop
                    )
                }
                .padding(.bottom, program.note == nil && work.programNotices[program.id] == nil ? 8 : 2)
            }
            if let note = program.note, !note.isEmpty {
                Text(verbatim: note)
                    .type(Sized.note)
                    .foregroundStyle((program.runsAway || program.isLeftOver) ? HG.bad : HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, work.programNotices[program.id] == nil ? 8 : 2)
            }
            if let notice = work.programNotices[program.id], !notice.isEmpty {
                Text(verbatim: notice)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 8)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    @ViewBuilder
    private func programActionButtons(
        _ program: ProjectProgram,
        portLinks: [ProjectGraph.PortLink],
        isStopping: Bool,
        needsForceStop: Bool
    ) -> some View {
        if let onOpenURL {
            if portLinks.count == 1 {
                Button(Copy.Project.openInBrowser, .outside) { onOpenURL(portLinks[0].url) }
                    .plainButton()
                    .fixedSize()
            } else {
                ForEach(portLinks) { link in
                    Button(Copy.Project.openPort(link.port), .outside) { onOpenURL(link.url) }
                        .plainButton()
                        .fixedSize()
                }
            }
        }
        Button(isStopping ? Copy.Project.stopping : (needsForceStop ? Copy.Project.forceStop : Copy.Row.stop), .stop) {
            Task { await work.stopProgram(program, force: needsForceStop) }
        }
        .plainButton(needsForceStop ? HG.bad : HG.muted)
        .disabled(isStopping || isReadOnly)
        .fixedSize()
    }

    private func webPageRow(name: String, url: URL, hasRule: Bool) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 0) {
                    WorkLine(title: name, hasRule: false)
                    Button(Copy.Project.openInBrowser, .outside) { onOpenURL?(url) }
                        .plainButton()
                        .fixedSize()
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    WorkLine(title: name, hasRule: false)
                    Button(Copy.Project.openInBrowser, .outside) { onOpenURL?(url) }
                        .plainButton()
                        .fixedSize()
                }
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    // MARK: - Checks

    private func checksSection(_ picture: ProjectPicture) -> some View {
        let chosen = picture.checks.filter(\.isChosen)
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Checks.name)
                .padding(.bottom, 6)

            if picture.checks.isEmpty {
                Text(Copy.Checks.nothingNote(picture.name))
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 8)
                ownCommandField
                    .padding(.vertical, 8)
                let typed = customCheckCommand.asCommand
                WorkButtons {} main: {
                    Button(work.isSavingChecks ? Copy.Project.saving : Copy.Project.saveChecks) {
                        Task {
                            await work.chooseChecks([.own(typed)])
                            if work.problem == nil {
                                customCheckCommand = ""
                            }
                        }
                    }
                    .mainButton(isFilled: false)
                    .disabled(work.isSavingChecks || isReadOnly || typed.isEmpty)
                }
                .padding(.vertical, 8)
            } else if isChoosingChecks {
                checksPicker(picture, existingCount: chosen.count)
            } else {
                if chosen.isEmpty {
                    Text(Copy.Checks.choose)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.vertical, 8)
                } else {
                    ForEach(Array(chosen.enumerated()), id: \.element.id) { index, check in
                        let time = check.result?.seconds.map { DurationFormatter.short(seconds: $0) }
                        let parts = [check.outcome, check.outcome == nil ? nil : time].compactMap { $0 }
                        let trailing = parts.isEmpty ? nil : parts.joined(separator: ", ")
                        if typeSize.isAccessibilitySize, let trailing {
                            VStack(alignment: .leading, spacing: 2) {
                                WorkLine(
                                    mark: check.mark,
                                    title: check.name,
                                    note: check.words,
                                    isNoteCode: true,
                                    isStrong: true,
                                    hasRule: false
                                )
                                Text(trailing)
                                    .type(Sized.note)
                                    .foregroundStyle(HG.muted)
                                    .padding(.leading, WorkLine.indent)
                                    .padding(.bottom, 8)
                            }
                            .overlay(alignment: .top) { if index > 0 { Rule() } }
                            .accessibilityElement(children: .combine)
                        } else {
                            WorkLine(
                                mark: check.mark,
                                title: check.name,
                                note: check.words,
                                isNoteCode: true,
                                trailing: trailing,
                                isStrong: true,
                                hasRule: index > 0
                            )
                        }
                    }
                }

                Toggle(isOn: Binding(
                    get: { picture.checksByItself },
                    set: { isOn in Task { await work.setChecksByItself(isOn) } }
                )) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(Copy.Checks.byItself).type(Sized.row).foregroundStyle(HG.ink)
                        Text(picture.checksByItself ? Copy.Checks.byItselfOn : Copy.Checks.byItselfOff)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
                .switchLook()
                .disabled(work.isSavingChecksByItself || isReadOnly)
                .padding(.vertical, 8)
                .overlay(alignment: .top) { Rule() }

                Button(Copy.Checks.chooseOthers(max(0, picture.checks.count - chosen.count))) {
                    tickedChecks = Set(chosen.map(\.id))
                    customCheckCommand = ""
                    isChoosingChecks = true
                }
                .plainButton()
                .disabled(isReadOnly)
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
            }
            Rule()
        }
    }

    private func checksPicker(_ picture: ProjectPicture, existingCount: Int) -> some View {
        let typed = customCheckCommand.asCommand
        let hasSelection = !tickedChecks.isEmpty || !typed.isEmpty
        let canSave = hasSelection || existingCount > 0
        let saveTitle = hasSelection || existingCount == 0 ? Copy.Project.saveChecks : Copy.Checks.useNone

        return VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(picture.checks.enumerated()), id: \.element.id) { index, check in
                Toggle(isOn: Binding(
                    get: { tickedChecks.contains(check.id) },
                    set: { isOn in
                        if isOn { tickedChecks.insert(check.id) } else { tickedChecks.remove(check.id) }
                    }
                )) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(check.name).type(Sized.strong).foregroundStyle(HG.ink)
                        Text(verbatim: check.words).type(Sized.mono).foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
                .switchLook()
                .disabled(work.isSavingChecks || isReadOnly)
                .padding(.vertical, 8)
                .overlay(alignment: .top) { if index > 0 { Rule() } }
            }

            ownCommandField
                .padding(.vertical, 12)
                .overlay(alignment: .top) { if !picture.checks.isEmpty { Rule() } }

            WorkButtons {
                Button(Copy.Checks.cancel) {
                    isChoosingChecks = false
                    customCheckCommand = ""
                }
                .disabled(work.isSavingChecks)
            } main: {
                Button(work.isSavingChecks ? Copy.Project.saving : saveTitle) {
                    let known = picture.checks.map(\.id).filter { tickedChecks.contains($0) }.map(ChosenCheck.known)
                    let selected = known + (typed.isEmpty ? [] : [.own(typed)])
                    Task {
                        await work.chooseChecks(selected)
                        if work.problem == nil {
                            isChoosingChecks = false
                            customCheckCommand = ""
                        }
                    }
                }
                .mainButton(isFilled: false)
                .disabled(work.isSavingChecks || isReadOnly || !canSave)
            }
            .padding(.vertical, 12)
        }
    }

    private var ownCommandField: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(Copy.Checks.own)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
            TextField(Copy.Checks.own, text: $customCheckCommand, prompt: Text(verbatim: "make test").foregroundStyle(HG.dim), axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(1...4)
                .type(Sized.mono)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                #if os(iOS)
                .textInputAutocapitalization(.never)
                .keyboardType(.asciiCapable)
                #endif
                .padding(.horizontal, 12)
                .padding(.vertical, Sized.fieldPadding)
                .codeSurface()
        }
    }

    // MARK: - Checkpoints

    private func copyFolders(_ names: [String]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Button(Copy.Screen.extraFolders) {
                folderNames = names.joined(separator: "\n")
                editingFolders.toggle()
            }
            .plainButton()
            .disabled(isReadOnly || work.isSavingFolders)
            if editingFolders {
                Text(Copy.Screen.extraFolderHint)
                    .type(Sized.note).foregroundStyle(HG.muted)
                TextField(Copy.Screen.ignoredFolders, text: $folderNames, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...5)
                    .autocorrectionDisabled()
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    #endif
                    .padding(12)
                    .codeSurface()
                    .disabled(isReadOnly || work.isSavingFolders)
                WorkButtons {
                    Button(Copy.Git.notNow) { editingFolders = false }
                } main: {
                    Button(Copy.Project.save) {
                        let folders = CheckpointSelection(folderNames).names
                        Task {
                            if await work.chooseFolders(folders) { editingFolders = false }
                        }
                    }
                    .mainButton(isFilled: false)
                }
                .disabled(isReadOnly || work.isSavingFolders)
            } else if !names.isEmpty {
                Text(verbatim: names.joined(separator: ", ")).type(Sized.note).foregroundStyle(HG.muted)
            }
        }
    }

    private var checkpointsSection: some View {
        let saveButton = Button(Copy.Project.saveCheckpoint) {
            isSavingCheckpointFormOpen.toggle()
            ignoredNames = work.picture?.checkpointIgnored?.joined(separator: "\n") ?? ""
            if !isSavingCheckpointFormOpen { checkpointLabel = "" }
        }
        .plainButton()
        .disabled(work.isSavingCheckpoint || isReadOnly)
        .fixedSize()

        return VStack(alignment: .leading, spacing: 0) {
            Group {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 0) {
                        SectionLabel(Copy.Project.checkpoints)
                        saveButton
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        SectionLabel(Copy.Project.checkpoints)
                        saveButton
                    }
                }
            }
            .padding(.bottom, 6)

            if let names = work.picture?.copyFolders {
                copyFolders(names)
                    .padding(.vertical, 10)
            }

            if isSavingCheckpointFormOpen {
                VStack(alignment: .leading, spacing: 10) {
                    TextField(Copy.Project.checkpointLabel, text: $checkpointLabel)
                        .textFieldStyle(.plain)
                        .type(Sized.row)
                        .foregroundStyle(HG.ink)
                        .padding(.horizontal, 12)
                        .padding(.vertical, Sized.fieldPadding)
                        .codeSurface()
                    if work.picture?.checkpointIgnored != nil {
                        Text(Copy.Project.ignoredHint).type(Sized.note).foregroundStyle(HG.muted)
                        TextField(Copy.Project.ignoredFiles, text: $ignoredNames, axis: .vertical)
                            .textFieldStyle(.plain)
                            .lineLimit(1...5)
                            .autocorrectionDisabled()
                            .padding(12)
                            .codeSurface()
                    }
                    WorkButtons {
                        Button(Copy.Git.notNow) {
                            isSavingCheckpointFormOpen = false
                            checkpointLabel = ""
                        }
                        .disabled(work.isSavingCheckpoint)
                    } main: {
                        Button(work.isSavingCheckpoint ? Copy.Project.saving : Copy.Project.save) {
                            let label = checkpointLabel
                            let ignored = work.picture?.checkpointIgnored.map { _ in CheckpointSelection(ignoredNames).names }
                            Task {
                                if await work.saveCheckpoint(label: label, ignored: ignored) != nil {
                                    checkpointLabel = ""
                                    isSavingCheckpointFormOpen = false
                                }
                            }
                        }
                        .mainButton(isFilled: false)
                        .disabled(work.isSavingCheckpoint || isReadOnly)
                    }
                }
                .padding(.vertical, 10)
            }

            if let checkpointProblem = work.checkpointProblem, !checkpointProblem.isEmpty {
                WorkProblem(text: checkpointProblem)
                    .padding(.vertical, 8)
            }

            if work.checkpoints.isEmpty {
                Text(Copy.Project.noCheckpoints)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 8)
            } else {
                ForEach(Array(work.checkpoints.enumerated()), id: \.element.id) { index, checkpoint in
                    let summary = checkpoint.branch.isEmpty
                        ? CountWords.files(checkpoint.files)
                        : "\(checkpoint.branch), \(CountWords.files(checkpoint.files))"
                    let time = TimestampFormatter.short(checkpoint.at)
                    let trailing = time.isEmpty ? nil : time
                    Button { onOpenCheckpoint(checkpoint) } label: {
                        if typeSize.isAccessibilitySize, let trailing {
                            VStack(alignment: .leading, spacing: 2) {
                                WorkLine(
                                    title: checkpoint.title,
                                    note: summary,
                                    hasRule: false
                                )
                                Text(trailing)
                                    .type(Sized.note)
                                    .foregroundStyle(HG.muted)
                                    .padding(.bottom, 8)
                            }
                            .overlay(alignment: .top) { if index > 0 { Rule() } }
                            .accessibilityElement(children: .combine)
                        } else {
                            WorkLine(
                                title: checkpoint.title,
                                note: summary,
                                trailing: trailing,
                                hasRule: index > 0
                            )
                        }
                    }
                    .buttonStyle(.row)
                }
            }
            Rule()
        }
    }

    // MARK: - Preferences

    private func preferencesSection(_ picture: ProjectPicture, showsLandingPreference: Bool) -> some View {
        let branch = picture.target ?? "main"
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Project.preferences)
                .padding(.bottom, 6)

            if showsLandingPreference {
                ChoiceRow(
                    title: Copy.Project.landsByMerge(branch),
                    isOn: picture.landsBy == .merge,
                    hasRule: false
                ) {
                    guard picture.landsBy != .merge else { return }
                    Task { await work.setLandsBy(.merge) }
                }
                .disabled(work.isSavingLandsBy || isReadOnly)

                ChoiceRow(
                    title: Copy.Project.landsByPR,
                    isOn: picture.landsBy == .pullRequest,
                    hasRule: true
                ) {
                    guard picture.landsBy != .pullRequest else { return }
                    Task { await work.setLandsBy(.pullRequest) }
                }
                .disabled(work.isSavingLandsBy || isReadOnly)
            }

            if !picture.alwaysAllowed.isEmpty {
                Text(Copy.Project.alwaysAllowed)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, showsLandingPreference ? 14 : 4)
                    .padding(.bottom, 4)
                    .overlay(alignment: .top) { if showsLandingPreference { Rule() } }
                ForEach(Array(picture.alwaysAllowed.enumerated()), id: \.offset) { index, command in
                    allowedCommandRow(command, picture: picture, hasRule: index > 0)
                }
            }
            Rule()
        }
    }

    private func allowedCommandRow(_ command: String, picture: ProjectPicture, hasRule: Bool) -> some View {
        let isRemoving = work.removingAllowedCommands.contains(command)
        let label = VStack(alignment: .leading, spacing: 4) {
            Text(verbatim: command)
                .type(Sized.mono)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Text(verbatim: picture.name)
                if let since = picture.allowedSince[command] {
                    Text(Date(timeIntervalSince1970: since), format: .dateTime.year().month().day().hour().minute())
                }
            }
            .type(Sized.note)
            .foregroundStyle(HG.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 8)
        .frame(minHeight: Sized.lineHeight, alignment: .leading)

        let removeButton = Button(isRemoving ? Copy.Project.removing : Copy.Project.removeAllowed) {
            Task { await work.removeAllowedCommand(command) }
        }
        .plainButton()
        .disabled(isRemoving || isReadOnly || !canRevokeCommands)
        .fixedSize()

        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 0) {
                    label
                    removeButton
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    label
                    removeButton
                }
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func retry() {
        if let onRetry {
            onRetry()
        } else {
            Task { await work.load() }
        }
    }
}

struct SessionRepositoryMenu: View {
    let client: APIClient?
    let path: String?
    @Binding var selection: SessionRepositories
    @State private var loaded: ProjectReposSnapshot?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let path, let loaded, loaded.path == path, loaded.repos.count > 1 {
                let repos = loaded.repos.filter(\.isWritableGit)
                let ids = repos.map(\.id)
                let chosen = selection.ids(in: path) ?? ids
                if !ids.isEmpty {
                    Menu {
                        ForEach(repos) { repo in
                            Toggle(repo.name, isOn: Binding(
                                get: { chosen.contains(repo.id) },
                                set: { _ in selection.toggle(repo.id, in: path, available: ids) }
                            ))
                            .disabled(chosen == [repo.id])
                        }
                    } label: {
                        Text(Copy.Multi.repositories(chosen.count))
                            .lineLimit(1)
                    }
                }
            }
            Color.clear.frame(width: 0, height: 0)
                .task(id: path) {
                    loaded = nil
                    guard let path, let client else { return }
                    let result = try? await client.fetchProjectRepos(path: path)
                    if !Task.isCancelled { loaded = result }
                }
        }
    }
}
