import SwiftUI

/// Nothing is chosen: the black hole, inline first-start setup when needed, starters, and one
/// message box that starts a session or queues it until a downloading model is ready.
struct StartView: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var starters: [FolderStarter] = FirstStartState.fallbackStarters(for: "").starters
    @State private var isLoadingStarters = false
    @State private var hasChosenMode = false
    @State private var importEntry = ImportEntryModel()
    private var voice: VoiceControlsModel { window.startVoice }

    var body: some View {
        @Bindable var window = window
        let selectedFolder = window.new.folder ?? app.suggestedFolder
        let selectedDownload = window.selectedDownload(in: app)
        let worker = window.new.worker ?? app.suggestedWorker
        let waiting = app.firstStartLayout == .loading
        let layout = waiting && app.returning ? FirstStartState.Layout.returning : app.firstStartLayout
        let notice = HelperNotice(app.supervisor.state)
        let canSend = window.canSendFromStart(app: app)

        VStack(spacing: 0) {
            TopBar(hasRule: false) {
                Spacer()
                if waiting, layout == .returning, notice == nil {
                    OpeningLine(step: .current(app))
                }
            }
            if let source = window.preparedSource {
                HStack {
                    Text(source).foregroundStyle(HG.muted)
                    Button(GlanceCopy.linkClear) {
                        window.cancelQueuedStart()
                        window.new.text = ""
                        window.preparedSource = nil
                    }.buttonStyle(.macQuiet(HG.accentText))
                }.padding(.horizontal, 24)
            }
            if let notice {
                GeometryReader { proxy in
                    let size = min(280, max(96, min(proxy.size.height, proxy.size.width)))
                    OpeningHole(size: size)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                NoticeView(notice: notice)
                    .frame(maxWidth: 720)
                    .padding(.horizontal, 24)
                    .padding(.bottom, 24)
            } else if layout == .loading {
                GeometryReader { proxy in
                    VStack(spacing: 8) {
                        OpeningHole(size: max(96, min(280, proxy.size.height - 100, proxy.size.width)))
                        OpeningLine(step: .current(app))
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: layout == .fullSetup ? 22 : 16) {
                        hole(for: layout)
                            .frame(maxWidth: .infinity)
                            .padding(.bottom, layout == .fullSetup ? 0 : 8)
                        if layout == .fullSetup {
                            whoSection(worker: worker)
                            whereSection(selectedFolder: selectedFolder)
                        }
                        if waiting || (selectedFolder != nil && !WithoutProject.covers(selectedFolder) && !starters.isEmpty) {
                            startersSection.disabled(waiting)
                        }
                        if importEntry.showsLink {
                            importLinkSection
                        }
                    }
                    .frame(maxWidth: 720, alignment: .leading)
                    .padding(.horizontal, 24)
                    .padding(.top, 4)
                    .padding(.bottom, 16)
                    .frame(maxWidth: .infinity)
                }
                .scrollBounceBehavior(.basedOnSize)

                footer(
                    selectedFolder: selectedFolder,
                    selectedDownload: selectedDownload,
                    worker: worker,
                    canSend: canSend && !waiting
                )
                .disabled(waiting)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background {
            if scenePhase == .active, let work = app.modelsWork {
                StartModelsWatcher(work: work) { fresh in
                    advanceQueuedStartIfPossible(downloads: fresh, hasLoadedDownloads: true)
                    syncSelectedDownloadWorker(downloads: fresh, hasLoadedDownloads: true)
                }
                .id(ObjectIdentifier(work))
            }
        }
        .onAppear {
            if window.new.folder == nil {
                window.new.folder = selectedFolder
                if selectedFolder == nil && window.new.text.isEmpty { window.selectDraft(nil) }
            }
            if window.new.text.isEmpty, !WithoutProject.onlyAsks(selectedFolder, on: app.status) { window.new.mode = app.startMode }
            voice.updateSystem(.live(client: app.client))
            voice.attachPlaybackListener()
            window.syncQueuedStartWatch(with: app.modelsWork)
            advanceQueuedStartIfPossible()
            syncSelectedDownloadWorker()
            window.focus()
        }
        .onChange(of: app.startMode) { _, mode in
            if !hasChosenMode, window.queuedStart == nil, window.new.text.isEmpty,
               window.new.pictures.isEmpty, !WithoutProject.onlyAsks(selectedFolder, on: app.status) {
                window.new.mode = mode
            }
        }
        .onChange(of: app.connectionGeneration) { _, _ in
            voice.updateSystem(.live(client: app.client))
        }
        .onDisappear {
            voice.detach()
        }
        .task(id: app.isConnected) {
            guard app.isConnected else { return }
            await app.loadSuggestedFolders()
        }
        .modifier(WatchAgents(enabled: layout == .fullSetup))
        .task(id: "\(app.isConnected)|\(layout == .fullSetup)|\(app.modelsWork?.hasLoaded == true)") {
            guard app.isConnected, layout == .fullSetup, app.modelsWork?.hasLoaded == true else { return }
            await app.loadSuggestedModels()
        }
        .task(id: "\(selectedFolder ?? "")|\(app.isConnected)") {
            if window.new.folder == nil, let selectedFolder { window.new.folder = selectedFolder }
            await loadStarters(for: selectedFolder)
        }
        .task(id: "\(app.isConnected)|\(app.isOldHelper)|\(app.connectionGeneration)|\(window.isImporting)") {
            guard app.isConnected, !app.isOldHelper else {
                importEntry.reset()
                return
            }
            guard !window.isImporting else { return }
            await importEntry.probe(
                helper: app.client,
                isConnected: app.isConnected,
                isOldHelper: app.isOldHelper,
                connectionGeneration: app.connectionGeneration
            )
        }
        .onChange(of: window.makeQueuedDraft(fallbackFolder: selectedFolder)) { _, _ in
            window.disarmQueuedStartIfNeeded(fallbackFolder: selectedFolder)
        }
        .onChange(of: window.new.worker) { _, _ in
            window.disarmQueuedStartIfNeeded(fallbackFolder: selectedFolder)
        }
        .onChange(of: app.modelsWork?.downloads) { _, _ in
            advanceQueuedStartIfPossible()
            syncSelectedDownloadWorker()
        }
        .onChange(of: app.modelsWork?.cancelledDownloadIDs) { _, _ in
            advanceQueuedStartIfPossible()
            syncSelectedDownloadWorker()
        }
        .onChange(of: app.modelsWork?.rows) { _, _ in
            app.syncModelsFromWork()
            advanceQueuedStartIfPossible()
            syncSelectedDownloadWorker()
        }
    }

    // MARK: - Top hole

    @ViewBuilder
    private func hole(for layout: FirstStartState.Layout) -> some View {
        let size: CGFloat = layout == .fullSetup ? 54 : 280
        if layout == .returning && app.firstStartLayout == .loading {
            OpeningHole(size: size)
        } else if app.isConnected || app.status != nil {
            BlackHoleView(state: .opening, size: size, framing: .open, touch: .turnAndRipple)
        } else {
            QuietHole(size: size * 0.6)
        }
    }

    // MARK: - Who

    private var primary: FirstStartState.Primary {
        .choose(agents: app.agents,
                hasWorker: (window.new.worker ?? app.suggestedWorker) != nil || window.selectedDownload(in: app) != nil,
                hasFolder: (window.new.folder ?? app.suggestedFolder) != nil)
    }

    private var canGetModel: Bool {
        !(app.modelsWork?.hasLoaded == true && app.modelsWork?.supportsLocalModels == false)
    }

    private var downloadingRows: [ModelInfo] {
        (app.modelsWork?.rows ?? []).filter { $0.state == .downloading }
    }

    private var eligibleModels: [ModelInfo] {
        (app.modelsWork?.rows ?? app.models).filter(FirstStartState.isEligibleLocalModel)
    }

    private var showsSuggestedModelRow: Bool {
        eligibleModels.isEmpty
            && downloadingRows.isEmpty
            && !(app.modelsWork?.settings?.runWith == .lmstudio && app.suggestedModelsError != nil)
    }

    @ViewBuilder
    private func whoSection(worker: Worker?) -> some View {
        let downloads = downloadingRows
        let readyModels = eligibleModels
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.FirstStart.whoHeading).padding(.bottom, 8)
            ForEach(app.agents) { agent in
                agentRow(agent, isSelected: isAgentSelected(agent, worker: worker))
            }
            ForEach(downloads) { model in
                downloadingRow(model)
            }
            ForEach(readyModels) { model in
                eligibleModelRow(model, isSelected: worker?.isLocal == true && worker?.modelID == model.id)
            }
            ForEach((app.modelsWork?.rows ?? app.models).filter { $0.state == .tooLarge }) { model in
                MacRowText(title: model.displayName, note: Copy.Models.fitTooLarge).padding(.leading, 26)
                    .padding(.vertical, 8).overlay(alignment: .top) { Rule() }
            }
            if showsSuggestedModelRow {
                suggestedModelRow
            }
            Rule()
        }
    }

    private func isAgentSelected(_ agent: AgentInfo, worker: Worker?) -> Bool {
        agent.state == .ready && worker?.isLocal == false && worker?.agentID == agent.id
    }

    @ViewBuilder
    private func agentRow(_ agent: AgentInfo, isSelected: Bool) -> some View {
        Group {
            if agent.state == .ready {
                Button {
                    window.new.worker = agent.worker
                } label: {
                    HStack(alignment: .top, spacing: 12) {
                        ChoiceMark(isOn: isSelected, size: 14).padding(.top, 3)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(agent.name)
                                .type(isSelected ? .macRowStrong : .macRow)
                                .foregroundStyle(HG.ink)
                            if let standing = agent.standing {
                                Text(standing)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                            }
                            ForEach(agent.usage, id: \.name) { usage in
                                Text(usage.words())
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                            }
                        }
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.vertical, 10)
                    .frame(minHeight: 46)
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
            } else if agent.state == .checking {
                HStack(alignment: .top, spacing: 12) {
                    ChoiceMark(isOn: false, size: 14).padding(.top, 3)
                    MacRowText(title: agent.name, note: Copy.Agents.checking)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 46)
            } else {
                HStack(alignment: .top, spacing: 12) {
                    ChoiceMark(isOn: false, size: 14).padding(.top, 3)
                    VStack(alignment: .leading, spacing: 6) {
                        if agent.needsSetupHeading { Text(agent.name).type(.macRow).foregroundStyle(HG.ink) }
                        AgentSetup(
                            agent: agent,
                            client: app.client,
                            isFilled: primary == .agent(agent.id),
                            signIn: { await app.signIn(to: agent.id) },
                            stop: { await app.stopSigningIn(to: agent.id) },
                            lookAgain: { await app.lookForAgents() }
                        )
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 10)
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    private func downloadID(for model: ModelInfo) -> String? {
        if let id = model.downloadID, !id.isEmpty { return id }
        guard model.id.hasPrefix("download:") else { return nil }
        let suffix = String(model.id.dropFirst("download:".count))
        return suffix.isEmpty ? nil : suffix
    }

    private func downloadingRow(_ model: ModelInfo) -> some View {
        let dlID = downloadID(for: model)
        let download = app.modelsWork?.download(for: model)
        let isSelectable = dlID != nil && download?.state != .failed && download?.state != .cancelled
        let isSelected = isSelectable
            && window.new.worker?.isLocal == true
            && dlID.map { window.new.worker?.modelID == "download:\($0)" } == true
        let offers = app.modelsWork?.offers(for: model) ?? []
        return HStack(alignment: .center, spacing: 12) {
            ChoiceMark(isOn: isSelected, size: 14)
            ModelListRow(
                model: model,
                download: download,
                offers: offers,
                disabledOffers: Set(offers.filter { app.modelsWork?.canRun($0) == false }),
                problem: app.modelsWork?.problem(for: model),
                hasRule: false,
                onOpen: {
                    if isSelectable, let dlID {
                        window.lastSelectedDownloadName = download?.displayName ?? model.displayName
                        window.new.worker = Worker(modelID: "download:\(dlID)")
                    }
                },
                onOffer: { offer in
                    Task { await app.performModelOffer(offer) }
                },
                onDismissProblem: {
                    app.modelsWork?.dismissProblem(for: model.id)
                }
            )
        }
        .overlay(alignment: .top) { Rule() }
    }

    private func eligibleModelRow(_ model: ModelInfo, isSelected: Bool) -> some View {
        MacChoiceRow(
            title: model.displayName,
            note: model.loaded ? Copy.Models.loaded : model.fitText,
            isOn: isSelected,
            trailing: model.sizeText
        ) {
            window.new.worker = Worker(modelID: model.id)
        }
    }

    @ViewBuilder
    private var suggestedModelRow: some View {
        let work = app.modelsWork
        let isWaiting = (work?.hasLoaded != true || work?.isLoadingSuggested == true)
            && (work?.suggested.isEmpty ?? true)
            && app.suggestedModelsError == nil
        Group {
            if isWaiting {
                HStack(alignment: .top, spacing: 12) {
                    ChoiceMark(isOn: false, size: 14).padding(.top, 3)
                    MacRowText(title: Copy.Models.looking)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 46)
            } else {
                let row = SuggestedModelRow.make(
                    offers: work?.suggested ?? [],
                    line: work?.suggestedLine,
                    error: app.suggestedModelsError,
                    device: .mac
                )
                switch row {
                case let .offer(_, name, subtitle, _, action):
                    let problem = offerProblem(for: action)
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .top, spacing: 12) {
                            ChoiceMark(isOn: false, size: 14).padding(.top, 3)
                            ViewThatFits(in: .horizontal) {
                                HStack(alignment: .center, spacing: 12) {
                                    MacRowText(title: name, note: subtitle, noteLines: nil)
                                    suggestedActions(action: action, modelName: name)
                                }
                                VStack(alignment: .leading, spacing: 8) {
                                    MacRowText(title: name, note: subtitle, noteLines: nil)
                                    suggestedActions(action: action, modelName: name)
                                }
                            }
                        }
                        if let problem, !problem.isEmpty {
                            ProblemLine(text: problem) { dismissOfferProblem(for: action) }
                                .padding(.leading, 26)
                        }
                    }
                    .padding(.vertical, 10)
                case let .unavailable(line):
                    HStack(alignment: .top, spacing: 12) {
                        ChoiceMark(isOn: false, size: 14).padding(.top, 3)
                        if typeSize.isAccessibilitySize {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(line)
                                    .type(.macRow)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                                if canGetModel { moreModelsButton }
                            }
                        } else {
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                Text(line)
                                    .type(.macRow)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                if canGetModel { moreModelsButton }
                            }
                        }
                    }
                    .padding(.vertical, 10)
                }
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func suggestedActions(action: OfferAction?, modelName: String) -> some View {
        HStack(spacing: 12) {
            if canGetModel { moreModelsButton }
            if let action {
                Button(action.title) { performOfferAction(action) }
                    .buttonStyle(.macPill(isFilled: primary == .model))
                    .disabled(isStartingOffer(action))
                    .fixedSize()
                    .accessibilityLabel(Copy.Phrase.modelAction("\(action.title)", "\(modelName)"))
            }
        }
        .fixedSize()
    }

    private var moreModelsButton: some View {
        Button(Copy.FirstStart.moreModels) { window.showMac(.getModel) }
            .buttonStyle(.macQuiet(HG.accentText))
            .fixedSize()
    }

    private func isStartingOffer(_ action: OfferAction) -> Bool {
        guard case let .get(repo, variant) = action, let work = app.modelsWork else { return false }
        return work.startingOffers.contains(ModelsWork.offerKey(repo: repo, variant: variant))
    }

    private func offerProblem(for action: OfferAction?) -> String? {
        guard case let .get(repo, variant) = action else { return nil }
        return app.modelsWork?.problem(forOffer: repo, variant: variant)
    }

    private func dismissOfferProblem(for action: OfferAction?) {
        guard case let .get(repo, variant) = action else { return }
        app.modelsWork?.dismissOfferProblem(for: repo, variant: variant)
    }

    private func performOfferAction(_ action: OfferAction) {
        switch action {
        case let .openPage(url):
            Outside.open(url)
        case let .get(repo, variant):
            Task {
                if let started = await app.downloadModel(repo: repo, variant: variant) {
                    window.lastSelectedDownloadName = started.displayName
                    window.new.worker = Worker(modelID: "download:\(started.id)")
                }
            }
        }
    }

    // MARK: - Where

    private func displayedFolders(selected: String?) -> [SuggestedFolder] {
        var list = FirstStartState.topFolders(app.suggestedFolders, limit: FirstStartState.visibleFolderCount)
        if let selected, !WithoutProject.covers(selected), !list.contains(where: { $0.path == selected }) {
            let entry = app.suggestedFolders.first { $0.path == selected }
                ?? SuggestedFolder(path: selected, source: .recent)
            list = [entry] + Array(list.prefix(FirstStartState.visibleFolderCount - 1))
        }
        return list
    }

    @ViewBuilder
    private func whereSection(selectedFolder: String?) -> some View {
        let folders = displayedFolders(selected: selectedFolder)
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.FirstStart.whereHeading).padding(.bottom, 8)
            if app.isLookingForFolders && folders.isEmpty {
                HStack(spacing: 12) {
                    ChoiceMark(isOn: false, size: 14)
                    Text(Copy.FirstStart.lookingForFolders)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 42)
                .overlay(alignment: .top) { Rule() }
            }
            if !app.isLookingForFolders && folders.isEmpty {
                Text(Copy.FirstStart.noRecentFolders).type(.macNote).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true).padding(.vertical, 8)
            }
            ForEach(folders) { entry in
                MacChoiceRow(
                    title: entry.name,
                    note: FirstStartState.folderSubtitle(for: entry),
                    isOn: entry.path == selectedFolder
                ) {
                    window.new.folder = entry.path
                }
            }
            let ask = {
                window.new.folder = WithoutProject.folder
                window.new.ownCopy = false
                if WithoutProject.onlyAsks(WithoutProject.folder, on: app.status) { window.new.mode = .ask }
            }
            if primary == .folder {
                HStack {
                    Button(Copy.Screen.withoutProject, action: ask).buttonStyle(.macPill())
                    Text(WithoutProject.note(on: app.status)).type(.macNote).foregroundStyle(HG.muted)
                }.padding(.vertical, 8)
            } else {
                MacChoiceRow(title: Copy.Screen.withoutProject, note: WithoutProject.note(on: app.status),
                             isOn: WithoutProject.covers(selectedFolder), action: ask)
            }
            MacChoiceRow(
                title: Copy.FirstStart.chooseFolder,
                note: PermissionHint.macFolders.text,
                isOn: false
            ) {
                FolderPanel.choose(from: WithoutProject.covers(selectedFolder) ? nil : selectedFolder) { chosen in
                    window.new.folder = chosen
                }
            }
            if app.isLookingForFolders && !folders.isEmpty {
                Text(Copy.FirstStart.lookingForFolders)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .padding(.vertical, 6)
            }
            Rule()
        }
    }

    // MARK: - Starters

    private var startersSection: some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.FirstStart.startersHeading).padding(.bottom, 4)
            ForEach(starters) { starter in
                Button {
                    window.new.text = starter.prompt
                    if !hasChosenMode { window.new.mode = starter.mode }
                    window.focus()
                } label: {
                    Text(starter.label)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 6)
                }
                .buttonStyle(.macQuiet(HG.muted, .macRow, height: 34))
                .overlay(alignment: .top) { Rule() }
            }
            Rule()
        }
        .opacity(isLoadingStarters ? 0.5 : 1)
    }

    private var importLinkSection: some View {
        Button {
            window.openImports()
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(Copy.MovingIn.importLink)
                if let count = importEntry.countText {
                    Text(verbatim: count)
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.dim)
                }
            }
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .buttonStyle(.macQuiet(HG.muted, .macRow, height: 34))
        .overlay(alignment: .top) {
            if starters.isEmpty { Rule() }
        }
        .overlay(alignment: .bottom) { Rule() }
    }

    // MARK: - Footer and MessageBox

    private func footer(
        selectedFolder: String?,
        selectedDownload: ModelDownload?,
        worker: Worker?,
        canSend: Bool
    ) -> some View {
        @Bindable var window = window
        let showsModelNotice = (worker?.isLocal ?? true)
            && app.usesLMStudio
            && (app.suggestedModelsError == nil || app.modelsWork?.settings?.runWith == .lmstudio)

        return VStack(alignment: .leading, spacing: 14) {
            ReachHint()
            if showsModelNotice && app.hasOverview { ModelNotice() }
            if let problem = app.problem {
                ProblemLine(text: problem) { app.problem = nil }
            } else if let news = app.news {
                ProblemLine(text: news, isProblem: false) { app.news = nil }
            }
            if let queued = window.queuedStart {
                let rowID = app.modelsWork?.rows.first { $0.downloadID == queued.downloadID }?.id
                    ?? "download:\(queued.downloadID)"
                QueuedStartBanner(
                    queued: queued,
                    problem: app.modelsWork?.problem(for: rowID),
                    onResume: {
                        Task { await app.performModelOffer(.resumeDownload(id: queued.downloadID, rowID: rowID)) }
                    },
                    onCancel: {
                        window.cancelQueuedStart()
                    },
                    onDismissProblem: {
                        app.modelsWork?.dismissProblem(for: rowID)
                    }
                )
            }
            if let selectedFolder, let files = app.files {
                KeyNotice(text: $window.new.text, keys: window.keys, env: files.env(.project(selectedFolder))) {
                    window.send(now: false, app)
                }
            }
            MessageBox(
                prompt: Copy.FirstStart.prompt,
                text: $window.new.text,
                pictures: $window.new.pictures,
                folder: selectedFolder,
                seesPictures: selectedDownload != nil ? true : (worker?.seesPictures(models: app.models) ?? true),
                focusRequest: window.focusRequest,
                voice: voice,
                voiceSource: .project(path: selectedFolder, workspaceName: WithoutProject.covers(selectedFolder) ? nil : selectedFolder.map(PathWords.name)),
                acceptsAudio: selectedDownload == nil && worker?.acceptsAudio(agents: app.agents, models: app.models) == true,
                onSend: { window.send(now: false, app) }
            ) {
                ModeChoice(mode: window.new.mode, bypassModes: app.status?.bypassModes == true,
                           agent: worker?.modeAgent(in: app.agents), approvesFiles: $window.new.approvesAll, sandbox: $window.new.sandbox) { mode in
                    hasChosenMode = true
                    window.new.mode = mode
                }
                .disabled(WithoutProject.onlyAsks(selectedFolder, on: app.status))
                WorkerChoice(
                    worker: worker, effort: $window.new.effort, context: $window.new.contextLength, isFast: $window.new.isFast,
                    takesDownloads: true
                ) { window.new.worker = $0 }
                FolderChoice(folder: selectedFolder, ownCopy: $window.new.ownCopy, repositories: $window.new.repositories) {
                    window.new.folder = $0
                    if WithoutProject.onlyAsks($0, on: app.status) { window.new.mode = .ask }
                }
            } actions: {
                Group {
                    if selectedDownload != nil, !window.isStarting {
                        // An arrow can't say that it waits for the download.
                        Button(Copy.FirstStart.startWhenReady) { window.send(now: false, app) }
                            .buttonStyle(.macPill(isFilled: primary == .start))
                    } else {
                        SendButton(label: window.isStarting ? Copy.Screen.labelStarting : Copy.Screen.labelStart,
                                   keys: AppCommand.send.keys, isFilled: primary == .start) { window.send(now: false, app) }
                    }
                }
                .contextMenu {
                    if app.night != nil {
                        Button(Copy.Night.queueForTonight) { window.queueTonight(app) }
                    }
                }
                .disabled(!canSend)
            }
        }
        .looksForKeys(in: window.new.text, window.keys)
        .frame(maxWidth: 720)
        .padding(.horizontal, 24)
        .padding(.bottom, 24)
        .onChange(of: window.isStarting) { wasStarting, isNowStarting in
            if wasStarting && !isNowStarting && window.new.text.isEmpty {
                hasChosenMode = false
            }
        }
    }

    // MARK: - Helpers

    private func loadStarters(for path: String?) async {
        guard let path, !path.isEmpty, !WithoutProject.covers(path) else {
            starters = FirstStartState.fallbackStarters(for: "").starters
            isLoadingStarters = false
            return
        }
        let entry = app.suggestedFolders.first { $0.path == path } ?? SuggestedFolder(path: path, source: .recent)
        isLoadingStarters = true
        let response = await app.loadFolderStarters(for: entry)
        guard !Task.isCancelled else { return }
        starters = response.starters
        isLoadingStarters = false
    }

    private func advanceQueuedStartIfPossible(
        downloads: [ModelDownload]? = nil,
        hasLoadedDownloads: Bool? = nil
    ) {
        guard let work = app.modelsWork else { return }
        window.advanceQueuedStart(
            downloads: downloads ?? work.downloads,
            cancelledDownloadIDs: work.cancelledDownloadIDs,
            models: work.rows,
            hasLoadedDownloads: hasLoadedDownloads ?? app.hasLoadedDownloads,
            hasLoadedModels: work.hasLoaded,
            app: app
        )
    }

    /// Promotes a selected downloading placeholder to the real model ID once it arrives as ready
    /// or clears it if the download was cancelled or vanished while no queued start is armed.
    private func syncSelectedDownloadWorker(
        downloads: [ModelDownload]? = nil,
        hasLoadedDownloads: Bool? = nil
    ) {
        guard window.queuedStart == nil, let work = app.modelsWork else { return }
        switch WindowModel.resolveSelectedDownloadWorker(
            worker: window.new.worker,
            downloads: downloads ?? work.downloads,
            cancelledDownloadIDs: work.cancelledDownloadIDs,
            models: work.rows,
            hasLoadedDownloads: hasLoadedDownloads ?? app.hasLoadedDownloads,
            fallbackName: window.lastSelectedDownloadName
        ) {
        case .keep:
            break
        case let .promote(worker):
            window.lastSelectedDownloadName = nil
            window.new.worker = worker
        case let .clear(reason):
            window.lastSelectedDownloadName = nil
            window.new.worker = nil
            app.problem = reason
        }
    }
}

