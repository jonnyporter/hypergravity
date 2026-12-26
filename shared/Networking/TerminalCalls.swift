import Foundation

/// Validates and builds single-segment paths. HTTP paths stay unencoded because
/// `APIClient.transfer` assigns `path` to `URLComponents.path` and encodes it once;
/// WebSocket paths are percent-encoded here because `prepareTransport` and `MacChannel`
/// forward them directly.
enum TerminalPath {
    private static let socketSegmentAllowed = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    )

    static func terminal(_ id: String) throws -> String {
        "/api/terminals/\(try ProjectPath.segment(id))"
    }

    static func terminalLog(_ id: String) throws -> String {
        "\(try terminal(id))/log"
    }

    static func terminalExcerpt(_ id: String) throws -> String {
        "\(try terminal(id))/excerpt"
    }

    static func terminalSocket(_ id: String) throws -> String {
        let segment = try ProjectPath.segment(id)
        guard let encoded = segment.addingPercentEncoding(withAllowedCharacters: socketSegmentAllowed),
              !encoded.isEmpty else {
            throw APIError.invalidURL("/ws/terminal/\(id)")
        }
        return "/ws/terminal/\(encoded)"
    }

    static func actionRun(_ id: String) throws -> String {
        "/api/project/actions/\(try ProjectPath.segment(id))/run"
    }

    static func sessionSetup(_ sessionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/setup"
    }

    static func sessionSetupRetry(_ sessionID: String) throws -> String {
        "\(try sessionSetup(sessionID))/retry"
    }
}

/// Terminal, project action, copy setup, and disk-space routes on the Mac helper.
protocol TerminalHelper: AnyObject, Sendable {
    func fetchTerminals(sessionID: String) async throws -> [TerminalTab]
    func createTerminal(_ request: TerminalCreateRequest) async throws -> TerminalTab
    func fetchTerminalLog(id: String, tailBytes: Int) async throws -> TerminalLogResponse
    func makeTerminalExcerpt(id: String, request: TerminalExcerptRequest) async throws -> String
    func closeTerminal(id: String, keepLog: Bool) async throws
    func fetchProjectActions(path: String) async throws -> ProjectActionsResponse
    func fetchProjectEnvDefaults(path: String) async throws -> ProjectEnvDefaults
    func addProjectAction(_ request: ProjectActionCreateRequest) async throws -> ProjectAction
    func runProjectAction(id: String, _ request: ProjectActionRunRequest) async throws -> ProjectActionRunResponse
    func fetchSessionSetup(sessionID: String) async throws -> SetupStatus
    func retrySessionSetup(sessionID: String, trustHashes: [String]?) async throws -> SetupStatus
    func fetchProjectSpace(path: String) async throws -> ProjectSpace
    func clearProjectSpace(_ request: ProjectSpaceClearRequest) async throws -> ProjectSpaceClearResponse
}

/// Transport seam shared by `APIClient` and offline tests for terminal and action routes.
protocol TerminalSender: AnyObject, Sendable {
    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response

    func sendStatus<Body: Encodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> (statusCode: Int, data: Data)
}

enum TerminalResponseValidation {
    /// Accepts 204, empty bodies, JSON null, and JSON objects for 2xx delete replies.
    static func acceptEmptyBody(statusCode: Int, data: Data) throws {
        if statusCode == 204 { return }
        let trimmed = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty || trimmed == "null" { return }
        if let parsed = try? JSONSerialization.jsonObject(with: data),
           parsed is [String: Any] || parsed is NSNull {
            return
        }
        throw APIError.decodingError("Expected an empty reply or JSON object.")
    }
}

extension TerminalHelper {
    func fetchTerminalLog(id: String) async throws -> TerminalLogResponse {
        try await fetchTerminalLog(id: id, tailBytes: 262_144)
    }

    func closeTerminal(id: String) async throws {
        try await closeTerminal(id: id, keepLog: false)
    }

