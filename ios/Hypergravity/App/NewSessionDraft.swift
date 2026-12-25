import SwiftUI

/// What a new session will be started with. Shared by the screens that set it.
@MainActor
final class NewSessionDraft: ObservableObject, Hashable {
    @Published var folder: String?
    @Published var mode: AgentMode = .agent
    /// `nil` follows whatever is ready.
    @Published var worker: Worker?
    @Published var ownCopy = false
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
        where !folders.contains(session.copyOf ?? session.workspacePath) {
            // A copy belongs to one session. The next one starts from the folder itself.
            folders.append(session.copyOf ?? session.workspacePath)
            if folders.count == count { break }
        }
        return folders
    }

    func summary(isLocal: Bool) -> String {
        var parts = [sandbox.summary, "\(effort.word.lowercased()) effort"]
        if isLocal { parts.append(context.label) }
        if approvesEverything { parts.append("approves edits") }
        return parts.joined(separator: ", ")
    }
}
