import SwiftUI

/// Where it works, with which model, and how freely.
struct NewSessionScreen: View {
    @ObservedObject var draft: NewSessionDraft

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    @State private var keys = KeyWatch()
    @State private var folders: [String] = []
    @State private var suggestedFolders: [SuggestedFolder] = []
    @State private var hasLoadedFolders = false
    @State private var asksForAuto = false
    @State private var isStarting = false
    @State private var problem: String?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelNewSession)
            VoiceStatusStrip(voice: draft.voice, draft: $draft.prompt, acceptsAudio: acceptsAudio, source: source)
                .padding(.horizontal, Space.side)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let source = draft.source {
                        NoteBox(text: source)
                        if let warning = draft.projectWarning { ProblemText(warning) }
                        promptBox.padding(.vertical, 12)
                        Button(GlanceCopy.linkClear) {
                            draft.voice.cancelAll()
                            draft.prompt = ""
                            draft.source = nil
                            draft.projectWarning = nil
                        }.buttonStyle(.quiet(HG.accentText))
                        Rule()
                    }
                    SectionLabel(Copy.Screen.labelFolderOnYourMac).padding(.top, 12).padding(.bottom, folders.isEmpty ? 0 : 8)
                    ForEach(Array(folders.enumerated()), id: \.element) { index, folder in
                        let note = suggestedFolders.first(where: { $0.path == folder })
                            .map { FirstStartState.folderSubtitle(for: $0, compact: true) }
                            ?? PathWords.short(folder)
                        ChoiceRow(
                            title: PathWords.name(folder), note: note,
                            isOn: draft.folder == folder, hasRule: index > 0
                        ) { draft.folder = folder }
                    }
                    ChoiceRow(title: Copy.Screen.withoutProject, note: Copy.Screen.emptyFolder,
                              isOn: draft.folder == ConversationDisplay.questionFolder, hasRule: !folders.isEmpty) {
                        draft.folder = ConversationDisplay.questionFolder
                        draft.mode = .ask
                        draft.ownCopy = false
                    }
                    Button { navigator.open(.folder(draft)) } label: {
                        HStack(spacing: 14) {
                            Text(folders.isEmpty ? Copy.Screen.labelChooseFolder : Copy.Screen.labelChooseAnotherFolder)
                                .type(.row)
                                .foregroundStyle(HG.muted)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Chevron().foregroundStyle(HG.dim)
                        }
                        .frame(minHeight: 48)
                        .overlay(alignment: .top) { if !folders.isEmpty { Rule() } }
                    }
                    .buttonStyle(.row)
                    if draft.folder != ConversationDisplay.questionFolder {
                        SessionRepositoryMenu(client: appState.apiClient, path: draft.folder, selection: $draft.repositories)
                        Toggle(isOn: $draft.ownCopy) { RowText(title: ChoiceWords.ownCopy, note: ChoiceWords.ownCopyNote) }
                            .toggleStyle(SwitchStyle())
                            .padding(.vertical, 12)
                            .overlay(alignment: .top) { Rule() }
                    }
                    SectionLabel(Copy.Screen.labelAgentAndModel)
                        .padding(.top, 18)
                        .overlay(alignment: .top) { Rule() }
                    Button { navigator.open(.modelForNew(draft)) } label: { LinkRowLabel(title: modelName, note: modelNote, hasRule: false) }
                        .buttonStyle(.row)
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(.isButton)

                    SectionLabel(Copy.Screen.labelModeAndAccess)
                        .padding(.top, 18)
                        .padding(.bottom, 8)
                        .overlay(alignment: .top) { Rule() }
                    // It stays on Auto while the sheet asks, and goes back if the answer is no.
                    let mode = asksForAuto ? .auto : draft.mode
                    ReachPicker(mode: mode, asksForFiles: !draft.approvesEverything) { mode in
                        if mode == .auto, draft.mode != .auto { asksForAuto = true } else { draft.mode = mode }
                    }
                    .disabled(draft.folder == ConversationDisplay.questionFolder)
                    FreelyChoices(mode: mode, approvesFiles: $draft.approvesEverything, sandbox: $draft.sandbox)
                        .padding(.top, 14)
                    if draft.source == nil { promptBox.padding(.top, 18) }
                }
                .padding(.horizontal, Space.side)
            } bottom: {
                VStack(spacing: 12) {
                    if let problem { ProblemText(problem) }
                    Button(isStarting ? Copy.Screen.labelStarting : Copy.Screen.labelStart, action: start)
                        .buttonStyle(.pill())
                        .disabled(!canStart)
                }
            }
        }
        .screen()
        .disabled(isStarting)
        .onChange(of: asksForAuto || navigator.path.last != .newSession(draft)) { _, covered in
            if covered { draft.voice.cancelAll() }
        }
        .task { await findFolders() }
        .onChange(of: draft.folder) { _, folder in
            // One from the folder browser takes the first place.
            if let folder, folder != ConversationDisplay.questionFolder, !folders.contains(folder) { folders = Array(([folder] + folders).prefix(4)) }
        }
        .onAppear {
            if let folder = draft.folder, folder != ConversationDisplay.questionFolder, !folders.contains(folder) { folders = Array(([folder] + folders).prefix(4)) }
        }
        .sheet(isPresented: $asksForAuto) {
            AutoSheet(sandbox: draft.sandbox, folder: draft.folder) { draft.mode = .auto }
        }
    }

    private var worker: Worker? { draft.worker ?? appState.suggestedWorker }
    private var acceptsAudio: Bool {
        VoiceComposerPolicy.canRecordAudio(worker: worker, agents: appState.agents, models: currentModels,
                                           isImportedPhoneSession: false)
    }

    private var canStart: Bool {
        draft.folder != nil && worker != nil && !isStarting && !draft.voice.isBusy
            && !draft.voice.state.isAttachedClipUnsupported(acceptsAudio: acceptsAudio)
    }

    private var source: DictationSource {
        .project(path: draft.folder, workspaceName: draft.folder.map(PathWords.name))
    }

    private var promptBox: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionLabel(Copy.Speaking.firstMessage)
            PasteFiles(draft: $draft.prompt)
            TextField(ChoiceWords.prompt(isWorking: false, isWaiting: false), text: PastedDraft.field($draft.prompt), axis: .vertical)
                .type(.body).foregroundStyle(HG.ink).lineLimit(1...6).textFieldStyle(.plain)
                .accessibilityLabel(Copy.Speaking.firstMessage)
                .looksForKeys(in: draft.prompt, keys)
            if keys.found != nil {
                ProblemText(Copy.Screen.labelThisDraftMayContainAKeyCheck) // words: draft
            }
            VoiceMicControls(voice: draft.voice, draft: $draft.prompt, acceptsAudio: acceptsAudio, source: source)
        }
        .padding(14)
        .background { RoundedRectangle(cornerRadius: 18).fill(HG.raised) }
    }

    private var currentModels: [ModelInfo] { appState.modelsWork?.rows ?? appState.models }
    private var model: ModelInfo? {
        guard let worker, worker.isLocal else { return nil }
        return currentModels.first { $0.id == worker.modelID }
    }
    private var modelName: String {
        guard let worker else { return Copy.FirstStart.noAgent }
        return worker.isLocal && currentModels.isEmpty ? Copy.Screen.labelNoModels : appState.name(worker)
    }

    private var modelNote: String {
        guard let worker else { return Copy.FirstStart.pairNotReadyNote }
        if !worker.isLocal { return Copy.Screen.labelOnYourMacWithYourAccount }
        guard let model else {
            let places = appState.modelsWork?.listedPlaces ?? appState.modelPlaces
            if let line = places.first(where: { $0.state != .there })?.problemLine {
                return line
            }
            return Copy.Screen.labelDownloadOrAddOneOnYourMac
        }
        if model.state == .loaded || model.loaded {
            return MemoryShare(status: appState.serverStatus, models: currentModels)?.isModelMostlyOnDisk == true
                ? Copy.Screen.labelLoadedFirstReplyTakesLonger : Copy.Screen.labelLoadedReadyNow
        }
        if !model.fitsInMemory { return Copy.Screen.labelTooLargeForYourMac }
        return Copy.Screen.labelLoadsOnYourFirstMessage
    }

    /// Suggested folders from the Mac, falling back to recent session folders and quick paths on 404.
    private func findFolders() async {
        guard !hasLoadedFolders else { return }
        hasLoadedFolders = true
        let recent = NewSessionDraft.recentFolders(appState.sessions)
        if folders.isEmpty && !recent.isEmpty {
            folders = recent
            if draft.folder == nil { draft.folder = folders.first }
        }
        guard let client = appState.apiClient else { return }
        for attempt in 0..<6 {
            guard !Task.isCancelled else {
                if suggestedFolders.isEmpty { hasLoadedFolders = false }
                return
            }
            if let result = try? await client.loadSuggestedFolders(fallbackPaths: recent, useQuickPaths: true) {
                guard !Task.isCancelled else {
                    if suggestedFolders.isEmpty { hasLoadedFolders = false }
                    return
                }
                if !result.folders.isEmpty {
                    suggestedFolders = result.folders
                    let top = FirstStartState.topFolders(result.folders).map(\.path)
                    if let chosen = draft.folder, chosen != ConversationDisplay.questionFolder, !top.contains(chosen) {
                        folders = Array(([chosen] + top).prefix(4))
                    } else {
                        folders = top
                    }
                    if draft.folder == nil { draft.folder = folders.first }
                } else if folders.isEmpty && !recent.isEmpty {
                    folders = recent
                    if draft.folder == nil { draft.folder = folders.first }
                }
                guard result.looking, attempt < 5 else { return }
                try? await Task.sleep(for: .milliseconds(500))
            } else {
                guard !Task.isCancelled else {
                    if suggestedFolders.isEmpty { hasLoadedFolders = false }
                    return
                }
                if folders.isEmpty && !recent.isEmpty {
                    folders = recent
                    if draft.folder == nil { draft.folder = folders.first }
                }
                return
            }
        }
    }

    private func start() {
        guard canStart, let folder = draft.folder, let worker else { return }
        isStarting = true
        let generation = appState.pairingGeneration
        let acceptedAtStart = acceptsAudio
        problem = nil
        Task {
            defer { isStarting = false }
            do {
                let session = try await appState.createSession(
                    workspacePath: folder, worker: worker, ownCopy: draft.ownCopy, repositories: draft.repositories, reasoningEffort: draft.effort,
                    agentMode: draft.mode, sandboxPolicy: draft.sandbox,
                    contextLength: draft.context, autoApprove: draft.approvesEverything
                )
                guard generation == appState.pairingGeneration, navigator.path.last == .newSession(draft),
                      let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
                chat.draft = draft.prompt
                chat.pictures = draft.pictures
                draft.prompt = ""
                draft.pictures = []
                chat.linkSource = draft.source
                if let clip = draft.voice.state.attachedClip {
                    var transfer = VoiceClipHandoff()
                    transfer.put(clip, for: session.id)
                    // Keep the unsent clip even if support changed. The chat checks again at Send.
                    if let audio = transfer.take(for: chat.session.id, acceptsAudio: acceptedAtStart) {
                        chat.voice.state.attachedClip = audio
                        draft.voice.removeClip()
                    }
                }
                navigator.replaceTop(with: .chat(chat))
            } catch {
                problem = appState.message(for: error)
            }
        }
    }
}

