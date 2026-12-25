import SwiftUI

/// Where it works, how far it may go alone, with which model.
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
                            Text(folders.isEmpty ? "Choose a folder" : "Choose another folder")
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

                    SectionLabel("How far it may go alone").padding(.top, 24).padding(.bottom, 8)
                    // It stays on Auto while the sheet asks, and goes back if the answer is no.
                    ReachPicker(mode: asksForAuto ? .auto : draft.mode) { mode in
                        if mode == .auto, draft.mode != .auto { asksForAuto = true } else { draft.mode = mode }
                    }

                    SectionLabel("Model").padding(.top, 24).padding(.bottom, 8)
                    link(modelName, modelNote, to: .modelForNew(draft))
                    link("More choices", draft.summary(isLocal: worker.isLocal), to: .moreChoices(draft))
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
    private var modelName: String { worker.isLocal && appState.models.isEmpty ? "No model yet" : appState.name(worker) }

    private var modelNote: String {
        if !worker.isLocal { return "On your Mac, with your own sign-in" }
        guard let model else { return "Get one in LM Studio on your Mac" }
        if model.loaded {
            return MemoryShare(status: appState.serverStatus, models: appState.models)?.isModelMostlyOnDisk == true
                ? "Loaded, but the first answer takes longer" : "Loaded, ready at once"
        }
        if !model.fitsInMemory { return "Too large for this Mac" }
        return "Loads with your first message"
    }

    private func link(_ title: String, _ note: String, to route: Route) -> some View {
        Button { navigator.open(route) } label: { LinkRowLabel(title: title, note: note) }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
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
                    contextLength: draft.context.rawValue, autoApprove: draft.approvesEverything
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

// MARK: - More choices

/// The choices most sessions leave as they are. The same rows serve a new session and an open
/// one.
struct WorkChoices: View {
    @Binding var sandbox: SandboxPolicy
    @Binding var effort: ReasoningEffort
    @Binding var context: ContextLengthOption
    /// The other agents look after their own memory.
    var isLocal = true
    var takesEffort = true
    @Binding var approvesEverything: Bool
    var isNew = true

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel("Where shell commands may write").padding(.top, 12).padding(.bottom, 8)
            ForEach(Array([SandboxPolicy.workspace, .readOnly, .unrestricted].enumerated()), id: \.element) { index, policy in
                ChoiceRow(title: policy.title, note: policy.note, isOn: sandbox == policy, minHeight: 62, hasRule: index > 0) {
                    sandbox = policy
                }
            }
            if takesEffort {
                SectionLabel("How long it thinks").padding(.top, 26).padding(.bottom, 8)
                SegmentRow(label: "How long it thinks", options: ReasoningEffort.allCases, selection: $effort) { $0.word }
            }
            if isLocal { ContextPicker(context: $context).padding(.top, 26) }
            Toggle(isOn: $approvesEverything) {
                RowText(
                    title: ChoiceWords.approvesEdits,
                    note: ChoiceWords.approvesEditsNote + (isNew ? " Off for new sessions." : "")
                )
            }
            .toggleStyle(SwitchStyle())
            .padding(.top, 18)
            .overlay(alignment: .top) { Rule() }
            .padding(.top, 28)
        }
        .padding(.horizontal, Space.side)
    }
}

struct MoreChoicesScreen: View {
    @ObservedObject var draft: NewSessionDraft
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        let worker = draft.worker ?? appState.suggestedWorker
        VStack(spacing: 0) {
            ScreenHead(title: "More choices")
            ScreenPage {
                WorkChoices(
                    sandbox: $draft.sandbox, effort: $draft.effort,
                    context: $draft.context, isLocal: worker.isLocal,
                    takesEffort: worker.takesEffort(agents: appState.agents), approvesEverything: $draft.approvesEverything
                )
            } bottom: {
                Button("Done") { navigator.back() }.buttonStyle(.pill())
            }
        }
        .screen()
    }
}

/// Picks a model for a new session. Nothing loads yet, that happens with the first message.
struct ModelForNewScreen: View {
    @ObservedObject var draft: NewSessionDraft
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var asked: ModelInfo?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "Model")
            ScreenPage {
                WorkerPicker(worker: draft.worker ?? appState.suggestedWorker) { model in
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
        .task { await appState.lookForAgents() }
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
            ScreenHead(title: "Choose a folder")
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
                            Text("No folders in here.")
                                .type(.small)
                                .foregroundStyle(HG.muted)
                                .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
                                .overlay(alignment: .top) { Rule() }
                        }
                        if !place.quickPaths.isEmpty {
                            SectionLabel("Other places").padding(.top, 26).padding(.bottom, 8)
                            ForEach(place.quickPaths) { quick in
                                row(quick.name, note: PathWords.short(quick.path)) { go(to: quick.path) }
                            }
                        }
                    }
                    if let problem { ProblemText(problem).padding(.top, 16) }
                    if place == nil, isLoading {
                        HStack(spacing: 12) {
                            StatusMark(kind: .working)
                            Text("Looking at the folders").type(.small).foregroundStyle(HG.muted)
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
