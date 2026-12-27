import PhotosUI
import SwiftUI

/// Everything until the first message is sent: the box to write in, above it what could be begun with, and in it as chips
/// how freely, who and where. The home screen of a phone without sessions and a new session are this one view.
struct FirstMessage<More: View>: View {
    @ObservedObject var draft: NewSessionDraft
    let isOnTop: Bool
    /// On a page of its own the keyboard comes by itself.
    var typesAtOnce = true
    /// Beside the list the Mac already has its black hole.
    var hasHole = true
    /// What else the page has, below what could be begun with.
    @ViewBuilder let more: More

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var first: FirstMessages
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.openURL) private var openURL

    private enum Choice: Identifiable {
        case freely, who, folder
        var id: Self { self }
    }

    @State private var choice: Choice?
    /// The keyboard has been up. Before that the page does not show what would leave again at once.
    @State private var hasTyped = false
    /// Comes back to the text from a page that lay on top.
    @State private var wasTyping = false
    @State private var keys = KeyWatch()
    @State private var folders: [SuggestedFolder] = []
    @State private var starters: [FolderStarter] = []
    /// Copies and branches are only for a folder with Git.
    @State private var hasGit = false
    @State private var room: CGFloat = 0
    @State private var picksPictures = false
    @State private var picked: [PhotosPickerItem] = []
    @State private var adding: Task<Void, Never>?
    @State private var isAddingPictures = false
    @State private var picturesProblem: String?
    @FocusState private var isTyping: Bool

    private var isActive: Bool { isOnTop && scenePhase == .active }
    private var models: [ModelInfo] { appState.modelsWork?.rows ?? appState.models }
    private var folder: String { draft.folder ?? StartPage.folder(appState.sessions) }
    private var onlyAsks: Bool { WithoutProject.onlyAsks(folder, on: appState.serverStatus) }
    private var mode: AgentMode { onlyAsks ? .ask : draft.mode ?? appState.startMode }

    /// The chosen one as long as it can work.
    private var worker: Worker? {
        if let chosen = draft.worker {
            let canWork = chosen.isLocal
                ? models.contains { $0.id == chosen.modelID && $0.fitsInMemory }
                : appState.agents.contains { $0.id == chosen.agentID && $0.state == .ready }
            if canWork { return chosen }
        }
        return appState.suggestedWorker
    }

    private var somebody: StartPage.Somebody {
        let hasLooked = (appState.agentsUnsupported || !appState.agents.isEmpty) && (appState.modelsWork?.hasLoaded ?? appState.hasLoadedModels)
        return StartPage.somebody(worker, agents: appState.agents, hasLoaded: hasLooked)
    }

    private var message: QueuedStart.Draft {
        QueuedStart.Draft(
            folder: folder, mode: mode, text: draft.prompt, pictures: draft.pictures, ownCopy: hasGit && draft.ownCopy,
            repositories: draft.repositories, sandbox: draft.sandbox, effort: draft.effort, contextLength: draft.context,
            approvesAll: draft.approvesEverything, isFast: draft.isFast
        )
    }

    /// What was sent and is on its way.
    private var said: FirstWords? {
        first.isStarting ? FirstWords(draft.prompt, pictures: draft.pictures, audio: draft.voice.state.attachedClip) : nil
    }

    private var waiting: QueuedStart? { first.isWaiting(from: draft) ? first.waiting : nil }

    /// The keyboard leaves none for what is not needed to write.
    private var hasRoom: Bool { room > 560 && !isTyping && (hasTyped || !typesAtOnce) }

    private var acceptsAudio: Bool {
        VoiceComposerPolicy.canRecordAudio(worker: worker, agents: appState.agents, models: models, isImportedPhoneSession: false)
    }

    private var source: DictationSource {
        .project(path: folder, workspaceName: WithoutProject.covers(folder) ? nil : PathWords.name(folder))
    }

    private var canSend: Bool {
        let hasClip = draft.voice.state.attachedClip != nil
        guard !first.isStarting, !isAddingPictures, !draft.voice.isBusy, waiting == nil,
              !draft.voice.state.isAttachedClipUnsupported(acceptsAudio: acceptsAudio) else { return false }
        // Something spoken needs somebody who can listen, so it cannot wait.
        return message.hasContent || hasClip && worker != nil && appState.isConnected
    }

    var body: some View {
        ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if let said {
                    // About where it stands in the conversation.
                    SentMessage(message: said.message).padding(.top, 6)
                } else {
                    if !typesAtOnce, hasHole, hasRoom, waiting == nil, !typeSize.isAccessibilitySize {
                        BlackHoleView(state: .opening, size: 148, framing: .open, touch: .turnAndRipple)
                            .frame(maxWidth: .infinity)
                            .padding(.bottom, 12)
                            .accessibilityHidden(true)
                            .transition(.opacity)
                    }
                    if let source = draft.source { sourceNote(source).padding(.bottom, 16) }
                    if somebody == .nobody {
                        ways
                    } else {
                        points
                        if hasRoom { others.padding(.top, 6) }
                    }
                    more.padding(.top, 18)
                }
            }
            .padding(.top, 12)
            .padding(.horizontal, Space.side)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.2), value: isTyping)
        } bottom: {
            box
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { room = $0 }
        .disabled(first.isStarting)
        .looksForKeys(in: draft.prompt, keys)
        .background {
            if let work = appState.modelsWork { ModelsWorkWatcher(work: work, isActive: isActive && somebody == .nobody && waiting == nil) }
        }
        .task {
            guard typesAtOnce else { return }
            // Not before the page has come in.
            try? await Task.sleep(for: .milliseconds(60))
            isTyping = true
        }
        .task(id: isActive && waiting == nil) { if isActive, waiting == nil { await appState.watchAgents() } }
        .task(id: isActive) { if isActive { await loadFolders() } }
        .task(id: "\(folder)|\(isActive)") { if isActive { await loadStarters() } }
        .task(id: isActive && somebody == .nobody) { if isActive, somebody == .nobody { await loadModel() } }
        .onChange(of: isOnTop) { _, isOnTop in
            if isOnTop {
                if wasTyping || typesAtOnce { isTyping = true }
            } else {
                draft.voice.cancelAll()
            }
        }
        .onChange(of: isTyping) { _, isTyping in
            if isTyping {
                hasTyped = true
            } else if draft.prompt.allSatisfy(\.isWhitespace) {
                // Blanks alone would hide what the box asks and what could be begun with.
                draft.prompt = ""
            }
        }
        .onChange(of: message) { _, message in first.keep(only: message, from: draft) }
        .onChange(of: appState.modelsWork?.rows) { _, _ in appState.syncModelsFromWork() }
        .photosPicker(isPresented: $picksPictures, selection: $picked,
                      maxSelectionCount: max(1, ChatModel.mostPictures - draft.pictures.count), matching: .images)
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            adding?.cancel()
            adding = Task { await add(items) }
        }
        .onDisappear { adding?.cancel() }
        .sheet(item: $choice, onDismiss: { if isOnTop { isTyping = true } }) { choice in
            switch choice {
            case .freely:
                FreelySheet(draft: draft, mode: mode, agent: worker?.modeAgent(in: appState.agents), onlyAsks: onlyAsks)
            case .who:
                ChooserSheet(
                    appState: appState, worker: worker, effort: $draft.effort, context: $draft.context, isFast: $draft.isFast,
                    onShowModels: { navigator.open(.mac) }
                ) { draft.worker = $0 }
            case .folder:
                FolderSheet(draft: draft, folder: folder, folders: folders, hasGit: hasGit) { navigator.open(.folder(draft)) }
            }
        }
    }

    // MARK: - Above the box

    private func sourceNote(_ source: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            NoteBox(text: source)
            if let warning = draft.projectWarning { ProblemText(warning) }
            Button(GlanceCopy.linkClear) {
                draft.voice.cancelAll()
                draft.prompt = ""
                draft.source = nil
                draft.projectWarning = nil
            }
            .buttonStyle(.quiet(HG.accentText))
        }
    }

    private var ways: some View {
        let plans = StartPage.plans(appState.agents)
        let nearest = StartPage.nearest(
            plans, canGetModel: FreeModel.isOffered(appState.modelsWork), isGettingModel: FreeModel.isComing(appState.modelsWork)
        )
        return WaysToStart(
            plans: plans, nearest: nearest, client: appState.apiClient,
            signIn: { await appState.signIn(to: $0) },
            stop: { await appState.stopSigningIn(to: $0) },
            lookAgain: { await appState.lookForAgents(again: true) }
        ) {
            if let work = appState.modelsWork {
                FreeModel(
                    work: work, isFilled: nearest == .model,
                    more: { navigator.open(.getModel) },
                    open: { navigator.open(.model($0.id)) },
                    get: { repo, variant in _ = await appState.downloadModel(repo: repo, variant: variant) },
                    run: { _ = await appState.performModelOffer($0) },
                    openPage: { openURL($0) }
                )
            }
        }
    }

    private var points: some View {
        StartPoints(points: StartPage.points(in: folder, starters: starters, sessions: appState.sessions), text: draft.prompt, begin: begin)
    }

    private func begin(_ point: StartPage.Point) {
        switch point.does {
        case let .write(words):
            draft.prompt = words
            isTyping = true
        case let .writeInFolder(words):
            draft.prompt = words
            wasTyping = true
            navigator.open(.folder(draft))
        case let .open(session):
            navigator.openSession(id: session, in: appState, tipJar: tipJar)
        }
    }

    /// The other last projects.
    @ViewBuilder
    private var others: some View {
        let others = StartPage.others(than: folder, in: folders.map(\.path))
        if !others.isEmpty {
            Flow(spacing: 20, lineSpacing: 0) {
                ForEach(others, id: \.self) { path in
                    let name = WithoutProject.covers(path) ? Copy.Screen.labelNoFolder : PathWords.name(path)
                    Button { draft.work(in: path) } label: { Text(verbatim: name).lineLimit(1).truncationMode(.middle).frame(maxWidth: 220, alignment: .leading) }
                        .buttonStyle(.quiet(HG.dim, .small, alignment: .leading))
                        .accessibilityLabel(Copy.StartPage.work(in: name))
                }
            }
        }
    }

    // MARK: - The box

    private var box: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let problem = first.problem ?? picturesProblem {
                NoticeLine(text: problem, isProblem: true) { (first.problem, picturesProblem) = (nil, nil) }
            }
            if let waiting { waitingLine(waiting) }
            if let client = appState.apiClient {
                KeyNotice(text: $draft.prompt, keys: keys, env: PhoneFiles.of(client).env(.project(folder)), onSend: send)
            }
            VStack(alignment: .leading, spacing: 0) {
                VoiceStatusStrip(voice: draft.voice, draft: $draft.prompt, acceptsAudio: acceptsAudio, source: source)
                if !said.inBox($draft.pictures).wrappedValue.isEmpty || isAddingPictures { pictures }
                PasteFiles(draft: said.inBox($draft.prompt))
                HStack(alignment: .top, spacing: 8) {
                    field
                    IconButton(.picture, Copy.Box.addPicture) { picksPictures = true }
                        .disabled(worker?.seesPictures(models: models) == false || draft.pictures.count >= ChatModel.mostPictures || isAddingPictures)
                        .padding(.vertical, -11)
                        .padding(.trailing, -11)
                }
                chips.padding(.top, 8)
            }
            .padding(.horizontal, 16)
            .padding(.top, 14)
            .padding(.bottom, 12)
            .clipShape(RoundedRectangle(cornerRadius: 18))
            .raisedCard(radius: 18, held: isTyping)
        }
        .keepsKeyboard()
    }

    private var field: some View {
        TextField("", text: PastedDraft.field(said.inBox($draft.prompt)), prompt: Text(Copy.FirstStart.prompt).foregroundStyle(HG.dim), axis: .vertical)
            .type(.body)
            .foregroundStyle(HG.ink)
            .tint(HG.accent)
            .lineLimit(1...(typeSize.isAccessibilitySize ? 3 : 6))
            .fixedSize(horizontal: false, vertical: true)
            .focused($isTyping)
            .textFieldStyle(.plain)
            .accessibilityLabel(Copy.Screen.labelMessage)
    }

    private func waitingLine(_ queued: QueuedStart) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(queued.statusLine)
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(Copy.StartPage.dontStart) { first.letGo() }.buttonStyle(.quiet(HG.muted, .small)).fixedSize()
        }
    }

    private var pictures: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(draft.pictures, id: \.self) { picture in
                    AttachedPicture(dataURL: picture, width: 72, height: 56)
                        .overlay(alignment: .topTrailing) {
                            Button { draft.pictures.removeAll { $0 == picture } } label: {
                                RemoveMark()
                                    .frame(width: 44, height: 44, alignment: .topTrailing)
                                    .padding(4)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(Copy.Screen.labelRemoveImage)
                        }
                }
                if isAddingPictures {
                    StatusMark(kind: .working, size: 18).frame(width: 72, height: 56).accessibilityLabel(Copy.Box.addingPicture)
                }
            }
        }
        .scrollIndicators(.hidden)
        .padding(.bottom, 12)
    }

    private var chips: some View {
        ViewThatFits(in: .horizontal) {
            inOneLine(level: true)
            // The level gives way first. The sheet behind the name says it too.
            inOneLine(level: false)
            // Longer names have a line of their own, and the longest one gives way in the middle.
            VStack(alignment: .leading, spacing: 4) {
                threeInARow(level: true).frame(idealWidth: typeSize.isAccessibilitySize ? nil : 240, maxWidth: .infinity, alignment: .leading)
                buttons.frame(maxWidth: .infinity, alignment: .trailing)
            }
            // Large type takes as many lines as it needs.
            VStack(alignment: .leading, spacing: 4) {
                Flow(spacing: 14) {
                    freely
                    who(level: true)
                    place
                }
                buttons.frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
    }

    private func inOneLine(level: Bool) -> some View {
        HStack(spacing: 0) {
            threeInARow(level: level)
            Spacer(minLength: 0)
            // The microphone has room of its own around it, so short names fit beside it.
            buttons.padding(.leading, -3)
        }
    }

    private func threeInARow(level: Bool) -> some View {
        HStack(spacing: 14) {
            freely
            who(level: level)
            place
        }
    }

    private var freely: some View {
        Button { open(.freely) } label: { PhoneModeLabel(mode: mode) }
            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            .accessibilityLabel(Copy.Screen.labelAgentMode("\(mode.label)"))
    }

    /// While nobody can work, the page itself asks who.
    @ViewBuilder
    private func who(level: Bool) -> some View {
        if let worker {
            Button { open(.who) } label: { ChosenLabel(words: words(worker, level: level)) }
                .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                .accessibilityLabel(Copy.Phrase.workerName(Copy.Box.worker, words(worker, level: true).text))
        }
    }

    private func words(_ worker: Worker, level: Bool) -> ChosenWords {
        ChosenWords(
            model: worker.modelName(models: models, agents: appState.agents),
            levels: level ? worker.levels(models: models, agents: appState.agents, localEfforts: appState.modelEfforts) : [],
            // It costs more, so it is always named.
            effort: draft.effort, isFast: draft.isFast && worker.fastPrice(agents: appState.agents) != nil
        )
    }

    private var place: some View {
        let name = WithoutProject.covers(folder) ? Copy.Screen.labelNoFolder : PathWords.name(folder)
        return Button { open(.folder) } label: {
            HStack(spacing: 6) {
                Text(verbatim: name).lineLimit(1).truncationMode(.middle)
                Chevron(direction: .down, width: 7, lineWidth: 1.5)
            }
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .accessibilityLabel(Copy.StartPage.work(in: name))
    }

    private var buttons: some View {
        HStack(spacing: 0) {
            VoiceMicControls(voice: draft.voice, draft: $draft.prompt, acceptsAudio: acceptsAudio, source: source)
            SendButton(label: first.isStarting ? Copy.Screen.labelStarting : worker == nil ? Copy.FirstStart.startWhenReady : Copy.Screen.labelStart,
                       isFilled: somebody != .nobody, action: send)
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(!canSend)
        }
        .fixedSize()
    }

    private func open(_ choice: Choice) {
        isTyping = false
        self.choice = choice
    }

    private func send() {
        guard canSend else { return }
        if let worker, appState.isConnected {
            guard keys.maySend(draft.prompt) else { return }
            isTyping = false
            first.start(message, from: draft, with: worker, app: appState, tipJar: tipJar, navigator: navigator)
        } else {
            first.wait(message, from: draft, keys: keys)
            // The next step stands above the box, where the keyboard leaves little room.
            if waiting != nil { isTyping = false }
        }
    }

    // MARK: - Loading

    private func loadFolders() async {
        guard let client = appState.apiClient else { return }
        let recent = NewSessionDraft.recentFolders(appState.sessions)
        if folders.isEmpty { folders = FirstStartState.fallbackFolders(from: recent) }
        for attempt in 0..<6 {
            guard let result = try? await client.loadSuggestedFolders(fallbackPaths: recent, useQuickPaths: true), !Task.isCancelled else { return }
            if !result.folders.isEmpty { folders = result.folders }
            guard result.looking, attempt < 5 else { return }
            try? await Task.sleep(for: .milliseconds(500))
        }
    }

    private func loadStarters() async {
        guard !WithoutProject.covers(folder), let client = appState.apiClient else { return (starters, hasGit) = ([], false) }
        let entry = folders.first { $0.path == folder }
        let found = (try? await client.loadFolderStarters(for: folder, kind: entry?.kind ?? .other, openFiles: entry?.openFiles))?.response
            ?? FirstStartState.fallbackStarters(for: folder, kind: entry?.kind ?? .other, openFiles: entry?.openFiles, hasChecks: false)
        guard !Task.isCancelled else { return }
        (starters, hasGit) = (StartPage.starters(found), found.hasGit || entry?.hasGit == true)
    }

    private func loadModel() async {
        guard let work = appState.modelsWork else { return }
        if !work.hasLoaded { await appState.refreshModelsAndStatus() }
        guard !Task.isCancelled, work.supportsLocalModels else { return }
        await work.refreshDownloads()
        if !Task.isCancelled, work.needsSuggestedLoad { await work.loadSuggested() }
    }

    private func add(_ items: [PhotosPickerItem]) async {
        isAddingPictures = true
        defer { isAddingPictures = false }
        var failed = 0, skipped = 0
        for item in items {
            if Task.isCancelled { return }
            var data = try? await item.loadTransferable(type: Data.self)
            if data == nil { data = try? await item.loadTransferable(type: FirstPicture.self)?.data }
            guard let data, let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: data) else {
                failed += 1
                continue
            }
            if Task.isCancelled { return }
            guard draft.pictures.count < ChatModel.mostPictures else {
                skipped += 1
                continue
            }
            if !draft.pictures.contains(encoded) { draft.pictures.append(encoded) }
        }
        if failed > 0 {
            picturesProblem = failed == 1 ? Copy.Screen.labelCouldnTReadImage : Copy.Screen.labelCouldnTReadImages("\(failed)")
        } else if skipped > 0 {
            picturesProblem = Copy.Screen.labelAMessageCanIncludeAtMostImages("\(ChatModel.mostPictures)")
        }
    }
}

/// What could be begun with, one below the other. A tap fills the box and starts nothing, and they step back once somebody writes.
struct StartPoints: View {
    let points: [StartPage.Point]
    let text: String
    let begin: (StartPage.Point) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(points.enumerated()), id: \.element.id) { index, point in
                Button { begin(point) } label: {
                    HStack(spacing: 12) {
                        IconView(point.icon, size: Sized.iconSmall, color: HG.dim)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(verbatim: point.label).type(.body).foregroundStyle(HG.muted)
                            if let note = point.note, !note.isEmpty { Text(verbatim: note).type(.small).foregroundStyle(HG.dim) }
                        }
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        if case .open = point.does { Chevron().foregroundStyle(HG.dim) }
                    }
                    .padding(.vertical, 8)
                    .frame(minHeight: 48)
                    .overlay(alignment: .top) { if index > 0 { Rule() } }
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
            }
        }
        .modifier(StepsBack(isBack: !StartPage.mayFill(text, with: points)))
    }
}

