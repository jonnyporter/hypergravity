import Foundation

/// Commits, pushes and pull requests of one session, for the view that shows them.
@MainActor
final class GitWork: ObservableObject {
    enum Step: Equatable, Sendable { case commit, push, branch, pullRequest, bringBack }

    @Published private(set) var state: GitState?
    /// What is under way.
    @Published private(set) var step: Step?
    /// What was done last, in words.
    @Published private(set) var news: String?
    @Published var problem: String?
    /// The line for the next commit.
    @Published var message = ""

    let sessionID: String
    private let client: APIClient

    init(sessionID: String, client: APIClient) {
        self.sessionID = sessionID
        self.client = client
    }

    var isBusy: Bool { step != nil }

    func look() async {
        // Without the pull request first. GitHub may take a moment.
        guard let quick = try? await client.fetchGit(sessionID: sessionID) else { return }
        if state?.pullRequest == nil || state?.branch != quick.branch { state = quick }
        guard quick.canOpenPullRequest, let whole = try? await client.fetchGit(sessionID: sessionID, withPullRequest: true) else {
            state = quick
            return
        }
        state = whole
    }

    /// `true` when it is committed, whether or not it could be pushed as well.
    @discardableResult
    func commit(thenPush push: Bool) async -> Bool {
        let words = message
        let commits = state?.lastCommit
        let completed = await run(.commit) {
            let answer = try await self.client.commit(sessionID: self.sessionID, message: words, push: push)
            return answer.pushed == nil ? Copy.GitResult.committed : Copy.GitResult.committedAndPushed
        }
        let isCommitted = completed || (problem != nil && state?.lastCommit != commits)
        if isCommitted { message = "" }
        return isCommitted
    }

    func push() async {
        await run(.push) {
            try await self.client.push(sessionID: self.sessionID)
            return Copy.Screen.labelPushed
        }
    }

    func bringBack() async {
        await run(.bringBack) { Copy.GitResult.mergedInto("\(try await self.client.bringBack(sessionID: self.sessionID))") }
    }

    @discardableResult
    func makeBranch(_ name: String) async -> Bool {
        await run(.branch) {
            Copy.GitResult.switchedTo("\(try await self.client.makeBranch(sessionID: self.sessionID, name: name))")
        }
    }

    @discardableResult
    func openPullRequest(title: String, body: String, isDraft: Bool) async -> GitState.PullRequest? {
        var made: GitState.PullRequest?
        await run(.pullRequest) {
            made = try await self.client.openPullRequest(sessionID: self.sessionID, title: title, body: body, isDraft: isDraft)
            return nil
        }
        return made
    }

    @discardableResult
    private func run(_ step: Step, _ work: @escaping () async throws -> String?) async -> Bool {
        guard self.step == nil else { return false }
        self.step = step
        problem = nil
        news = nil
        do {
            news = try await work()
        } catch {
            if error.isCancellation {
                self.step = nil
                return false
            }
            problem = error.localizedDescription
        }
        await look()
        self.step = nil
        return problem == nil
    }

    // MARK: - Words

    /// Where a message for a commit starts from. A title that was cut says so with dots, a commit should not.
    static func firstMessage(from title: String) -> String {
        title.trimmingCharacters(in: CharacterSet(charactersIn: ".\u{2026} "))
    }

    /// "main, up to date" and the like: where a commit lands.
    static func place(_ state: GitState) -> String {
        guard let branch = state.branch else { return Copy.Screen.labelNoBranch }
        return state.isOwnCopy ? Copy.GitResult.onInASeparateCopy("\(branch)") : Copy.GitResult.on("\(branch)")
    }
}

/// Putting the files back to before a message: what it would change, and then doing it.
@MainActor
final class RestoreWork: ObservableObject {
    enum Phase: Equatable {
        case looking
        case ready(Restore)
        case working
        case done(Restore)
        case undone
        /// What did not work, and why.
        case failed(Attempt, String)

        init(_ restore: Restore, after attempt: Attempt) {
            // A partial restore still needs its Undo button.
            if let problem = restore.problem, attempt != .goingBack || restore.files.isEmpty {
                self = .failed(attempt, problem)
                return
            }
            switch attempt {
            case .looking: self = .ready(restore)
            case .goingBack: self = .done(restore)
            case .undoing: self = .undone
            }
        }
    }

    enum Attempt: Equatable, Sendable { case looking, goingBack, undoing }

    @Published private(set) var phase: Phase = .looking
    private let sessionID: String
    private let messageID: String
    private let client: APIClient

    init(sessionID: String, messageID: String, client: APIClient) {
        self.sessionID = sessionID
        self.messageID = messageID
        self.client = client
    }

    func look() async {
        await attempt(.looking) { try await self.client.lookBack(sessionID: self.sessionID, messageID: self.messageID) }
    }

    func goBack() async {
        await attempt(.goingBack) { try await self.client.goBack(sessionID: self.sessionID, messageID: self.messageID) }
    }

    func undo() async {
        await attempt(.undoing) { try await self.client.goBack(sessionID: self.sessionID, messageID: "undo") }
    }

    private func attempt(_ attempt: Attempt, _ work: () async throws -> Restore) async {
        let before = phase
        if attempt != .looking { phase = .working }
        do {
            phase = Phase(try await work(), after: attempt)
        } catch {
            phase = error.isCancellation ? before : .failed(attempt, error.localizedDescription)
        }
    }

    /// The messages one can go back to, the latest first.
    static func messages(_ all: [ChatMessage]) -> [ChatMessage] {
        all.filter { $0.role == .user || $0.role == .steer }.suffix(12).reversed()
    }
}

/// What the question about putting files back says, the same on both devices. The message and the
/// files stand below it.
struct RestoreWords: Equatable, Sendable {
    let title: String
    let note: String
    /// What puts the page away. `nil` while files are being written.
    var close: String?

    init(_ phase: RestoreWork.Phase) {
        switch phase {
        // Nothing is asked before it is known whether there is something to ask.
        case .looking: (title, note, close) = (Copy.Restore.name, Copy.Restore.looking, Copy.Screen.labelCancel)
        case let .ready(restore) where restore.files.isEmpty:
            (title, note, close) = (Copy.Restore.nothing, Copy.Restore.nothingNote, Copy.Screen.labelDone)
        case .ready: (title, note, close) = (Copy.Restore.question, Copy.Restore.before, Copy.Screen.labelCancel)
        case .working: (title, note) = (Copy.Restore.working, Copy.Restore.workingNote)
        case let .done(restore):
            if let problem = restore.problem {
                (title, note, close) = (Copy.Restore.partial, problem, "Close")
            } else {
                (title, note, close) = (Copy.Restore.done, Copy.Restore.doneNote, Copy.Screen.labelDone)
            }
        case .undone: (title, note, close) = (Copy.Restore.undone, Copy.Restore.undoneNote, Copy.Screen.labelDone)
        case let .failed(attempt, problem):
            switch attempt {
            case .looking: title = Copy.Restore.couldNotLook
            case .goingBack: title = Copy.Restore.couldNotRestore
            case .undoing: title = Copy.Restore.couldNotUndo
            }
            (note, close) = (problem, Copy.Screen.labelClose)
        }
    }
}
