import SwiftUI

/// Who works: a model on this Mac, or Claude Code, Codex or Antigravity with one of theirs, how
/// long it thinks and how much it can keep in mind.
struct WorkerChoice: View {
    @Environment(AppModel.self) private var app

    let worker: Worker?
    /// While it works, only a model of the same agent can take over.
    var isWorking = false
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    let onChoose: (Worker) -> Void

    @State private var fieldArea = LengthFieldArea()

    var body: some View {
        ChoiceButton(
            choice: .worker, title: worker.map(app.name) ?? "No model",
            short: worker.flatMap { $0.shortName(models: app.models, agents: app.agents) }, label: Copy.Box.worker, width: 400
        ) { close in
            VStack(alignment: .leading, spacing: 20) {
                WorkerList(worker: worker, isWorking: isWorking, close: close) { chosen in
                    onChoose(chosen)
                    close()
                }
                .ignoresLengthFieldCommit()
                let efforts = chosenEfforts
                if !efforts.isEmpty {
                    EffortChooser(options: efforts, effort: $effort)
                }
                // The other agents look after their own memory.
                if worker?.isLocal ?? true {
                    let model = worker.flatMap { chosen in app.models.first { $0.id == chosen.modelID } }
                    ContextChooser(context: $context, scale: ContextScale(model))
                }
            }
            .lengthFieldScope(fieldArea)
        }
    }

    private var chosenEfforts: [ReasoningEffort] {
        guard let worker else { return [] }
        if !worker.isLocal, app.agents.first(where: { $0.id == worker.agentID })?.problem != nil {
            return []
        }
        return worker.efforts(models: app.models, agents: app.agents, localEfforts: app.modelEfforts)
    }
}

private struct WorkerList: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let worker: Worker?
    let isWorking: Bool
    let close: () -> Void
    let onChoose: (Worker) -> Void

    /// Whose models are shown.
    @State private var shown: String?

    var body: some View {
        let place = shown ?? worker?.agentID ?? Worker.local
        VStack(alignment: .leading, spacing: 10) {
            if !app.agents.isEmpty {
                SegmentRow(
                    label: "Agent",
                    options: [Worker.local] + app.agents.map(\.id),
                    selection: Binding(get: { place }, set: { shown = $0 })
                ) { id in id == Worker.local ? "This Mac" : AgentInfo.name(of: id, in: app.agents) }
            }
            if isWorking, place != worker?.agentID {
                Text("You can switch agents after this work finishes.")
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Group {
                if let agent = app.agents.first(where: { $0.id == place }) {
                    AgentModels(agent: agent, worker: worker, onChoose: onChoose)
                        .id(agent.id)
                } else {
                    local
                }
            }
            .disabled(isWorking && place != worker?.agentID)
        }
        .task { await app.watchAgents() }
    }

    private var localNotice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: app.models.count,
            places: app.modelPlaces,
            usesLMStudio: app.usesLMStudio,
            lmStudioOnline: app.status?.lmStudioOnline ?? true,
            isLooking: app.modelsWork?.isLooking ?? false,
            hasLoaded: app.modelsWork?.hasLoaded ?? false,
            device: .mac
        )
    }

    /// An empty list and a closed LM Studio need different things.
    private func emptyText(fallback: String) -> String {
        guard app.usesLMStudio else { return fallback }
        switch app.modelServer {
        case .notInstalled, .closed, .farAway:
            let words = MacSentence(app)
            return SentenceWords.joined([words.title, words.note])
        case .unknown, .noModels, .noneLoaded, .ready:
            return fallback
        }
    }

    @ViewBuilder
    private var local: some View {
        let notice = localNotice
        if notice.hasPlaceIssues {
            ModelPlacesNoticeView(notice: notice) {
                Outside.openPrivacyFilesAndFolders()
            }
        }
        if app.models.isEmpty {
            if let empty = notice.emptyLine {
                Text(emptyText(fallback: empty))
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(app.models) { model in
                        MacChoiceRow(
                            title: model.displayName,
                            note: !model.loaded ? model.fitText
                                : app.memory?.isModelMostlyOnDisk == true ? "Loaded, first reply takes longer" : "Loaded, ready now",
                            isOn: worker?.isLocal == true && model.id == worker?.modelID,
                            trailing: model.sizeText,
                            hasRule: model.id != app.models.first?.id
                        ) { onChoose(Worker(modelID: model.id)) }
                        .disabled(!model.fitsInMemory && !model.loaded)
                    }
                }
            }
            .frame(maxHeight: 280)
            .scrollBounceBehavior(.basedOnSize)
        }
        if !window.isSingle {
            Rule()
            Button("Models and memory") {
                close()
                window.showMac()
            }
            .buttonStyle(.macQuiet())
        }
    }
}