private struct FirstPicture: Transferable {
    let data: Data

    static var transferRepresentation: some TransferRepresentation {
        DataRepresentation(importedContentType: .image) { FirstPicture(data: $0) }
    }
}

/// The same box, closed, at the foot of the list, with what was begun in it. One tap opens it with the keyboard.
struct ClosedBox: View {
    @EnvironmentObject private var first: FirstMessages
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.bottomSpace) private var bottomSpace
    @Environment(\.windowFit) private var fit

    var body: some View {
        // With room for two columns the open box stands beside the list.
        if fit.sidebar == nil {
            let draft = first.next
            Button { navigator.open(.newSession(draft)) } label: { Words(draft: draft, waits: first.waiting?.statusLine) }
                .buttonStyle(.row)
                .accessibilityHint(Copy.Screen.labelNewSession)
                .padding(.horizontal, Space.side)
                .padding(.top, 10)
                .padding(.bottom, bottomSpace)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
                .ruledOff(true)
        }
    }

    private struct Words: View {
        @ObservedObject var draft: NewSessionDraft
        let waits: String?

        var body: some View {
            let begun = draft.prompt.trimmingCharacters(in: .whitespacesAndNewlines)
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: begun.isEmpty ? Copy.FirstStart.prompt : begun)
                    .type(.body)
                    .foregroundStyle(begun.isEmpty ? HG.dim : HG.ink)
                    .lineLimit(1)
                if let waits { Text(waits).type(.small).foregroundStyle(HG.muted) }
            }
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .padding(.horizontal, 16)
            .raisedCard(radius: 18)
            .accessibilityElement(children: .combine)
        }
    }
}

