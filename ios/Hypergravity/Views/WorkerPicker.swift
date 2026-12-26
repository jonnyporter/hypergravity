import SwiftUI

/// Who works: the models on the Mac, or those of Claude Code, Codex or Antigravity. The screen
/// around it says what happens with the choice.
struct WorkerPicker: View {
    let worker: Worker?
    /// While it works, only a model of the same agent can take over.
    var isWorking = false
    @Binding var effort: ReasoningEffort
    @Binding var context: Int
    let onChooseLocal: (ModelInfo) -> Void
    let onChooseAgent: (Worker) -> Void

    @EnvironmentObject private var appState: AppState
    /// Whose models are shown.
    @State private var shown: String?

    var body: some View {
        let place = shown ?? worker?.agentID ?? Worker.local
        let agent = appState.agents.first { $0.id == place }
        let isBlocked = isWorking && place != worker?.agentID
        let levels = chosenEfforts
        VStack(alignment: .leading, spacing: 0) {
            if !appState.agents.isEmpty {
                SegmentRow(
                    label: "Agent",
                    options: [Worker.local] + appState.agents.map(\.id),
                    selection: Binding(get: { place }, set: { shown = $0 })
                ) { id in id == Worker.local ? "Your Mac" : AgentInfo.name(of: id, in: appState.agents) }
                    .padding(.top, 8)
                    .padding(.bottom, 14)
            }
            if !levels.isEmpty {
                EffortChooser(options: levels, effort: $effort)
                    .padding(.bottom, 14)
            }
            if isBlocked {
                Text("You can switch agents after this work finishes.")
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 14)
            }
            Group {
                if let agent {
                    AgentModelList(agent: agent, worker: worker, onChoose: onChooseAgent)
                        .id(agent.id)
                } else {
                    // The other agents look after their own memory.
                    let model = worker?.isLocal == true ? appState.models.first { $0.id == worker?.modelID } : nil
                    ContextChooser(context: $context, scale: ContextScale(model)).padding(.bottom, 14)
                    ModelList(
                        selectedID: worker?.isLocal == true ? worker?.modelID : nil,
                        disablesUnavailable: true,
                        onChoose: onChooseLocal
                    ) { _ in EmptyView() }
                }
            }
            .disabled(isBlocked)
            .opacity(isBlocked ? 0.5 : 1)
        }
    }

    private var chosenEfforts: [ReasoningEffort] {
        guard let worker else { return [] }
        if !worker.isLocal, appState.agents.first(where: { $0.id == worker.agentID })?.problem != nil {
            return []
        }
        return worker.efforts(models: appState.models, agents: appState.agents, localEfforts: appState.modelEfforts)
    }
}

/// The models of one agent, or why it cannot work yet.
private struct AgentModelList: View {
    let agent: AgentInfo
    let worker: Worker?
    let onChoose: (Worker) -> Void

    @EnvironmentObject private var appState: AppState
    @State private var showsOlder: Bool

    init(agent: AgentInfo, worker: Worker?, onChoose: @escaping (Worker) -> Void) {
        self.agent = agent
        self.worker = worker
        self.onChoose = onChoose
        _showsOlder = State(initialValue: agent.usesOlderModel(for: worker))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if agent.state != .ready {
                AgentSetup(
                    agent: agent,
                    signIn: { await appState.signIn(to: agent.id) },
                    stop: { await appState.stopSigningIn(to: agent.id) },
                    lookAgain: { await appState.lookForAgents(again: true) }
                )
                .padding(.top, 8)
            } else {
                let sections = agent.modelSections
                ForEach(sections.current) { model in
                    ChoiceRow(
                        title: model.name,
                        isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                        trailing: agent.trailingWord(for: model),
                        isTrailingMono: false,
                        hasRule: model.id != sections.current.first?.id
                    ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                }
                if sections.hasOlder {
                    Button { showsOlder.toggle() } label: {
                        HStack(spacing: 12) {
                            Text(Copy.Models.olderVersions)
                                .type(.label)
                                .foregroundStyle(HG.dim)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Chevron(direction: showsOlder ? .up : .down, width: 8, lineWidth: 1.5)
                                .foregroundStyle(HG.dim)
                        }
                        .padding(.vertical, 8)
                        .frame(minHeight: 44)
                        .overlay(alignment: .top) { if !sections.current.isEmpty { Rule() } }
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityValue(showsOlder ? Copy.Files.isOpen : Copy.Files.isClosed)
                    if showsOlder {
                        ForEach(sections.older) { model in
                            ChoiceRow(
                                title: model.name,
                                isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                                trailing: agent.trailingWord(for: model),
                                isTrailingMono: false,
                                hasRule: true
                            ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                        }
                    }
                }
                VStack(alignment: .leading, spacing: 6) {
                    Text(AgentInfo.note(agent.name))
                    ForEach(agent.usage, id: \.name) { usage in Text(usage.words()).foregroundStyle(HG.ink) }
                    ForEach(agent.notes, id: \.self) { note in Text.marked(note, code: Sized.mono, HG.muted) }
                }
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 16)
                .overlay(alignment: .top) { Rule() }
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
