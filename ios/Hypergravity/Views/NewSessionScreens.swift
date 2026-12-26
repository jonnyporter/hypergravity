import SwiftUI

/// Where it works, with which model, and how freely.
struct NewSessionScreen: View {
    @ObservedObject var draft: NewSessionDraft

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    @State private var folders: [String] = []
    @State private var asksForAuto = false
    @State private var isStarting = false
    @State private var problem: String?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "New session")
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel("Folder on your Mac").padding(.top, 12).padding(.bottom, folders.isEmpty ? 0 : 8)
                    ForEach(Array(folders.enumerated()), id: \.element) { index, folder in
                        ChoiceRow(
                            title: PathWords.name(folder), note: PathWords.short(folder),
                            isOn: draft.folder == folder, hasRule: index > 0
                        ) { draft.folder = folder }
                    }
                    Button { navigator.open(.folder(draft)) } label: {
                        HStack(spacing: 14) {
                            Text(folders.isEmpty ? "Choose folder" : "Choose another folder")
                                .type(.row)
                                .foregroundStyle(HG.muted)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Chevron().foregroundStyle(HG.dim)
                        }
                        .frame(minHeight: 48)
                        .overlay(alignment: .top) { if !folders.isEmpty { Rule() } }
                    }
                    .buttonStyle(.row)
                    Toggle(isOn: $draft.ownCopy) { RowText(title: ChoiceWords.ownCopy, note: ChoiceWords.ownCopyNote) }
                        .toggleStyle(SwitchStyle())
                        .padding(.vertical, 12)
                        .overlay(alignment: .top) { Rule() }

                    SectionLabel("Agent and model")
                        .padding(.top, 18)
                        .overlay(alignment: .top) { Rule() }
                    Button { navigator.open(.modelForNew(draft)) } label: { LinkRowLabel(title: modelName, note: modelNote, hasRule: false) }
                        .buttonStyle(.row)
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(.isButton)

                    SectionLabel("Mode and access")
                        .padding(.top, 18)
                        .padding(.bottom, 8)
                        .overlay(alignment: .top) { Rule() }
                    // It stays on Auto while the sheet asks, and goes back if the answer is no.
                    let mode = asksForAuto ? .auto : draft.mode
                    ReachPicker(mode: mode, asksForFiles: !draft.approvesEverything) { mode in
                        if mode == .auto, draft.mode != .auto { asksForAuto = true } else { draft.mode = mode }
                    }
                    FreelyChoices(mode: mode, approvesFiles: $draft.approvesEverything, sandbox: $draft.sandbox)
                        .padding(.top, 14)
                }
                .padding(.horizontal, Space.side)
            } bottom: {
                VStack(spacing: 12) {
                    if let problem { ProblemText(problem) }
                    Button(isStarting ? "Starting" : "Start", action: start)
                        .buttonStyle(.pill())
                        .disabled(draft.folder == nil || isStarting)
                }
            }
        }
        .screen()
        .task { await findFolders() }
        .onChange(of: draft.folder) { _, folder in
            // One from the folder browser takes the first place.
            if let folder, !folders.contains(folder) { folders = Array(([folder] + folders).prefix(4)) }
        }
        .onAppear {
            if let folder = draft.folder, !folders.contains(folder) { folders = Array(([folder] + folders).prefix(4)) }
        }
        .sheet(isPresented: $asksForAuto) {
            AutoSheet(sandbox: draft.sandbox, folder: draft.folder) { draft.mode = .auto }
        }
    }

    private var worker: Worker { draft.worker ?? appState.suggestedWorker }
    private var model: ModelInfo? { appState.models.first { $0.id == worker.modelID } }
    private var modelName: String { worker.isLocal && appState.models.isEmpty ? "No models" : appState.name(worker) }

    private var modelNote: String {
        if !worker.isLocal { return "On your Mac with your account" }
        guard let model else {
            if let line = appState.modelPlaces.first(where: { $0.state != .there })?.problemLine {
                return line
            }
            return "Download or add one on your Mac"
        }
        if model.loaded {
            return MemoryShare(status: appState.serverStatus, models: appState.models)?.isModelMostlyOnDisk == true
                ? "Loaded, first reply takes longer" : "Loaded, ready now"
        }
        if !model.fitsInMemory { return "Too large for your Mac" }
        return "Loads on your first message"
    }

    /// The last few folders. On a Mac without sessions, the ones it offers itself.
    private func findFolders() async {
        guard folders.isEmpty else { return }
        folders = NewSessionDraft.recentFolders(appState.sessions)
        if folders.isEmpty, let answer = try? await appState.apiClient?.fetchWorkspaces(path: nil) {
            folders = answer.quickPaths.prefix(3).map(\.path)
        }
        if draft.folder == nil { draft.folder = folders.first }
    }

    private func start() {
        guard let folder = draft.folder, !isStarting else { return }
        isStarting = true
        problem = nil
        Task {
            defer { isStarting = false }
            do {
                let session = try await appState.createSession(
                    workspacePath: folder, worker: worker, ownCopy: draft.ownCopy, reasoningEffort: draft.effort,
                    agentMode: draft.mode, sandboxPolicy: draft.sandbox,
                    contextLength: draft.context, autoApprove: draft.approvesEverything
                )
                guard navigator.path.last == .newSession(draft),
                      let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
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
    @ObservedObject var draft: NewSessionDraft
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var asked: ModelInfo?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "Agent and model")
            ScreenPage {
                WorkerPicker(worker: draft.worker ?? appState.suggestedWorker, effort: $draft.effort, context: $draft.context) { model in
                    if model.fitsInMemory { choose(Worker(modelID: model.id)) } else { asked = model }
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
        .task { await appState.watchAgents() }
        .sheet(item: $asked) { model in
            ModelSheet(appState: appState, model: model, context: draft.context, isForNew: true) { _ in choose(Worker(modelID: model.id)) }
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
            ScreenHead(title: "Choose folder")
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let place {
                        Text(PathWords.short(place.currentPath))
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.vertical, 12)
                        if let parent = place.parentPath, !parent.isEmpty, parent != place.currentPath {
                            row("Up to \(name(parent))", color: HG.muted) { go(to: parent) }
                        }
                        ForEach(place.entries.filter(\.isDir)) { entry in
                            row(entry.name) { go(to: entry.path) }
                        }
                        if !place.entries.contains(where: \.isDir) {
                            Text("No folders here.")
                                .type(.small)
                                .foregroundStyle(HG.muted)
                                .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
                                .overlay(alignment: .top) { Rule() }
                        }
                        if !place.quickPaths.isEmpty {
                            SectionLabel("Other folders").padding(.top, 26).padding(.bottom, 8)
                            ForEach(place.quickPaths) { quick in
                                row(quick.name, note: PathWords.short(quick.path)) { go(to: quick.path) }
                            }
                        }
                    }
                    if let problem { ProblemText(problem).padding(.top, 16) }
                    if place == nil, isLoading {
                        HStack(spacing: 12) {
                            StatusMark(kind: .working)
                            Text("Loading folders").type(.small).foregroundStyle(HG.muted)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 20)
                    }
                }
                .opacity(isLoading && place != nil ? 0.5 : 1)
                .padding(.horizontal, Space.side)
            } bottom: {
                Button(place.map { "Use \(name($0.currentPath))" } ?? "Use this folder") {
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
        return short == "~" ? "your home folder" : PathWords.name(short)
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
