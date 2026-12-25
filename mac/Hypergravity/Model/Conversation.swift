import Foundation
import Observation

/// One session as it is open in the app: the live connection, what is being typed, and its
/// changes. It is shared, so two windows on the same session show the same.
@MainActor
@Observable
final class Conversation: Identifiable {
    let id: String
    @ObservationIgnored let socket: SessionSocket
    @ObservationIgnored let git: GitWork
    @ObservationIgnored private let client: APIClient

    /// What is in the message box. It stays when another session is chosen.
    var draft = ""
    var pictures: [String] = []

    /// How long finished steps took, where it was seen here.
    private(set) var seconds: [String: Double] = [:]
    @ObservationIgnored private var startedAt: [String: Date] = [:]

    private(set) var changes: WorkspaceChangesResponse?
    private(set) var isLoadingChanges = false
    private(set) var changesProblem: String?

    init(id: String, client: APIClient, startedAt: Date?) {
        self.id = id
        self.client = client
        git = GitWork(sessionID: id, client: client)
        socket = SessionSocket(sessionID: id, apiClient: client, initialActivityStartedAt: startedAt)
    }

    var hasDraft: Bool {
        !pictures.isEmpty || !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    /// Sends what is in the box. While it works the message goes in line, or in front with
    /// `now`. If it does not arrive, it goes back into the box.
    func send(now: Bool = false) async {
        guard hasDraft else { return }
        let text = draft
        let images = pictures
        draft = ""
        pictures = []
        let didSend: Bool
        if socket.agentState.canSteer {
            didSend = await socket.sendSteer(content: text, mode: now ? .interrupt : .queue, images: images)
        } else {
            didSend = await socket.sendMessage(content: text, images: images)
        }
        guard !didSend else { return }
        if draft.isEmpty { draft = text }
        if pictures.isEmpty { pictures = images }
    }

    /// Asks it to finish what is still open.
    func goOn() async { _ = await socket.sendMessage(content: RunEnding.goOn, images: []) }

    /// Moves a message that waits in line to the front.
    func sendNow(_ steer: QueuedSteer) async {
        await socket.cancelSteer(steerID: steer.id)
        let didSend = await socket.sendSteer(content: steer.content, mode: .interrupt, images: steer.imageDataURLs)
        if !didSend, draft.isEmpty { draft = steer.content }
    }

    /// Notes when tools begin and end. Only the last messages can still change.
    func watchSteps(now: Date = Date()) {
        for message in socket.messages.suffix(3) {
            for tool in message.toolCalls {
                let id = "STEP_\(message.id)_\(tool.id)"
                if tool.status == .running {
                    if startedAt[id] == nil { startedAt[id] = now }
                } else if let start = startedAt.removeValue(forKey: id) {
                    seconds[id] = now.timeIntervalSince(start)
                }
            }
        }
    }

    func loadChanges() async {
        guard !isLoadingChanges else { return }
        isLoadingChanges = true
        defer { isLoadingChanges = false }
        do {
            let new = try await client.fetchSessionChanges(sessionID: id)
            if new != changes { changes = new }
            changesProblem = nil
        } catch {
            guard !error.isCancellation else { return }
            changesProblem = error.localizedDescription
        }
    }

    func file(_ path: String) async throws -> WorkspaceFileContent {
        try await client.fetchSessionFile(sessionID: id, relativePath: path)
    }

    /// Lines added and removed in all files together.
    var changeTotals: (added: Int, removed: Int)? {
        guard let files = changes?.files, !files.isEmpty else { return nil }
        return files.map { FileDiff.cached($0.diff) }.reduce((0, 0)) { ($0.0 + $1.added, $0.1 + $1.removed) }
    }
}