/// Balances `watch()` and `leave()` for one `ModelsWork` lifetime while `StartView` is open.
private struct StartModelsWatcher: View {
    @Environment(AppModel.self) private var app
    let work: ModelsWork
    let onDownloadsLoaded: ([ModelDownload]) -> Void

    var body: some View {
        Color.clear
            .frame(width: 0, height: 0)
            .accessibilityHidden(true)
            .onAppear {
                work.watch()
            }
            .task(id: app.isConnected) {
                guard app.isConnected else { return }
                if let fresh = await app.fetchDownloadsForStart() {
                    onDownloadsLoaded(fresh)
                }
            }
            .onDisappear {
                work.leave()
            }
    }
}

private struct QueuedStartBanner: View {
    let queued: QueuedStart
    var problem: String?
    let onResume: () -> Void
    let onCancel: () -> Void
    var onDismissProblem: () -> Void = {}

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    statusText
                    controls
                }
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .center, spacing: 12) {
                        statusText
                        controls
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        statusText
                        controls
                    }
                }
            }
            if let problem, !problem.isEmpty {
                ProblemLine(text: problem, onClose: onDismissProblem)
            }
        }
        .padding(.horizontal, 4)
    }

    private var statusText: some View {
        Text(queued.statusLine)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var controls: some View {
        HStack(spacing: 10) {
            if queued.isPaused {
                Button(Copy.Models.resume, action: onResume)
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .fixedSize()
            }
            Button(Copy.Models.cancel, action: onCancel)
                .buttonStyle(.macQuiet(HG.muted, .macRow, height: 28))
                .fixedSize()
        }
        .fixedSize()
    }
}

