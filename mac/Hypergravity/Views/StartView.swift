import SwiftUI
import UniformTypeIdentifiers

/// The page of a window in which nothing is chosen: the black hole, one message box in the middle, and below it what
/// could be begun with. It is the same page for everybody and from the first start on. While nobody can work yet, the
/// one choice that helps stands in place of the starting points, and what is written waits.
struct StartView: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    @State private var starters: [FolderStarter] = []
    /// Words about branches and copies belong only to a folder that has Git.
    @State private var hasGit = false
    @State private var hasChosenMode = false
    @State private var importEntry = ImportEntryModel()
    @State private var dropped: DroppedThings?
    @State private var isOver = false
    /// 0 in the middle of the page, 1 where the box stands in a conversation.
    @State private var moved: CGFloat = 0
    private var voice: VoiceControlsModel { window.startVoice }

    private var folder: String { window.new.folder ?? app.startFolder }
    private var somebody: StartPage.Somebody {
        StartPage.somebody(window.new.worker ?? app.suggestedWorker, agents: app.agents, hasLoaded: hasLooked)
    }
    /// What was sent and is on its way.
    private var said: FirstWords? {
        window.isStarting ? FirstWords(window.new.text, pictures: window.new.pictures, audio: voice.state.attachedClip) : nil
    }
    private var hasLooked: Bool { app.hasSessions && app.hasOverview && app.modelsWork?.hasLoaded != false }
    private var notice: HelperNotice? { HelperNotice(app.supervisor.state) }

    #if HG_TESTING
    var bookBox = false
    #endif

    var body: some View {
        #if HG_TESTING
        if bookBox {
            VStack(spacing: 6) {
                localBox(folder: folder, start: window.cloudStart)
                CloudNotice(start: window.cloudStart)
            }
        } else { page }
        #else
        page
        #endif
    }

    private var page: some View {
        let folder = folder
        return VStack(spacing: 0) {
            TopBar(hasRule: false) {
                Spacer()
                if !(app.hasSessions && app.hasOverview), notice == nil { OpeningLine(step: .current(app)) }
            }
            StartLayout(moved: moved) {
                GeometryReader { if $0.size.width > 0 { hole(size: $0.size.width) } }
                    .opacity(window.isStarting ? 0 : 1)
                box(folder: folder)
                // The box stays where it is, also in a window too low for everything below it.
                ScrollView {
                    below(folder: folder)
                        .padding(.bottom, StartPlaces.bottom)
                        .frame(maxWidth: ConversationView.column)
                        .padding(.horizontal, StartPlaces.side)
                        .frame(maxWidth: .infinity)
                }
                .scrollBounceBehavior(.basedOnSize)
                .opacity(window.isStarting ? 0 : 1)
                .allowsHitTesting(!window.isStarting)
                .accessibilityHidden(window.isStarting)
            }
            .animation(reduceMotion ? nil : .smooth(duration: 0.24), value: grown)
            .background {
                if let said { HoleBehind(leaves: true, isRead: HoleBehind.coversMuch(said.message)) }
            }
            // Where it stands in the conversation too, so only the box moves.
            .background(alignment: .top) {
                if let said {
                    SentMessage(message: said.message, maxWidth: ConversationView.ownWidth)
                        .frame(maxWidth: ConversationView.column)
                        .padding(.horizontal, StartPlaces.side)
                        .padding(.top, 24)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .contentShape(Rectangle())
        .onDrop(of: [.fileURL, .image], isTargeted: $isOver) { providers in
            DroppedFiles.read(providers, then: take)
            return !providers.isEmpty
        }
        .onAppear { moved = window.isStarting && !reduceMotion ? 1 : 0 }
        .onChange(of: window.isStarting) { _, isStarting in
            withAnimation(.smooth(duration: 0.34)) { moved = isStarting && !reduceMotion ? 1 : 0 }
            if !isStarting, window.new.text.isEmpty { hasChosenMode = false }
        }
        .modifier(StartWatch(folder: folder, starters: $starters, hasGit: $hasGit, hasChosenMode: hasChosenMode, importEntry: importEntry,
                             isLookingForPlans: somebody == .nobody))
    }

    /// What makes the page below the box taller. In a low window the box then gives way, without a jump.
    private var grown: [String] {
        app.agents.compactMap { agent in agent.signIn.map { "\(agent.id) \($0.state)" } } + (window.queuedStart == nil ? [] : ["waits"])
    }

    // MARK: - Above the box

    @ViewBuilder
    private func hole(size: CGFloat) -> some View {
        if notice == nil {
            StartHole(size: size)
        } else {
            QuietHole(size: size * 0.6).frame(width: size, height: size)
        }
    }

    // MARK: - The box

    private func box(folder: String) -> some View {
        @Bindable var window = window
        let start = window.cloudStart
        return VStack(spacing: 6) {
            localBox(folder: folder, start: start)
            CloudNotice(start: start)
        }
        .modifier(CloudPresentation(start: start, client: app.client, folder: folder, text: $window.new.text) { session in
            app.cacheSession(session)
            app.refresh()
            window.show(session.id)
        })
    }

    private func localBox(folder: String, start: CloudStart) -> some View {
        @Bindable var window = window
        let download = window.selectedDownload(in: app)
        let worker = window.new.worker ?? app.suggestedWorker
        let project = WithoutProject.covers(folder) ? nil : folder
        let onlyAsks = WithoutProject.onlyAsks(folder, on: app.status)
        return MessageBox(
            prompt: Copy.FirstStart.prompt,
            text: said.inBox($window.new.text),
            pictures: said.inBox($window.new.pictures),
            folder: project,
            seesPictures: download != nil ? true : (worker?.seesPictures(models: app.chooserModels) ?? true),
            focusRequest: window.focusRequest,
            voice: voice,
            voiceSource: .project(path: folder, workspaceName: project.map(PathWords.name)),
            acceptsAudio: !start.chosen && download == nil && worker?.acceptsAudio(agents: app.agents, models: app.models) == true,
            showAudioModePicker: !start.chosen,
            dropped: dropped,
            isHeld: isOver,
            onFolder: { window.work(in: $0.path) },
            documents: app.takesDocuments,
            textOnly: start.chosen,
            helperLead: .init(worker: worker, effort: window.new.effort, mode: onlyAsks ? .ask : window.new.mode),
            coming: !start.chosen && download == nil ? ComingMessage(
                worker: worker, folder: folder, mode: onlyAsks ? .ask : window.new.mode,
                effort: window.new.effort, contextLength: window.new.contextLength,
                readyID: app.status?.startsAgentsEarly == true && !window.new.ownCopy && window.new.repositories.ids(in: folder) == nil ? window.readyID : nil,
                sandbox: window.new.sandbox, fast: window.new.isFast, autoApprove: window.new.approvesAll
            ) : nil,
            onSend: { window.send(now: false, app) }
        ) {
            if !start.chosen {
                ModeChoice(mode: onlyAsks ? .ask : window.new.mode, bypassModes: app.status?.bypassModes == true,
                           agent: worker?.modeAgent(in: app.agents), approvesFiles: $window.new.approvesAll, sandbox: $window.new.sandbox) { mode in
                    hasChosenMode = true
                    window.new.mode = mode
                }
                .disabled(onlyAsks)
                // While nobody can work, the page itself asks who.
                if worker != nil || app.hasPairedComputers {
                    WorkerChoice(
                        worker: worker, effort: $window.new.effort, context: $window.new.contextLength, isFast: $window.new.isFast,
                        takesDownloads: true
                    ) { window.new.worker = $0 }
                }
            }
            FolderChoice(folder: folder, hasGit: hasGit && !start.chosen,
                         ownCopy: start.chosen ? .constant(false) : $window.new.ownCopy,
                         repositories: $window.new.repositories) { window.work(in: $0) }
            CloudChip(start: start)
        } actions: {
            // One shape in one place. What the arrow does when nobody can work yet stands below the box.
            SendButton(
                label: start.chosen ? Copy.Cloud.action : startTitle(download), keys: AppCommand.send.keys, isFilled: start.chosen || somebody != .nobody && notice == nil,
                isForTonight: !start.chosen && WindowModel.isTonight(window.new.text)
            ) {
                window.send(now: false, app)
            }
            .contextMenu {
                if !start.chosen && app.night != nil {
                    Button(Copy.Night.queueForTonight, sign: .moon) { window.queueTonight(app) }
                }
            }
            .disabled(start.chosen ? !start.canSend(window.new.text) : !window.canSendFromStart(app: app) && !window.canWait(app))
            .disabled(!start.chosen && HelperSelection.needsTask(window.new.text))
        }
        .looksForKeys(in: window.new.text, window.keys)
        .disabled(window.isStarting || start.busy)
    }

    private func startTitle(_ download: ModelDownload?) -> String {
        if window.isStarting { return Copy.Screen.labelStarting }
        return download != nil || somebody == .nobody ? Copy.FirstStart.startWhenReady : Copy.Screen.labelStart
    }

    /// One folder is where to work. Anything else is something to look at.
    private func take(_ files: [URL], _ pictures: [Data]) {
        if files.count == 1, let folder = files.first, DroppedFiles.isFolder(folder) {
            window.work(in: folder.path)
        } else {
            dropped = DroppedThings(files: files, pictures: pictures)
        }
        window.focus()
    }

    // MARK: - Below the box

    private func below(folder: String) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            said(folder: folder)
            if let notice {
                NoticeView(notice: notice)
            } else if somebody == .nobody {
                WaysToStart(
                    plans: StartPage.plans(app.agents), nearest: nearest, client: app.client,
                    signIn: { await app.signIn(to: $0) },
                    stop: { await app.stopSigningIn(to: $0) },
                    lookAgain: { await app.lookForAgents() }
                ) { freeModel }
                    .padding(.horizontal, 16)
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    if app.preferences.hasSlingshot { SlingshotButton(keys: app.preferences.slingshotKey.text) }
                    toBeginWith(folder: folder)
                    ReachHint().padding(.horizontal, 12).padding(.top, 6)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.18), value: somebody == .nobody)
    }

    private var nearest: StartPage.Nearest? {
        StartPage.nearest(
            StartPage.plans(app.agents), canGetModel: FreeModel.isOffered(app.modelsWork, error: app.suggestedModelsError),
            isGettingModel: FreeModel.isComing(app.modelsWork)
        )
    }

    @ViewBuilder
    private var freeModel: some View {
        if let work = app.modelsWork {
            FreeModel(
                work: work, error: app.suggestedModelsError, isFilled: nearest == .model,
                more: { window.showMac(.getModel) },
                open: { window.showMac(.model($0.id)) },
                get: { repo, variant in
                    guard let begun = await app.downloadModel(repo: repo, variant: variant) else { return }
                    window.lastSelectedDownloadName = begun.displayName
                    if window.queuedStart == nil { window.new.worker = Worker(modelID: "download:\(begun.id)") }
                },
                run: { await app.performModelOffer($0) },
                openPage: { Outside.open($0) },
                openSetting: { Outside.openPrivacyFilesAndFolders() }
            )
        }
    }

    /// What has to be known about what stands in the box, right below it.
    @ViewBuilder
    private func said(folder: String) -> some View {
        @Bindable var window = window
        if let source = window.preparedSource {
            HStack(spacing: 12) {
                Text(source).type(.macRow).foregroundStyle(HG.muted)
                Button(GlanceCopy.linkClear) {
                    window.cancelQueuedStart()
                    window.new.text = ""
                    window.preparedSource = nil
                }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
            }
            .padding(.horizontal, 16)
        }
        if let problem = app.problem {
            ProblemLine(text: problem) { app.problem = nil }.padding(.horizontal, 16)
        } else if let news = app.news {
            ProblemLine(text: news, isProblem: false) { app.news = nil }.padding(.horizontal, 16)
        }
        if let queued = window.queuedStart {
            let row = app.modelsWork?.rows.first { $0.downloadID == queued.downloadID }?.id ?? "download:\(queued.downloadID)"
            QueuedStartBanner(
                queued: queued,
                problem: queued.waitsForAnybody ? nil : app.modelsWork?.problem(for: row),
                onResume: { Task { await app.performModelOffer(.resumeDownload(id: queued.downloadID, rowID: row)) } },
                onCancel: { window.cancelQueuedStart() },
                onDismissProblem: { app.modelsWork?.dismissProblem(for: row) }
            )
            .padding(.horizontal, 12)
        }
        if let files = app.files {
            KeyNotice(text: $window.new.text, keys: window.keys, env: files.env(.project(folder))) { window.send(now: false, app) }
                .padding(.horizontal, 16)
        }
        if (window.new.worker ?? app.suggestedWorker)?.isLocal ?? true, app.usesLMStudio, app.hasOverview {
            ModelNotice().padding(.horizontal, 12)
        }
    }

    @ViewBuilder
    private func toBeginWith(folder: String) -> some View {
        let points = StartPage.points(in: folder, starters: starters, sessions: app.sessions)
        let words = PastedDraft(window.new.text).prompt
        if !points.isEmpty { StartPoints(points: points, text: words, begin: begin) }
        // Other folders are behind the name of this one in the box.
        if importEntry.showsLink { importLink.modifier(StepsBack(isBack: !StartPage.mayFill(words, with: points))) }
    }

    private func begin(_ point: StartPage.Point) {
        switch point.does {
        case let .write(words):
            window.new.text = PastedDraft(window.new.text).saying(words)
            window.focus()
        case let .writeInFolder(words):
            FolderPanel.choose { chosen in
                window.work(in: chosen)
                window.new.text = PastedDraft(window.new.text).saying(words)
                window.focus()
            }
        case let .open(session):
            window.show(session)
        }
    }

    /// What has been said elsewhere.
    private var importLink: some View {
        Button { window.openImports() } label: {
            Text([Copy.MovingIn.importLink, importEntry.countText].compactMap { $0 }.joined(separator: " "))
        }
        .buttonStyle(.macQuiet(HG.dim, .macRow, height: 30))
        .padding(.horizontal, 16)
    }
}

