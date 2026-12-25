import SwiftUI

/// What a new session will be started with. Shared by the screens that set it.
@MainActor
final class NewSessionDraft: ObservableObject, Hashable {
    @Published var folder: String?
    @Published var mode: AgentMode = .agent
    /// `nil` follows whatever model is loaded.
    @Published var modelID: String?
    @Published var sandbox: SandboxPolicy = .workspace
    @Published var effort: ReasoningEffort = .medium
    @Published var context: ContextLengthOption = .k32
    @Published var approvesEverything = false

    nonisolated static func == (lhs: NewSessionDraft, rhs: NewSessionDraft) -> Bool { lhs === rhs }
    nonisolated func hash(into hasher: inout Hasher) { hasher.combine(ObjectIdentifier(self)) }

    /// The last few folders that were worked in, the latest first.
    static func recentFolders(_ sessions: [SessionSummary], count: Int = 3) -> [String] {
        var folders: [String] = []
        for session in sessions.sorted(by: { $0.updatedAt > $1.updatedAt })
        where !folders.contains(session.workspacePath) {
            folders.append(session.workspacePath)
            if folders.count == count { break }
        }
        return folders
    }

    var summary: String {
        var parts = [sandbox.summary, "\(effort.word.lowercased()) effort", context.label]
        if approvesEverything { parts.append("approves everything") }
        return parts.joined(separator: ", ")
    }
}