    /// Treats a missing-route 404 as an older helper while rethrowing 403 and resource 404s.
    func fetchTerminalList(sessionID: String) async throws -> TerminalListResult {
        do {
            return TerminalListResult(terminals: try await fetchTerminals(sessionID: sessionID), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return TerminalListResult(terminals: [], isSupported: false)
        }
    }

    func fetchProjectActionsStatus(path: String) async throws -> ProjectActionsResult {
        do {
            return ProjectActionsResult(response: try await fetchProjectActions(path: path), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return ProjectActionsResult(response: nil, isSupported: false)
        }
    }

    func fetchProjectSpaceStatus(path: String) async throws -> ProjectSpaceResult {
        do {
            return ProjectSpaceResult(space: try await fetchProjectSpace(path: path), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return ProjectSpaceResult(space: nil, isSupported: false)
        }
    }

    func fetchSessionSetupStatus(sessionID: String) async throws -> SetupStatusResult {
        do {
            return SetupStatusResult(status: try await fetchSessionSetup(sessionID: sessionID), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return SetupStatusResult(status: nil, isSupported: false)
        }
    }
}

private struct EmptyTerminalBody: Encodable {}

extension TerminalHelper where Self: TerminalSender {
    func fetchTerminals(sessionID: String) async throws -> [TerminalTab] {
        let answer: TerminalListResponse = try await send(
            method: "GET",
            path: "/api/terminals",
            queryItems: [URLQueryItem(name: "session", value: sessionID)],
            timeout: 15
        )
        return answer.terminals
    }

    func createTerminal(_ request: TerminalCreateRequest) async throws -> TerminalTab {
        try await send(method: "POST", path: "/api/terminals", queryItems: [], body: request, timeout: 20)
    }

    func fetchTerminalLog(id: String, tailBytes: Int) async throws -> TerminalLogResponse {
        try await send(
            method: "GET",
            path: try TerminalPath.terminalLog(id),
            queryItems: [URLQueryItem(name: "tail_bytes", value: String(max(1, tailBytes)))],
            timeout: 20
        )
    }

    func makeTerminalExcerpt(id: String, request: TerminalExcerptRequest) async throws -> String {
        let answer: TerminalExcerptResponse = try await send(
            method: "POST",
            path: try TerminalPath.terminalExcerpt(id),
            queryItems: [],
            body: request,
            timeout: 20
        )
        return answer.text
    }

    func closeTerminal(id: String, keepLog: Bool) async throws {
        let (statusCode, data) = try await sendStatus(
            method: "DELETE",
            path: try TerminalPath.terminal(id),
            queryItems: [URLQueryItem(name: "keep_log", value: keepLog ? "true" : "false")],
            body: EmptyTerminalBody(),
            timeout: 20
        )
        guard (200...299).contains(statusCode) else {
            throw APIClient.statusError(statusCode, data)
        }
        try TerminalResponseValidation.acceptEmptyBody(statusCode: statusCode, data: data)
    }

    func fetchProjectActions(path: String) async throws -> ProjectActionsResponse {
        try await send(
            method: "GET",
            path: "/api/project/actions",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 20
        )
    }

    func fetchProjectEnvDefaults(path: String) async throws -> ProjectEnvDefaults {
        try await send(
            method: "GET",
            path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 20
        )
    }

    func addProjectAction(_ request: ProjectActionCreateRequest) async throws -> ProjectAction {
        try await send(method: "POST", path: "/api/project/actions", queryItems: [], body: request, timeout: 20)
    }

    func runProjectAction(id: String, _ request: ProjectActionRunRequest) async throws -> ProjectActionRunResponse {
        try await send(
            method: "POST",
            path: try TerminalPath.actionRun(id),
            queryItems: [],
            body: request,
            timeout: 60
        )
    }

    func fetchSessionSetup(sessionID: String) async throws -> SetupStatus {
        try await send(
            method: "GET",
            path: try TerminalPath.sessionSetup(sessionID),
            queryItems: [],
            timeout: 20
        )
    }

    func retrySessionSetup(sessionID: String, trustHashes: [String]?) async throws -> SetupStatus {
        try await send(
            method: "POST",
            path: try TerminalPath.sessionSetupRetry(sessionID),
            queryItems: [],
            body: SetupRetryRequest(trustHashes: trustHashes),
            timeout: 60
        )
    }

    func fetchProjectSpace(path: String) async throws -> ProjectSpace {
        try await send(
            method: "GET",
            path: "/api/project/space",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 30
        )
    }

    func clearProjectSpace(_ request: ProjectSpaceClearRequest) async throws -> ProjectSpaceClearResponse {
        try await send(
            method: "POST",
            path: "/api/project/space/clear",
            queryItems: [],
            body: request,
            timeout: 60
        )
    }
}

extension APIClient: TerminalSender, TerminalHelper {}
