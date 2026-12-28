import SwiftUI

/// What a new session will be started with. Shared by the screens that set it.
@MainActor
final class NewSessionDraft: ObservableObject, Hashable {
    let readyID = UUID().uuidString
    private var changing = false
    /// The words go along to another folder.
    private var isMoving = false
    private let epoch = MessageDrafts.shared.generation
    @Published var prompt = "" { didSet { save() } }
    @Published var pictures: [String] = [] { didSet { save() } }

    init(mode: AgentMode? = nil) {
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
            guard folder != oldValue, !isMoving else { return }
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
    /// `nil` follows what is set for new sessions.
    @Published var mode: AgentMode?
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

    /// The folder for what stands in the box. The words go along, and the ones that waited there change places with them.
    func work(in path: String) {
        let old = folder
        guard path != old else { return }
        guard !(prompt.isEmpty && pictures.isEmpty) else { return folder = path }
        let there = MessageDrafts.shared[MessageDrafts.project(path)]
        isMoving = true
        folder = path
        isMoving = false
        MessageDrafts.shared.put(MessageDrafts.project(old), there?.text ?? "", there?.pictures ?? [])
        save()
    }

    /// The message has arrived. What was written since then stays.
    func letGo(of message: QueuedStart.Draft) {
        if prompt == message.text { prompt = "" }
        if pictures == message.pictures { pictures = [] }
        (source, projectWarning) = (nil, nil)
    }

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