// MARK: - The helper

/// The helper is not there, and why. In words, with what can be done about it.
struct HelperNotice: Equatable {
    enum Action: Equatable {
        case tryAgain, usePort(Int), showSettings, showLog

        var title: String {
            switch self {
            case .tryAgain: return Copy.Screen.labelTryAgain
            case let .usePort(port): return Copy.Screen.labelUsePort("\(port)")
            case .showSettings: return Copy.Screen.labelShowInFinder
            case .showLog: return Copy.Screen.labelShowLog
            }
        }
    }

    let title: String
    let text: String
    let actions: [Action]

    /// `nil` while everything is as it should be, or will be in a moment.
    init?(_ state: HelperSupervisor.State) {
        switch state {
        case .starting, .running, .stopped:
            return nil
        case let .restarting(count):
            // One stumble is over before anyone has read about it.
            guard count > 1 else { return nil }
            title = Copy.Screen.labelHypergravityKeepsStopping
            text = Copy.Screen.labelTheBackgroundServiceStoppedTimesAndRestarts("\(count)")
            actions = [.showLog]
        case let .portTaken(port, free):
            title = Copy.Screen.labelPortIsInUse("\(port)")
            text = free == nil
                ? Copy.Screen.labelAnotherProcessIsUsingThisPortStop
                : Copy.Screen.labelAnotherProcessIsUsingThisPortSwitching
            actions = [free.map(Action.usePort), .tryAgain].compactMap { $0 }
        case .damagedSettings:
            title = Copy.Screen.labelCanTReadSettingsFile
            text = Copy.Screen.labelTheFileWasnTChangedRestoreA
            actions = [.showSettings, .tryAgain]
        case let .failed(reason):
            title = Copy.Screen.labelHypergravityDidnTStart
            text = reason
            actions = [.tryAgain, .showLog]
        }
    }
}

