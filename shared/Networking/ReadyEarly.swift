import SwiftUI

/// The message somebody types right now, as far as the helper needs it to get a model on the Mac ready.
/// See `POST /api/models/ready` in docs/plan/models.md.
struct ComingMessage: Encodable, Equatable, Sendable {
    var sessionID: String?
    var modelID = ""
    var workspacePath = ""
    var agentMode = AgentMode.agent
    var effort = ReasoningEffort.medium
    var contextLength = 0

    /// The next message of a session. Nil when another agent works there, or another computer.
    init?(in session: SessionSummary) {
        guard session.worker.isLocal, session.worker.isOnThisMac else { return nil }
        sessionID = session.id
        modelID = session.modelID
        contextLength = session.contextLength
        effort = session.reasoningEffort
        agentMode = session.agentMode.wire
    }

    /// The first message of a new session.
    init?(worker: Worker?, folder: String, mode: AgentMode, effort: ReasoningEffort, contextLength: Int) {
        guard let worker, worker.isLocal, worker.isOnThisMac else { return nil }
        modelID = worker.modelID
        workspacePath = folder
        agentMode = mode.wire
        self.effort = effort
        self.contextLength = contextLength
    }

    enum CodingKeys: String, CodingKey {
        case sessionID = "session_id"
        case modelID = "model_id"
        case workspacePath = "workspace_path"
        case agentMode = "agent_mode"
        case effort = "reasoning_effort"
        case contextLength = "context_length"
    }
}

private struct ReadyAnswer: Decodable { let state: String }

extension APIClient {
    /// Says what the model does now: "loading", "reading", or nothing.
    @discardableResult
    func getModelReady(for message: ComingMessage) async throws -> String {
        let answer: ReadyAnswer = try await send(method: "POST", path: "/api/models/ready", body: message, timeout: 10)
        return answer.state
    }
}

/// When the helper hears about a message: at its first letters, and again when somebody else is to answer it
/// or when the writing goes on after a long pause.
struct ReadyEarly: Equatable {
    static let again: TimeInterval = 90

    private(set) var told: ComingMessage?
    private var toldAt = Date.distantPast

    mutating func tells(_ message: ComingMessage?, text: String, now: Date = Date()) -> ComingMessage? {
        guard let message, text.contains(where: { !$0.isWhitespace }) else { return nil }
        guard message != told || now.timeIntervalSince(toldAt) >= Self.again else { return nil }
        told = message
        toldAt = now
        return message
    }
}

private struct GetsReadyWhileTyping: ViewModifier {
    let message: ComingMessage?
    let text: String
    let client: APIClient?
    @State private var early = ReadyEarly()
    @State private var telling: Task<Void, Never>?

    func body(content: Content) -> some View {
        content
            .onChange(of: text) { tell() }
            .onChange(of: message) { tell() }
            .onDisappear { telling?.cancel() }
    }

    private func tell() {
        guard let client, let next = early.tells(message, text: text) else { return }
        telling?.cancel()
        telling = Task {
            // Somebody may still be on the way through the list of models.
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled else { return }
            // An older helper doesn't know this, and the message works without it.
            _ = try? await client.getModelReady(for: next)
        }
    }
}

extension View {
    /// A model on the Mac gets ready for the message while it is being written.
    func getsModelReady(for message: ComingMessage?, text: String, client: APIClient?) -> some View {
        modifier(GetsReadyWhileTyping(message: message, text: text, client: client))
    }
}