// MARK: - Model

/// Who works in a new session, how long it thinks and how much it can keep in mind. Nothing loads
/// yet, that happens with the first message.
struct ModelForNewScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    @ObservedObject var draft: NewSessionDraft
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var asked: ModelInfo?
    @State private var tooLarge: ModelInfo?

    /// First-start setup only accepts ready fitting models, never a "Use anyway" override.
    private var forbidsTooLarge: Bool { appState.sessions.isEmpty }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelAgentAndModel)
            ScreenPage {
                WorkerPicker(worker: draft.worker ?? appState.suggestedWorker, effort: $draft.effort, context: $draft.context) { model in
                    if forbidsTooLarge {
                        if FirstStartState.isEligibleLocalModel(model) {
                            choose(Worker(modelID: model.id))
                        } else if !model.fitsInMemory {
                            tooLarge = model
                        }
                    } else if model.fitsInMemory {
                        choose(Worker(modelID: model.id))
                    } else {
                        asked = model
                    }
                } onChooseAgent: { choose($0) }
                .padding(.horizontal, Space.side)
            }
            .pullForNews {
                await appState.refreshModelsAndStatus()
                await appState.lookForAgents(again: true)
            }
        }
        .screen()
        .task { await appState.refreshModelsAndStatus() }
        .task(id: scenePhase) { if scenePhase == .active { await appState.watchAgents() } }
        .sheet(item: $asked) { model in
            ModelSheet(appState: appState, model: model, context: draft.context, isForNew: true) { _ in choose(Worker(modelID: model.id)) }
        }
        .sheet(item: $tooLarge) { model in
            BottomSheet(title: model.displayName) {
                SheetText(Copy.Models.fitTooLarge)
                Button(Copy.Screen.labelDone) { tooLarge = nil }
                    .buttonStyle(.pill(.outlined))
                    .padding(.top, 26)
            }
        }
    }

    private func choose(_ worker: Worker) {
        draft.worker = worker
        navigator.back()
    }
}

