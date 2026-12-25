import SwiftUI

/// Who works in an open session, how long it thinks and how much it can keep in mind. Every
/// choice counts from the next step on.
struct ChatModelsScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var asked: ModelInfo?

    private var context: ContextLengthOption { .nearest(to: chat.session.contextLength) }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: "Model for this session")
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let problem = chat.socket.lastError {
                        NoticeLine(text: problem, isProblem: true) { chat.socket.lastError = nil }
                    }
                    WorkerPicker(
                        worker: chat.session.worker, isWorking: chat.isWorking,
                        effort: Binding(get: { chat.session.reasoningEffort }, set: { chat.choose(SessionChanges(effort: $0)) }),
                        context: Binding(get: { context }, set: { chat.choose(SessionChanges(context: $0.rawValue)) })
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
        .task { await appState.lookForAgents() }
        .sheet(item: $asked) { model in
            ModelSheet(appState: appState, model: model, context: context, isForSession: true) { choice in
                if choice == .load, !model.loaded {
                    chat.loadModel(id: model.id, context: context.rawValue)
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
