import SwiftUI

/// Who works in an open session, how long it thinks and how much it can keep in mind. Every
/// choice counts from the next step on.
struct ChatModelsScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var asked: ModelInfo?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelAgentAndModel)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let problem = chat.socket.lastError {
                        NoticeLine(text: problem, isProblem: true) { chat.socket.lastError = nil }
                    }
                    SpeedChoice(session: chat.session, agents: appState.agents, working: chat.isWorking) {
                        chat.choose(SessionChanges(fast: $0))
                    }
                    WorkerPicker(
                        worker: chat.session.worker, isWorking: chat.isWorking,
                        effort: Binding(get: { chat.session.reasoningEffort }, set: { chat.choose(SessionChanges(effort: $0)) }),
                        context: Binding(get: { chat.session.contextLength }, set: { chat.choose(SessionChanges(context: $0)) })
                    ) { asked = $0 } onChooseAgent: { worker in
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
        .task(id: scenePhase) { if scenePhase == .active { await appState.watchAgents() } }
        .sheet(item: $asked) { model in
            ModelSheet(appState: appState, model: model, context: chat.session.contextLength, isForSession: true) { choice in
                if choice == .load, !model.loaded {
                    chat.loadModel(id: model.id, context: chat.session.contextLength)
                    navigator.replaceTop(with: .chatLoading(chat))
                } else {
                    chat.choose(SessionChanges(worker: Worker(modelID: model.id)))
                    navigator.back(to: { $0 == .chat(chat) })
                }
            }
        }
    }
}

/// A model on its way into memory for this session.
struct ChatLoadingScreen: View {
    @Environment(\.scenePhase) private var scenePhase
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
                title: chat.loadProblem == nil ? Copy.Screen.labelLoading("\(name)") : Copy.Screen.labelFailedToLoad("\(name)"),
                note: LoadingPage.amount(progress, of: model) + Copy.Screen.labelThisSessionWillUseItOnceLoaded,
                progress: progress,
                problem: chat.loadProblem,
                isCovered: navigator.path.last != .chatLoading(chat),
                button: chat.loadProblem == nil && canStop ? (isStopping ? Copy.Screen.labelStopping : Copy.Screen.labelCancel) : Copy.Screen.labelBack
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
        .task(id: scenePhase == .active && navigator.path.last == .chatLoading(chat)) {
            guard scenePhase == .active, navigator.path.last == .chatLoading(chat) else { return }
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