// MARK: - Sheets

/// How much it may do by itself.
private struct FreelySheet: View {
    @EnvironmentObject private var appState: AppState
    @ObservedObject var draft: NewSessionDraft
    let mode: AgentMode
    let agent: AgentInfo?
    let onlyAsks: Bool

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: Copy.Screen.labelModeAndAccess) {
            ReachPicker(mode: mode, bypassModes: appState.offersBypass, asksForFiles: !draft.approvesEverything) {
                if $0 != mode { draft.mode = $0 }
            }
            .padding(.top, 20)
            .disabled(onlyAsks)
            FreelyChoices(mode: mode, agent: agent, approvesFiles: $draft.approvesEverything, sandbox: $draft.sandbox)
                .padding(.top, 16)
            Button(Copy.Screen.labelDone) { dismiss() }.buttonStyle(.pill(.outlined)).padding(.top, 16)
        }
    }
}

/// Where it works. A choice closes it.
private struct FolderSheet: View {
    @EnvironmentObject private var appState: AppState
    @ObservedObject var draft: NewSessionDraft
    let folder: String
    let folders: [SuggestedFolder]
    let hasGit: Bool
    let browse: () -> Void

    @Environment(\.dismiss) private var dismiss

    private var shown: [SuggestedFolder] {
        let top = FirstStartState.topFolders(folders)
        guard !WithoutProject.covers(folder), !top.contains(where: { $0.path == folder }) else { return top }
        return Array(([folders.first { $0.path == folder } ?? SuggestedFolder(path: folder, source: .recent)] + top).prefix(FirstStartState.visibleFolderCount))
    }