/// The other way to give a task: an agent does it on this Mac's screen.
private struct SlingshotButton: View {
    let keys: String

    var body: some View {
        Button { Desk.shared.onSlingshot() } label: {
            HStack(spacing: 8) {
                IconView(.sling, size: Sized.iconSmall, color: HG.accentText)
                Text(Copy.Slingshot.name).foregroundStyle(HG.ink)
                Text(Copy.Slingshot.title).type(.macNote).foregroundStyle(HG.muted)
                Text(verbatim: keys).type(.macNote).foregroundStyle(HG.dim)
            }
        }
        .buttonStyle(.macPill(isFilled: false))
        .padding(.horizontal, 12)
        .padding(.bottom, 8)
    }
}

/// What could be begun with, a few rows under a heading that says what they are. A click fills the box and starts nothing, and they step back once somebody writes.
struct StartPoints: View {
    let points: [StartPage.Point]
    let text: String
    let begin: (StartPage.Point) -> Void

    var body: some View {
        if let offer = StartPage.Offer(points) {
            VStack(alignment: .leading, spacing: 0) {
                Text(offer.title)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 4)
                    .accessibilityAddTraits(.isHeader)
                ForEach(offer.points) { point in
                    StartRow(point: point) { begin(point) }
                }
            }
            .modifier(StepsBack(isBack: !StartPage.mayFill(text, with: points)))
        }
    }
}

