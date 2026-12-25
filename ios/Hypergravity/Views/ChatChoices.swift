import SwiftUI

/// What an open session works with. Every choice counts from the next step on.
struct ChatChoicesScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "More choices")
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let problem = chat.socket.lastError {
                        NoticeLine(text: problem, isProblem: true) { chat.socket.lastError = nil }
                            .padding(.horizontal, Space.side)
                    }
                    WorkChoices(
                        sandbox: binding(chat.session.sandboxPolicy) { SessionChanges(sandbox: $0) },
                        effort: binding(chat.session.reasoningEffort) { SessionChanges(effort: $0) },
                        context: binding(ContextLengthOption.nearest(to: chat.session.contextLength)) {
                            SessionChanges(context: $0.rawValue)
                        },
                        isLocal: chat.session.worker.isLocal,
                        takesEffort: chat.session.worker.takesEffort(agents: appState.agents),
                        approvesEverything: binding(chat.session.autoApprove) { SessionChanges(approvesEverything: $0) },
                        isNew: false
                    )
                    VStack(alignment: .leading, spacing: 0) {
                        SectionLabel("This session").padding(.top, 26).padding(.bottom, 8)
                        link("Model", appState.name(chat.session.worker), to: .chatModels(chat))
                        if let original = chat.session.copyOf {
                            LinkRowLabel(title: "Works in a copy of its own", note: "Made from \(PathWords.short(original))", hasArrow: false)
                                .accessibilityElement(children: .combine)
                        } else {
                            link("Folder", PathWords.short(chat.session.workspacePath), to: .chatFolder(chat))
                        }
                        link("What changed", "Files that are not committed yet", to: .chatChanges(chat))
                        link("Put the files back", "To how they were before a message", to: .chatRestore(chat))
                    }
                    .padding(.horizontal, Space.side)
                }
            } bottom: {
                Button("Done") { navigator.back() }.buttonStyle(.pill())
            }
        }
        .screen()
    }

    private func binding<Value: Equatable>(_ value: Value, _ change: @escaping (Value) -> SessionChanges) -> Binding<Value> {
        Binding(get: { value }, set: { new in
            if new != value { chat.choose(change(new)) }
        })
    }

    private func link(_ title: String, _ note: String, to route: Route) -> some View {
        Button { navigator.open(route) } label: { LinkRowLabel(title: title, note: note) }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
    }
}

/// Another model for an open session.
struct ChatModelsScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var asked: ModelInfo?
    @State private var context: ContextLengthOption

    init(chat: ChatModel) {
        self.chat = chat
        _context = State(initialValue: .nearest(to: chat.session.contextLength))
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "Model for this session")
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let problem = chat.socket.lastError {
                        NoticeLine(text: problem, isProblem: true) { chat.socket.lastError = nil }
                    }
                    WorkerPicker(worker: chat.session.worker, isWorking: chat.isWorking, context: $context) { asked = $0 } onChooseAgent: { worker in
                        chat.choose(SessionChanges(worker: worker))
                        navigator.back(to: { $0 == .chat(chat) })
                    }
                }
                .padding(.horizontal, Space.side)
            }
            .pullForNews {
                await appState.refreshModelsAndStatus()
                await appState.lookForAgents(again: true)
            }
        }
        .screen()
        .task { await appState.refreshModelsAndStatus() }
        .task { await appState.lookForAgents() }
        .sheet(item: $asked) { model in
            ModelSheet(appState: appState, model: model, context: context, isForSession: true) { choice in
                if choice == .load, !model.loaded || context.rawValue != chat.session.contextLength {
                    chat.loadModel(id: model.id, context: context.rawValue)
                    navigator.replaceTop(with: .chatLoading(chat))
                } else {
                    chat.choose(SessionChanges(context: context.rawValue, worker: Worker(modelID: model.id)))
                    navigator.back(to: { $0 == .chat(chat) })
                }
            }
        }
    }
}

/// A model on its way into memory for this session.
struct ChatLoadingScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var wantedID: String?
    @State private var canStop = false
    @State private var isStopping = false

    var body: some View {
        let id = chat.wantedModel?.id ?? wantedID ?? chat.session.modelID
        let name = appState.displayName(for: id)
        let progress = ModelLoad.real(chat.socket.modelLoadProgress?.progress)
        let model = appState.models.first { $0.id == id }
        VStack(spacing: 0) {
            ScreenHead(title: chat.session.title, isQuiet: true)
            LoadingPage(
                title: chat.loadProblem == nil ? "Loading \(name)" : "\(name) did not load",
                note: LoadingPage.amount(progress, of: model) + "The session goes on with it once it is loaded.",
                progress: progress,
                problem: chat.loadProblem,
                isCovered: navigator.path.last != .chatLoading(chat),
                button: chat.loadProblem == nil && canStop ? (isStopping ? "Stopping" : "Cancel") : "Back"
            ) {
                guard chat.loadProblem == nil, canStop else { return leave() }
                isStopping = true
                Task {
                    let stopped = (try? await chat.client.stopLoading()) == true
                    isStopping = false
                    if stopped { leave() }
                }
            }
        }
        .screen()
        .onAppear {
            wantedID = chat.wantedModel?.id
            if chat.wantedModel == nil, chat.loadProblem == nil { leave() }
        }
        .onChange(of: chat.wantedModel?.id) { _, id in
            if id == nil, chat.loadProblem == nil { leave() }
        }
        .task {
            // Only newer helpers can stop a load, and only once it runs.
            while !Task.isCancelled, !canStop {
                do {
                    canStop = try await chat.client.fetchLoading() != nil
                } catch let error as APIError where error.isUnknownCall {
                    return
                } catch {}
                try? await Task.sleep(for: .milliseconds(700))
            }
        }
        .onDisappear { chat.forgetLoadProblem() }
    }

    private func leave() {
        if navigator.path.last == .chatLoading(chat) { navigator.back(to: { $0 == .chat(chat) }) }
    }
}
