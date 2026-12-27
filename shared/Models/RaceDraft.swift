import Foundation

/// The same task for two or three models side by side, before it starts.
struct RaceDraft: Equatable, Sendable {
    static let least = 2, most = 3

    var prompt = ""
    var workers: [Worker] = []
    var effort: ReasoningEffort = .medium

    /// What the chooser goes by here.
    static let rules = ModelChoices.Rules(most: most)

    /// Everybody who could take part, each with the model they take by themselves.
    static func able(_ known: ModelChoices.Known) -> [Worker] {
        var found = known.agents.filter { $0.state == .ready }.map(\.worker)
        if let local = known.models.first(where: \.loaded) ?? known.models.first(where: \.fitsInMemory) {
            found.append(Worker(modelID: local.id))
        }
        return found
    }

    /// Whoever can't take part any more goes. The places that are left go to the one somebody works with, and then to the
    /// others who are ready.
    mutating func fill(_ known: ModelChoices.Known, first: Worker? = nil) {
        let able = Self.able(known)
        func isAble(_ worker: Worker) -> Bool {
            worker.isLocal
                ? known.models.contains { $0.id == worker.modelID && ($0.loaded || $0.fitsInMemory) }
                : able.contains { $0.agentID == worker.agentID }
        }
        workers.removeAll { !isAble($0) }
        let next = [first].compactMap { $0 }.filter { isAble($0) && $0.isOnThisMac } + able
        for worker in next where workers.count < Self.least {
            if !workers.contains(where: { $0.agentID == worker.agentID }) { workers.append(worker) }
        }
    }

    private var task: String { prompt.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// Why it can't start yet, or `nil` when it can.
    func problem(isGitRepo: Bool, isSupported: Bool = true) -> String? {
        guard isSupported else { return Copy.Workers.racesUnavailable }
        guard isGitRepo else { return Copy.Workers.raceNeedsGit }
        guard (Self.least...Self.most).contains(Set(workers).count) else { return Copy.Workers.raceNeedTwoAgents }
        return task.isEmpty ? Copy.Workers.racePromptRequired : nil
    }

    /// Each of them works in a copy of its own, so nobody has to be asked in between. Auto belongs to one session.
    func request(project: String, mode: AgentMode = .agent) -> CreateRaceRequest {
        CreateRaceRequest(
            project: project, prompt: task,
            agents: workers.map { .init(agentID: $0.agentID, modelID: $0.modelID) },
            agentMode: mode.wire == .auto ? .agent : mode, reasoningEffort: effort
        )
    }
}