/// One thing to begin with. Under the pointer it lies on a quiet ground, as a row of the list does.
private struct StartRow: View {
    let point: StartPage.Point
    let action: () -> Void
    @State private var isOver = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                IconView(point.icon, size: Sized.iconSmall, color: isOver ? HG.muted : HG.dim)
                Text(verbatim: point.label)
                    .type(.macRow)
                    .foregroundStyle(isOver ? HG.ink : HG.muted)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                if let note = point.note, !note.isEmpty {
                    Text(verbatim: note).type(.macNote).foregroundStyle(HG.dim).lineLimit(1)
                }
                Spacer(minLength: 0)
                if case .open = point.does { Chevron(width: 5, lineWidth: 1.4).foregroundStyle(HG.dim) }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 7)
            .frame(minHeight: 36)
            .background { RoundedRectangle(cornerRadius: 9).fill(isOver ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .onHover { isOver = $0 }
        .accessibilityElement(children: .combine)
    }
}

/// It opens once when the page appears, and can be turned.
private struct StartHole: View {
    let size: CGFloat
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var opened = false

    private var isStill: Bool {
        #if HG_TESTING
        if BlackHoleView.bookPicture != nil { return true }
        #endif
        return reduceMotion
    }

    var body: some View {
        BlackHoleView(state: .opening, size: size, framing: .open, touch: .turnAndRipple, hasSky: true)
            .accessibilityHidden(true)
            .leavesFromHere()
            .scaleEffect(opened || isStill ? 1 : 0.86)
            .onAppear {
                guard !isStill else { return }
                withAnimation(.easeOut(duration: 1.1)) { opened = true }
            }
    }
}

