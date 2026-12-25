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

    var body: some View {
        ChoiceButton(title: worker.map(app.name) ?? "No model", short: worker.flatMap { $0.shortName(models: app.models, agents: app.agents) }, label: "Model", width: 400) { close in
            VStack(alignment: .leading, spacing: 20) {
                WorkerList(worker: worker, isWorking: isWorking, close: close) { chosen in
                    onChoose(chosen)
                    close()
                }
                if worker?.takesEffort(agents: app.agents) ?? true {
                    VStack(alignment: .leading, spacing: 8) {
                        MacLabel("How long it thinks")
                        SegmentRow(label: "How long it thinks", options: ReasoningEffort.allCases, selection: $effort) { $0.word }
                    }
                }
                // The other agents look after their own memory.
                if worker?.isLocal ?? true { ContextChoice(context: $context) }
            }
        }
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
                    label: "Who works",
                    options: [Worker.local] + app.agents.map(\.id),
                    selection: Binding(get: { place }, set: { shown = $0 })
                ) { id in id == Worker.local ? "This Mac" : AgentInfo.name(of: id, in: app.agents) }
            }
            if isWorking, place != worker?.agentID {
                Text("Another agent can take over once the work that is under way has ended.")
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Group {
                if let agent = app.agents.first(where: { $0.id == place }) {
                    AgentModels(agent: agent, worker: worker, onChoose: onChoose)
                } else {
                    local
                }
            }
            .disabled(isWorking && place != worker?.agentID)
        }
    }

    @ViewBuilder
    private var local: some View {
        if app.models.isEmpty {
            Text("LM Studio has no models here yet.").type(.macRow).foregroundStyle(HG.muted)
        } else {
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(app.models) { model in
                        MacChoiceRow(
                            title: model.displayName,
                            note: !model.loaded ? model.fitText
                                : app.memory?.isModelMostlyOnDisk == true ? "Loaded, but the first answer takes longer" : "Loaded, ready at once",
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

    @State private var isLooking = false

    var body: some View {
        if let problem = agent.problem {
            VStack(alignment: .leading, spacing: 12) {
                Text(problem)
                    .type(.macBody)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                if agent.state != .checking {
                    Button(isLooking ? "Looking" : "Look again") {
                        isLooking = true
                        Task {
                            await app.lookForAgents()
                            isLooking = false
                        }
                    }
                    .buttonStyle(.macPill(isFilled: false))
                    .disabled(isLooking)
                }
            }
            .padding(.vertical, 8)
        } else {
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(agent.models) { model in
                        MacChoiceRow(
                            title: model.name,
                            note: model.id == agent.defaultModel && model.id != Worker.anyModel ? "Its first choice" : nil,
                            isOn: worker.map { agent.uses(model, for: $0) } ?? false,
                            hasRule: model.id != agent.models.first?.id
                        ) { onChoose(Worker(agentID: agent.id, modelID: model.id)) }
                    }
                }
            }
            .frame(maxHeight: 280)
            .scrollBounceBehavior(.basedOnSize)
            Rule()
            VStack(alignment: .leading, spacing: 4) {
                Text(AgentInfo.note(agent.name))
                ForEach(agent.usage, id: \.name) { usage in Text(usage.words()).foregroundStyle(HG.ink) }
            }
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
        }
    }
}