// MARK: - Folder

/// Walks through the folders on the Mac.
struct FolderScreen: View {
    /// Where to begin. The Mac's own choice without it.
    let start: String?
    let onChoose: (String) -> Void

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    @State private var place: WorkspaceResponse?
    @State private var isLoading = true
    @State private var problem: String?
    @State private var lookup: Task<Void, Never>?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelChooseFolder)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let place {
                        Text(PathWords.short(place.currentPath))
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.vertical, 12)
                        if let client = appState.apiClient {
                            CloneChoice(client: client, parent: place.currentPath, choose: onChoose)
                                .padding(.vertical, 8)
                        }
                        if let parent = place.parentPath, !parent.isEmpty, parent != place.currentPath {
                            row(Copy.Screen.labelUpTo("\(name(parent))"), color: HG.muted) { go(to: parent) }
                        }
                        ForEach(place.entries.filter(\.isDir)) { entry in
                            row(entry.name) { go(to: entry.path) }
                        }
                        if !place.entries.contains(where: \.isDir) {
                            Text(Copy.Screen.labelNoFoldersHere)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                                .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
                                .overlay(alignment: .top) { Rule() }
                        }
                        if !place.quickPaths.isEmpty {
                            SectionLabel(Copy.Screen.labelOtherFolders).padding(.top, 26).padding(.bottom, 8)
                            ForEach(place.quickPaths) { quick in
                                row(quick.name, note: PathWords.short(quick.path)) { go(to: quick.path) }
                            }
                        }
                    }
                    if let problem { ProblemText(problem).padding(.top, 16) }
                    if place == nil, isLoading {
                        HStack(spacing: 12) {
                            StatusMark(kind: .working)
                            Text(Copy.Screen.labelLoadingFolders).type(.small).foregroundStyle(HG.muted)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 20)
                    }
                }
                .opacity(isLoading && place != nil ? 0.5 : 1)
                .padding(.horizontal, Space.side)
            } bottom: {
                Button(place.map { Copy.Screen.labelUse3("\(name($0.currentPath))") } ?? Copy.Screen.labelUseThisFolder) {
                    guard let place else { return }
                    onChoose(place.currentPath)
                }
                .buttonStyle(.pill())
                // Only a folder that is on screen can be used.
                .disabled(place == nil || isLoading)
            }
        }
        .screen()
        .onAppear { if place == nil { go(to: start ?? appState.serverStatus?.defaultWorkspace, isFirst: true) } }
        .onDisappear { lookup?.cancel() }
    }

    private func name(_ path: String) -> String {
        let short = PathWords.short(path)
        return short == "~" ? Copy.Screen.labelYourHomeFolder : PathWords.name(short)
    }

    private func row(_ title: String, note: String? = nil, color: Color = HG.ink, action: @escaping () -> Void) -> some View {
        Button(action: action) { LinkRowLabel(title: title, note: note, minHeight: note == nil ? 52 : 62, titleColor: color) }
            .buttonStyle(.row)
    }

    private func go(to path: String?, isFirst: Bool = false) {
        lookup?.cancel()
        isLoading = true
        problem = nil
        lookup = Task {
            guard let client = appState.apiClient else { return }
            do {
                let answer = try await client.fetchWorkspaces(path: path)
                guard !Task.isCancelled else { return }
                place = answer
            } catch {
                guard !Task.isCancelled else { return }
                // A folder that was moved or deleted must not block the way to the others.
                if isFirst, path != nil, let code = (error as? APIError)?.statusCode, [400, 403, 404].contains(code) {
                    return go(to: nil)
                }
                problem = appState.message(for: error)
            }
            isLoading = false
        }
    }
}
