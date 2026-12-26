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
            if isBlocked {
                Text("You can switch agents after this work finishes.")
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 14)
            }
            Group {
                if agent?.problem == nil, takesEffort(in: place) {
                    SectionLabel("Thinking effort").padding(.bottom, 6)
                    SegmentRow(label: "Thinking effort", options: ReasoningEffort.allCases, selection: $effort) { $0.word }
                        .padding(.bottom, 14)
                }
                if let agent {
                    AgentModelList(agent: agent, worker: worker, onChoose: onChooseAgent)
                } else {
                    // The other agents look after their own memory.
                    let model = worker?.isLocal == true ? appState.models.first { $0.id == worker?.modelID } : nil
                    ContextChooser(context: $context, scale: ContextScale(model)).padding(.bottom, 14)
                    ModelList(selectedID: worker?.isLocal == true ? worker?.modelID : nil, onChoose: onChooseLocal) { _ in EmptyView() }
                }
            }
            .disabled(isBlocked)
            .opacity(isBlocked ? 0.5 : 1)
        }
    }

    /// Some models do not let anyone choose.
    private func takesEffort(in place: String) -> Bool {
        guard let worker, worker.agentID == place else { return true }
        return worker.takesEffort(agents: appState.agents)
    }
}

/// The models of one agent, or why it cannot work yet.
private struct AgentModelList: View {
    let agent: AgentInfo
    let worker: Worker?
    let onChoose: (Worker) -> Void

    @EnvironmentObject private var appState: AppState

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
                ForEach(agent.models) { model in
                    ChoiceRow(
                        title: model.name,
                        note: model.id == agent.defaultModel && model.id != Worker.anyModel ? "Default" : nil,
                        isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                        hasRule: model.id != agent.models.first?.id
                    ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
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
    }
}
