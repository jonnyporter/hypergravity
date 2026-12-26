import Foundation

/// An external agent can ask a question without creating a session.
struct ExternalAgentRequest: Decodable, Equatable, Identifiable, Sendable {
    enum Kind: String, Decodable, Sendable {
        case askPerson = "ask_person"
        case bringIn = "bring_in"
    }

    let id: String
    let kind: Kind
    let projectPath: String
    let sessionID: String?
    let prompt: String
    let options: [String]
    let message: String?
    let status: String
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id, kind, prompt, options, message, status
        case projectPath = "project_path"
        case sessionID = "session_id"
        case createdAt = "created_at"
    }

    enum Reply: Sendable {
        case answer(String), approve, reject
    }

    struct Result: Decodable, Sendable {
        let id: String
        let kind: Kind
        let status: String
        let answer: String?
        let started: Bool?
    }
}

extension APIClient {
    @discardableResult
    func resolveExternal(_ request: ExternalAgentRequest, with reply: ExternalAgentRequest.Reply) async throws -> ExternalAgentRequest.Result {
        let path = try Self.safePathSegment(request.id, under: "/api/agents/mcp/requests")
        let body: [String: String]
        let status: String
        switch (request.kind, reply) {
        case let (.askPerson, .answer(text)):
            body = ["answer": text]
            status = "answered"
        case (.bringIn, .approve) where request.sessionID?.isEmpty == false:
            body = ["decision": "approve"]
            status = "approved"
        case (.bringIn, .reject):
            body = ["decision": "reject"]
            status = "rejected"
        default:
            throw APIError.invalidURL(path)
        }
        let result: ExternalAgentRequest.Result = try await send(method: "POST", path: path, body: body, timeout: 30)
        guard result.id == request.id, result.kind == request.kind, result.status == status,
              status != "approved" || result.started == true else {
            throw APIError.decodingError(Copy.Screen.labelTheReplyDidNotMatchThisRequest) // words: draft
        }
        return result
    }
}