struct NoticeView: View {
    @Environment(AppModel.self) private var app
    let notice: HelperNotice

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(notice.title).type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            Text(notice.text)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 10) {
                ForEach(Array(notice.actions.enumerated()), id: \.offset) { index, action in
                    Button(action.title) { perform(action) }.buttonStyle(.macPill(isFilled: index == 0))
                }
            }
            .padding(.top, 8)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(20)
        .raisedCard()
    }

    private func perform(_ action: HelperNotice.Action) {
        switch action {
        case .tryAgain: app.supervisor.start()
        case let .usePort(port): app.supervisor.start(newPort: port)
        case .showSettings: Outside.showInFinder(app.supervisor.files.settings.path)
        case .showLog: Outside.showInFinder(app.supervisor.files.log.path)
        }
    }
}

// MARK: - LM Studio

/// One line when there is nothing to run a model with, and the button that helps.
struct ModelNotice: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.isConnected, let words {
            HStack(spacing: 16) {
                Text(words.text)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if let button = words.button {
                    Button(app.isStartingLMStudio ? Copy.Screen.labelStarting : button) { act() }
                        .buttonStyle(.macPill(isFilled: false))
                        .disabled(app.isStartingLMStudio)
                }
            }
            .padding(.horizontal, 4)
        }
    }

    private var words: (text: String, button: String?)? {
        guard app.usesLMStudio else { return nil }
        switch app.modelServer {
        case .unknown, .noneLoaded, .ready: return nil
        case .notInstalled: return (Copy.Screen.labelLmStudioIsnTInstalledHypergravityUses, Copy.Screen.labelGetLmStudio)
        case .closed: return (Copy.Screen.labelLmStudioIsnTRunningHypergravityUses, Copy.Screen.labelStartLmStudio)
        case let .farAway(host): return (Copy.Screen.labelLmStudioOnIsnTRespondingCheck("\(host)"), nil)
        case .noModels: return (Copy.Screen.labelNoModelsOnThisMacYetDownload, Copy.Screen.labelOpenLmStudio)
        }
    }

    private func act() {
        if app.modelServer == .noModels {
            LMStudio.open()
        } else {
            Task { await app.startLMStudio() }
        }
    }
}