// MARK: - Places

/// Where the hole, the box and what is below it stand.
struct StartPlaces: Equatable {
    /// A box with one line. A longer text grows downwards, so the line that is being written stays where it is.
    static let oneLine: CGFloat = 104
    static let gap: CGFloat = 14
    /// As in a conversation.
    static let bottom: CGFloat = 24
    static let side: CGFloat = 24
    static let top: CGFloat = 16
    static let aboveBox: CGFloat = 26
    static let holes: ClosedRange<CGFloat> = 64...260

    let room: CGFloat
    let box: CGFloat
    /// 0 where there is no room for one.
    let hole: CGFloat
    /// What is left for the rest. Only in a very low window that is less than it needs, and then it scrolls.
    let below: CGFloat

    init(room: CGFloat, box boxHeight: CGFloat, below wanted: CGFloat) {
        // A little above the middle, where the eye takes the middle to be.
        let wished = min((room * 0.46 - Self.oneLine / 2).rounded(), room - boxHeight - Self.gap - wanted)
        let space = wished - Self.aboveBox - 8
        self.room = room
        hole = space < Self.holes.lowerBound ? 0 : min(space, Self.holes.upperBound)
        box = max(wished, Self.top)
        below = max(0, min(wanted, room - box - boxHeight - Self.gap))
    }