/// The models of one agent, or why it cannot work yet.
private struct AgentModels: View {
    @Environment(AppModel.self) private var app

    let agent: AgentInfo
    let worker: Worker?
    let onChoose: (Worker) -> Void

    @State private var showsOlder: Bool

    init(agent: AgentInfo, worker: Worker?, onChoose: @escaping (Worker) -> Void) {
        self.agent = agent
        self.worker = worker
        self.onChoose = onChoose
        _showsOlder = State(initialValue: agent.usesOlderModel(for: worker))
    }

    var body: some View {
        Group {
            if agent.state != .ready {
                AgentSetup(
                    agent: agent,
                    signIn: { await app.signIn(to: agent.id) },
                    stop: { await app.stopSigningIn(to: agent.id) },
                    lookAgain: { await app.lookForAgents() }
                )
                .padding(.vertical, 8)
            } else {
                let sections = agent.modelSections
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(sections.current) { model in
                            MacChoiceRow(
                                title: model.name,
                                isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                                trailing: agent.trailingWord(for: model),
                                isTrailingMono: false,
                                hasRule: model.id != sections.current.first?.id
                            ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                        }
                        if sections.hasOlder {
                            Button { showsOlder.toggle() } label: {
                                HStack(spacing: 8) {
                                    Text(Copy.Models.olderVersions)
                                        .type(.macNote)
                                        .foregroundStyle(HG.dim)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                    Chevron(direction: showsOlder ? .up : .down, width: 7, lineWidth: 1.4)
                                        .foregroundStyle(HG.dim)
                                }
                                .padding(.vertical, 7)
                                .frame(minHeight: 34)
                                .overlay(alignment: .top) { if !sections.current.isEmpty { Rule() } }
                            }
                            .buttonStyle(.row)
                            .accessibilityElement(children: .combine)
                            .accessibilityValue(showsOlder ? Copy.Files.isOpen : Copy.Files.isClosed)
                            if showsOlder {
                                ForEach(sections.older) { model in
                                    MacChoiceRow(
                                        title: model.name,
                                        isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                                        trailing: agent.trailingWord(for: model),
                                        isTrailingMono: false,
                                        hasRule: true
                                    ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                                }
                            }
                        }
                    }
                }
                .frame(maxHeight: 280)
                .scrollBounceBehavior(.basedOnSize)
                Rule()
                VStack(alignment: .leading, spacing: 4) {
                    Text(AgentInfo.note(agent.name)).padding(.bottom, agent.usage.isEmpty ? 0 : 6)
                    ForEach(agent.usage, id: \.name) { usage in Text(usage.words()).foregroundStyle(HG.ink) }
                    ForEach(agent.notes, id: \.self) { note in Text.marked(note, code: Sized.mono, HG.muted) }
                }
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            }
        }
        .onChange(of: worker) { _, next in
            if agent.usesOlderModel(for: next) { showsOlder = true }
        }
        .onChange(of: agent.models) { _, _ in
            if agent.usesOlderModel(for: worker) { showsOlder = true }
        }
    }
}
