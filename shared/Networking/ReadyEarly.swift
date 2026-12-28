import SwiftUI

/// The message somebody types right now, as far as the helper needs it to get a model on the Mac ready.
/// See `POST /api/models/ready` in docs/plan/models.md and docs/plan/agents.md.
struct ComingMessage: Encodable, Equatable, Sendable {
    var sessionID: String?
    var readyID: String?
    var agentID: String?
    var sandbox: SandboxPolicy?
    var bypass: Bool?
    var fast: Bool?
    var autoApprove: Bool?
    var cancel: Bool?
    var live: Bool?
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
    init?(
        worker: Worker?, folder: String, mode: AgentMode, effort: ReasoningEffort, contextLength: Int,
        readyID: String? = nil, sandbox: SandboxPolicy = .workspace, fast: Bool = false, autoApprove: Bool = false
    ) {
        guard let worker, worker.isOnThisMac else { return nil }
        if !worker.isLocal {
            guard let readyID, ["codex", "claude", "antigravity"].contains(worker.agentID) else { return nil }
            self.readyID = readyID
            agentID = worker.agentID
            self.sandbox = sandbox
            bypass = mode == .bypass
            self.fast = fast
            self.autoApprove = autoApprove
        }
        modelID = worker.modelID
        workspacePath = folder
        agentMode = mode.wire
        self.effort = effort
        self.contextLength = contextLength
    }

    enum CodingKeys: String, CodingKey {
        case sessionID = "session_id"
        case readyID = "ready_id"
        case agentID = "agent_id"
        case sandbox = "sandbox_policy"
        case autoApprove = "auto_approve"
        case bypass, fast, cancel, live
        case modelID = "model_id"
        case workspacePath = "workspace_path"
        case agentMode = "agent_mode"
        case effort = "reasoning_effort"
        case contextLength = "context_length"
    }
}

private struct ReadyAnswer: Decodable { let state: String }

protocol ReadyClient: Sendable {
    func getModelReady(for message: ComingMessage) async throws -> String
}

extension APIClient: ReadyClient {
    /// Tells the helper what to prepare. Older helpers can only load local models.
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

    mutating func tells(_ message: ComingMessage?, text: String, speaking: Bool = false, now: Date = Date()) -> ComingMessage? {
        guard let message, speaking || text.contains(where: { !$0.isWhitespace }) else { return nil }
        guard message != told || now.timeIntervalSince(toldAt) >= Self.again else { return nil }
        told = message
        toldAt = now
        return message
    }
}

/// Keep changes and dismissal in order even if the first request is already on the wire.
@MainActor
final class MessagePreparation {
    private var early = ReadyEarly()
    private var sent: (ComingMessage, any ReadyClient)?
    private var delay: Task<Void, Never>?
    private var sending: Task<Void, Never>?

    func tell(_ message: ComingMessage?, text: String, speaking: Bool = false, client: (any ReadyClient)?) {
        if let id = early.told?.readyID, id != message?.readyID { close() }
        let launching = message?.live == true && message?.readyID != nil
        if !speaking && !launching && text.isEmpty { return sendingMessage() }
        guard let client, let next = early.tells(message, text: text, speaking: speaking || launching) else { return }
        delay?.cancel()
        if next.live == true {
            sent = (next, client)
            send(next, to: client)
            return
        }
        delay = Task { [weak self] in
            // Somebody may still be on the way through the list of models.
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled else { return }
            self?.sent = (next, client)
            self?.send(next, to: client)
        }
    }

    func sendingMessage() {
        // A quick Send can beat the delay. Do not start a second program afterwards.
        delay?.cancel()
        if sent == nil { early = ReadyEarly() }
    }

    func close() {
        delay?.cancel()
        if let (message, client) = sent, message.readyID != nil {
            var stop = message
            stop.cancel = true
            send(stop, to: client)
        }
        early = ReadyEarly()
        sent = nil
    }

    private func send(_ next: ComingMessage, to client: any ReadyClient) {
        let previous = sending
        sending = Task {
            await previous?.value
            _ = try? await client.getModelReady(for: next)
        }
    }
}

private struct GetsReadyWhileTyping: ViewModifier {
    let message: ComingMessage?
    let text: String
    let client: APIClient?
    @State private var preparation = MessagePreparation()

    func body(content: Content) -> some View {
        content
            .onChange(of: text) { preparation.tell(message, text: text, client: client) }
            .onChange(of: message) { preparation.tell(message, text: text, client: client) }
            .onDisappear { preparation.close() }
    }
}

extension View {
    /// A model on the Mac gets ready for the message while it is being written.
    func getsModelReady(for message: ComingMessage?, text: String, client: APIClient?) -> some View {
        modifier(GetsReadyWhileTyping(message: message, text: text, client: client))
    }
}