    /// The box on its way to the bottom.
    func box(moved: CGFloat, height boxHeight: CGFloat) -> CGFloat {
        box + (max(box, room - Self.bottom - boxHeight) - box) * moved
    }
}

struct StartLayout: Layout {
    var moved: CGFloat

    var animatableData: CGFloat {
        get { moved }
        set { moved = newValue }
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        proposal.replacingUnspecifiedDimensions(by: CGSize(width: 768, height: 640))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let column = ProposedViewSize(width: max(0, min(ConversationView.column, bounds.width - 2 * StartPlaces.side)), height: nil)
        let boxHeight = subviews[1].sizeThatFits(column).height
        let below = subviews[2].sizeThatFits(ProposedViewSize(width: bounds.width, height: nil)).height
        let places = StartPlaces(room: bounds.height, box: boxHeight, below: below)
        let top = places.box(moved: moved, height: boxHeight)
        subviews[0].place(
            at: CGPoint(x: bounds.midX, y: bounds.minY + top - StartPlaces.aboveBox), anchor: .bottom,
            proposal: ProposedViewSize(width: places.hole, height: places.hole)
        )
        subviews[1].place(at: CGPoint(x: bounds.midX, y: bounds.minY + top), anchor: .top, proposal: column)
        subviews[2].place(
            at: CGPoint(x: bounds.minX, y: bounds.minY + top + boxHeight + StartPlaces.gap),
            proposal: ProposedViewSize(width: bounds.width, height: places.below)
        )
    }
}

// MARK: - Listening

/// What the page loads and follows while it is open.
private struct StartWatch: ViewModifier {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let folder: String
    @Binding var starters: [FolderStarter]
    @Binding var hasGit: Bool
    let hasChosenMode: Bool
    let importEntry: ImportEntryModel
    /// The page asks for a plan or a model.
    let isLookingForPlans: Bool

    private var isUntouched: Bool { window.queuedStart == nil && window.new.text.isEmpty && window.new.pictures.isEmpty }

    func body(content: Content) -> some View {
        content
            .background {
                if scenePhase == .active, let work = app.modelsWork {
                    StartModelsWatcher(work: work) { fresh in
                        window.advanceQueuedStart(app, downloads: fresh, hasLoadedDownloads: true)
                        syncDownload(fresh, hasLoaded: true)
                    }
                    .id(ObjectIdentifier(work))
                }
            }
            .onAppear {
                pinFolder()
                if window.new.text.isEmpty { window.new.mode = app.startMode }
                window.startVoice.updateSystem(.live(client: app.client))
                window.startVoice.attachPlaybackListener()
                window.syncQueuedStartWatch(with: app.modelsWork)
                syncDownload()
                window.focus()
            }
            .onDisappear { window.startVoice.detach() }
            .onChange(of: app.hasSessions) { _, _ in pinFolder() }
            .onChange(of: app.startMode) { _, mode in if !hasChosenMode, isUntouched { window.new.mode = mode } }
            .onChange(of: app.connectionGeneration) { _, _ in window.startVoice.updateSystem(.live(client: app.client)) }
            .task(id: app.isConnected) { if app.isConnected { await app.loadSuggestedFolders() } }
            .task(id: app.isConnected) { if app.isConnected { await app.refreshBorrowedModels() } }
            .task(id: "\(folder)|\(app.isConnected)") { await loadStarters() }
            .modifier(WatchAgents(enabled: isLookingForPlans, evenBehind: app.agents.contains { $0.signIn != nil }))
            .task(id: "\(app.isConnected)|\(isLookingForPlans)|\(app.modelsWork?.hasLoaded == true)") {
                guard app.isConnected, isLookingForPlans, app.modelsWork?.hasLoaded == true else { return }
                await app.loadSuggestedModels()
            }
            .task(id: "\(app.isConnected)|\(app.isOldHelper)|\(app.connectionGeneration)|\(window.isImporting)") {
                guard app.isConnected, !app.isOldHelper else { return importEntry.reset() }
                guard !window.isImporting else { return }
                await importEntry.probe(
                    helper: app.client, isConnected: app.isConnected, isOldHelper: app.isOldHelper,
                    connectionGeneration: app.connectionGeneration
                )
            }
            .onChange(of: window.makeQueuedDraft(fallbackFolder: folder)) { _, _ in window.disarmQueuedStartIfNeeded(fallbackFolder: folder) }
            .onChange(of: window.new.worker) { _, _ in window.disarmQueuedStartIfNeeded(fallbackFolder: folder) }
            .onChange(of: app.modelsWork?.downloads) { _, _ in syncDownload() }
            .onChange(of: app.modelsWork?.cancelledDownloadIDs) { _, _ in syncDownload() }
            .onChange(of: app.modelsWork?.rows) { _, _ in syncDownload() }
    }