    var body: some View {
        BottomSheet(title: Copy.FirstStart.whereHeading) {
            VStack(alignment: .leading, spacing: 0) {
                ChoiceRow(title: Copy.Screen.labelNoFolder, note: WithoutProject.note(on: appState.serverStatus),
                          isOn: WithoutProject.covers(folder), hasRule: false) { choose(WithoutProject.folder) }
                ForEach(shown) { entry in
                    ChoiceRow(title: entry.name, note: FirstStartState.folderSubtitle(for: entry, compact: true),
                              isOn: folder == entry.path, hasRule: true) { choose(entry.path) }
                }
                Button {
                    dismiss()
                    browse()
                } label: {
                    LinkRowLabel(title: Copy.Screen.labelChooseAnotherFolder, minHeight: 50, titleColor: HG.muted, hasRule: true)
                }
                .buttonStyle(.row)
                if hasGit {
                    SessionRepositoryMenu(client: appState.apiClient, path: folder, selection: $draft.repositories)
                    Toggle(isOn: $draft.ownCopy) { RowText(title: ChoiceWords.ownCopy, note: ChoiceWords.ownCopyNote) }
                        .toggleStyle(SwitchStyle())
                        .padding(.vertical, 12)
                        .overlay(alignment: .top) { Rule() }
                }
            }
            .padding(.top, 12)
        }
    }

    private func choose(_ path: String) {
        draft.work(in: path)
        dismiss()
    }
}
