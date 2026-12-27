import SwiftUI

/// What a new session will be started with. Shared by the screens that set it.
@MainActor
final class NewSessionDraft: ObservableObject, Hashable {
    private var changing = false
    private let epoch = MessageDrafts.shared.generation
    @Published var prompt = "" { didSet { save() } }
    @Published var pictures: [String] = [] { didSet { save() } }

    init(mode: AgentMode = .auto) {
        self.mode = mode
        let saved = MessageDrafts.shared[MessageDrafts.project(nil)]
        prompt = saved?.text ?? ""
        pictures = saved?.pictures ?? []
    }

    private func save() {
        guard !changing, epoch == MessageDrafts.shared.generation else { return }
        MessageDrafts.shared.put(MessageDrafts.project(folder), prompt, pictures)
    }
    @Published var source: String?
    @Published var projectWarning: String?
    @Published var folder: String? {
        didSet {
            guard folder != oldValue else { return }
            if oldValue == nil && (!prompt.isEmpty || !pictures.isEmpty) {
                MessageDrafts.shared.put(MessageDrafts.project(nil), "")
                save()
                return
            }
            changing = true
            let saved = MessageDrafts.shared[MessageDrafts.project(folder)]
            prompt = saved?.text ?? ""
            pictures = saved?.pictures ?? []
            changing = false
        }
    }
    lazy var voice = VoiceControlsModel()
    @Published var mode: AgentMode
    /// `nil` follows whatever is ready.
    @Published var worker: Worker? {
        // Another one starts at the usual speed, since the faster one costs more.
        didSet { if worker != oldValue { isFast = false } }
    }
    /// The faster service of the plan, which not every model has.
    @Published var isFast = false
    @Published var ownCopy = false
    @Published var repositories = SessionRepositories()
    @Published var sandbox: SandboxPolicy = .workspace
    @Published var effort: ReasoningEffort = .medium
    @Published var context = 0
    @Published var approvesEverything = false

    nonisolated static func == (lhs: NewSessionDraft, rhs: NewSessionDraft) -> Bool { lhs === rhs }
    nonisolated func hash(into hasher: inout Hasher) { hasher.combine(ObjectIdentifier(self)) }

    /// The last few folders that were worked in, the latest first.
    static func recentFolders(_ sessions: [SessionSummary], count: Int = 3) -> [String] {
        var folders: [String] = []
        for session in sessions.sorted(by: { $0.updatedAt > $1.updatedAt })
        where !folders.contains(session.copyOf ?? session.workspacePath) {
            // A copy belongs to one session. The next one starts from the folder itself.
            let path = session.copyOf ?? session.workspacePath
            guard !WithoutProject.covers(path) else { continue }
            folders.append(path)
            if folders.count == count { break }
        }
        return folders
    }
}