    /// Once it is known where the last one was begun, that stays, whatever else goes on in the meantime.
    private func pinFolder() {
        if window.new.folder == nil, app.hasSessions { window.new.folder = app.startFolder }
    }

    private func loadStarters() async {
        guard !WithoutProject.covers(folder) else { return (starters, hasGit) = ([], false) }
        let entry = app.suggestedFolders.first { $0.path == folder } ?? SuggestedFolder(path: folder, source: .recent)
        let found = await app.loadFolderStarters(for: entry)
        guard !Task.isCancelled else { return }
        (starters, hasGit) = (StartPage.starters(found), found.hasGit || entry.hasGit)
        if !hasGit { window.new.ownCopy = false }
    }

    /// A chosen model that is still on its way becomes itself when it is there, or is let go when it will not come.
    private func syncDownload(_ downloads: [ModelDownload]? = nil, hasLoaded: Bool? = nil) {
        guard window.queuedStart == nil, let work = app.modelsWork else { return }
        switch WindowModel.resolveSelectedDownloadWorker(
            worker: window.new.worker,
            downloads: downloads ?? work.downloads,
            cancelledDownloadIDs: work.cancelledDownloadIDs,
            models: work.rows,
            hasLoadedDownloads: hasLoaded ?? app.hasLoadedDownloads,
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

/// A message that waits starts by itself, wherever in the app the person is by then.
struct QueuedStartWatch: ViewModifier {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    func body(content: Content) -> some View {
        let waits = window.queuedStart != nil
        content
            .modifier(WatchAgents(enabled: window.queuedStart?.waitsForAnybody == true, evenBehind: true))
            .onChange(of: waits && app.isConnected ? app.suggestedWorker : nil) { _, _ in window.advanceQueuedStart(app) }
            .onChange(of: app.modelsWork?.downloads) { _, _ in window.advanceQueuedStart(app) }
            .onChange(of: app.modelsWork?.cancelledDownloadIDs) { _, _ in window.advanceQueuedStart(app) }
            .onChange(of: app.modelsWork?.rows) { _, _ in
                app.syncModelsFromWork()
                window.advanceQueuedStart(app)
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
            Button(Copy.StartPage.dontStart, action: onCancel)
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
            case .usePort: return Copy.StartPage.useAnother
            case .showSettings: return Copy.Screen.labelShowInFinder
            case .showLog: return Copy.Screen.labelShowLog
            }
        }
    }

    let title: String
    let text: String
    let actions: [Action]
    /// For whoever wants to know exactly.
    var small: String?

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
        case let .portTaken(port, free, devicesFollow):
            title = Copy.StartPage.connectionTaken
            text = free == nil ? Copy.StartPage.quitTheOther : Copy.StartPage.anotherConnection(devicesFollow: devicesFollow)
            actions = [free.map(Action.usePort), .tryAgain].compactMap { $0 }
            small = Copy.StartPage.ports("\(port)", free: free.map(String.init))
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
            if let small = notice.small {
                Text(small)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 4)
            }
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
