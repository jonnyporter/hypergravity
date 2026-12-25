import Foundation

enum APIError: LocalizedError, Sendable {
    case notConfigured
    case invalidURL(String)
    case unauthorized
    case forbidden(String)
    case untrustedServer(String)
    case serverError(statusCode: Int, message: String)
    case networkError(String)
    case decodingError(String)

    var statusCode: Int? {
        switch self {
        case .unauthorized:
            return 401
        case .forbidden:
            return 403
        case let .serverError(statusCode, _):
            return statusCode
        default:
            return nil
        }
    }

    var isTerminalAuthOrNotFound: Bool {
        switch self {
        case .unauthorized, .forbidden, .untrustedServer:
            return true
        case let .serverError(statusCode, _):
            return statusCode == 401 || statusCode == 403 || statusCode == 404
        default:
            return false
        }
    }

    var errorDescription: String? {
        switch self {
        case .notConfigured:
            return "Not paired with a Mac yet."
        case let .invalidURL(raw):
            return "Invalid server URL: \(raw)"
        case .unauthorized:
            return "Invalid or expired token. Re-scan the Mac QR code or verify your bearer token."
        case let .forbidden(message):
            return message.isEmpty ? "Access denied by Mac server (403)." : message
        case let .untrustedServer(message):
            return message
        case let .serverError(statusCode, message):
            return "Server error (\(statusCode)): \(message)"
        case let .networkError(message):
            return "Connection failed: \(message)"
        case let .decodingError(message):
            return "Unexpected response from server: \(message)"
        }
    }
}

private struct FastAPIErrorBody: Decodable {
    let detail: String?
    let error: String?
    let message: String?
}

/// Blocks cross-host, cross-port, or cross-scheme HTTP redirects so bearer tokens
/// are never forwarded to an unintended host.
final class StrictRedirectDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        guard let originalURL = task.originalRequest?.url,
              let targetURL = request.url,
              Self.isSameOrigin(originalURL, targetURL) else {
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }

    private static func isSameOrigin(_ lhs: URL, _ rhs: URL) -> Bool {
        guard let lScheme = lhs.scheme?.lowercased(),
              let rScheme = rhs.scheme?.lowercased(),
              lScheme == rScheme,
              let lHost = lhs.host?.lowercased(),
              let rHost = rhs.host?.lowercased(),
              lHost == rHost else {
            return false
        }
        let lPort = lhs.port ?? defaultPort(for: lScheme)
        let rPort = rhs.port ?? defaultPort(for: rScheme)
        return lPort == rPort
    }

    private static func defaultPort(for scheme: String) -> Int? {
        switch scheme {
        case "https", "wss": return 443
        case "http", "ws": return 80
        default: return nil
        }
    }
}

actor APIClient {
    private var config: ConnectionConfig
    private let session: URLSession
    private let redirectDelegate: StrictRedirectDelegate
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder
    private var verifiedBaseURLs: Set<String> = []

    init(config: ConnectionConfig) {
        self.config = config
        self.redirectDelegate = StrictRedirectDelegate()
        let configuration = URLSessionConfiguration.default
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 240
        configuration.waitsForConnectivity = false
        self.session = URLSession(
            configuration: configuration,
            delegate: redirectDelegate,
            delegateQueue: nil
        )
        self.decoder = JSONDecoder()
        self.encoder = JSONEncoder()
    }

    func updateConfig(_ newConfig: ConnectionConfig) {
        let identityChanged =
            config.serverID != newConfig.serverID ||
            config.normalizedLANURL != newConfig.normalizedLANURL ||
            config.normalizedTailscaleURL != newConfig.normalizedTailscaleURL ||
            config.token != newConfig.token
        self.config = newConfig
        if identityChanged {
            verifiedBaseURLs.removeAll()
        }
    }

    func currentConfig() -> ConnectionConfig {
        config
    }

    func activeRoute() -> ActiveRoute {
        config.activeRoute
    }

    func activeBaseURL() -> String? {
        config.preferredBaseURL
    }

    // MARK: - Route Probing & Server Identity Verification

    func probeFastestRoute(timeout: TimeInterval = 3.0) async throws -> (ActiveRoute, HealthResponse) {
        let lan = config.normalizedLANURL
        let ts = config.normalizedTailscaleURL ?? ""

        var candidates: [(ActiveRoute, String)] = []
        if !lan.isEmpty { candidates.append((.lan, lan)) }
        if !ts.isEmpty { candidates.append((.tailscale, ts)) }

        guard !candidates.isEmpty else {
            throw APIError.notConfigured
        }

        if candidates.count == 1 {
            let (route, url) = candidates[0]
            let health = try await verifyRoute(baseURL: url, timeout: timeout)
            config.activeRoute = route
            return (route, health)
        }

        return try await withThrowingTaskGroup(of: (ActiveRoute, HealthResponse).self) { group in
            for (route, url) in candidates {
                group.addTask {
                    let health = try await self.verifyRoute(baseURL: url, timeout: timeout)
                    return (route, health)
                }
            }

            var lastError: Error = APIError.networkError("No verified Hypergravity server endpoints responded.")
            while let result = await group.nextResult() {
                switch result {
                case let .success(winner):
                    group.cancelAll()
                    self.config.activeRoute = winner.0
                    return winner
                case let .failure(error):
                    lastError = error
                }
            }
            throw lastError
        }
    }

    /// Probes `/health` without sending credentials and validates that the host is
    /// a Hypergravity server matching the paired `serverID` (when known).
    func verifyRoute(baseURL: String, timeout: TimeInterval = 3.0) async throws -> HealthResponse {
        guard let normalized = ConnectionConfig.validatedBaseURL(baseURL) else {
            throw APIError.invalidURL(baseURL)
        }
        let health = try await healthCheck(baseURL: normalized, timeout: timeout)

        if let expectedID = config.serverID, !expectedID.isEmpty {
            guard let actualID = health.serverID, actualID == expectedID else {
                verifiedBaseURLs.remove(normalized)
                throw APIError.untrustedServer(
                    "Host at \(normalized) does not match the paired Mac's server identity."
                )
            }
        }

        verifiedBaseURLs.insert(normalized)
        return health
    }

    func healthCheck(baseURL: String, timeout: TimeInterval = 3.0) async throws -> HealthResponse {
        guard let normalized = ConnectionConfig.validatedBaseURL(baseURL),
              let url = URL(string: "\(normalized)/health") else {
            throw APIError.invalidURL(baseURL)
        }

        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.timeoutInterval = timeout
        request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData

        let (data, response) = try await performData(request)
        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid HTTP response.")
        }
        if (300...399).contains(http.statusCode) {
            throw APIError.untrustedServer("Host at \(normalized) attempted a redirect during health check.")
        }
        guard (200...299).contains(http.statusCode) else {
            throw APIError.serverError(statusCode: http.statusCode, message: extractErrorMessage(from: data))
        }
        do {
            return try decoder.decode(HealthResponse.self, from: data)
        } catch {
            throw APIError.untrustedServer("Host at \(normalized) is not a valid Hypergravity server.")
        }
    }

    // MARK: - REST Endpoints

    func fetchStatus() async throws -> ServerStatus {
        try await send(method: "GET", path: "/api/status", timeout: 10)
    }

    func fetchModels() async throws -> [ModelInfo] {
        let response: ModelsResponse = try await send(method: "GET", path: "/api/models", timeout: 20)
        return response.models
    }

    func loadModel(modelID: String, contextLength: Int = 32768) async throws -> LoadModelResponse {
        let body = LoadModelRequest(modelID: modelID, contextLength: contextLength)
        return try await send(method: "POST", path: "/api/models/load", body: body, timeout: 240)
    }

    func unloadModels() async throws -> UnloadModelResponse {
        try await send(method: "POST", path: "/api/models/unload", timeout: 30)
    }

    func fetchWorkspaces(path: String? = nil) async throws -> WorkspaceResponse {
        var queryItems: [URLQueryItem] = []
        if let path, !path.isEmpty {
            queryItems.append(URLQueryItem(name: "path", value: path))
        }
        return try await send(method: "GET", path: "/api/workspaces", queryItems: queryItems, timeout: 15)
    }

    func fetchSessionChanges(sessionID: String) async throws -> WorkspaceChangesResponse {
        try await send(method: "GET", path: "/api/sessions/\(sessionID)/changes", timeout: 20)
    }

    func fetchSessionFile(sessionID: String, relativePath: String) async throws -> WorkspaceFileContent {
        let queryItems = [URLQueryItem(name: "path", value: relativePath)]
        return try await send(method: "GET", path: "/api/sessions/\(sessionID)/file", queryItems: queryItems, timeout: 15)
    }

    func fetchSessions() async throws -> [SessionSummary] {
        let response: SessionsResponse = try await send(method: "GET", path: "/api/sessions", timeout: 15)
        return response.sessions
    }

    func createSession(_ requestBody: CreateSessionRequest) async throws -> SessionSummary {
        try await send(method: "POST", path: "/api/sessions", body: requestBody, timeout: 15)
    }

    func fetchSessionDetail(id: String) async throws -> SessionDetail {
        try await send(method: "GET", path: "/api/sessions/\(id)", timeout: 15)
    }

    func updateSession(id: String, request: UpdateSessionRequest) async throws -> SessionSummary {
        try await send(method: "PATCH", path: "/api/sessions/\(id)", body: request, timeout: 15)
    }

    func deleteSession(id: String) async throws -> DeleteSessionResponse {
        try await send(method: "DELETE", path: "/api/sessions/\(id)", timeout: 15)
    }

    func submitApproval(approvalID: String, decision: ApprovalDecision) async throws -> ApprovalDecisionResponse {
        let body = ApprovalDecisionRequest(decision: decision)
        return try await send(method: "POST", path: "/api/approvals/\(approvalID)", body: body, timeout: 15)
    }

    func submitQuestionAnswer(questionID: String, answer: String) async throws -> QuestionAnswerResponse {
        let body = QuestionAnswerRequest(answer: answer)
        return try await send(method: "POST", path: "/api/questions/\(questionID)", body: body, timeout: 15)
    }

    /// Builds the WebSocket URL without any token query parameter (H01).
    func webSocketURL(sessionID: String) -> URL? {
        guard let base = config.preferredBaseURL else { return nil }
        return buildWebSocketURL(baseURL: base, sessionID: sessionID)
    }

    /// Ensures the active route passes Hypergravity identity verification before
    /// constructing an authenticated WebSocket URLRequest (C02 + H01).
    func verifiedWebSocketRequest(sessionID: String, timeout: TimeInterval = 3.5) async throws -> URLRequest {
        guard !config.token.isEmpty else {
            throw APIError.notConfigured
        }

        let baseURL: String
        if let preferred = config.preferredBaseURL, verifiedBaseURLs.contains(preferred) {
            baseURL = preferred
        } else {
            _ = try await probeFastestRoute(timeout: timeout)
            guard let preferred = config.preferredBaseURL else {
                throw APIError.notConfigured
            }
            baseURL = preferred
        }

        guard let url = buildWebSocketURL(baseURL: baseURL, sessionID: sessionID) else {
            throw APIError.invalidURL("\(baseURL)/ws/sessions/\(sessionID)")
        }

        var request = URLRequest(url: url)
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        return request
    }

    func bearerToken() -> String {
        config.token
    }

    private func buildWebSocketURL(baseURL: String, sessionID: String) -> URL? {
        let wsBase: String
        if baseURL.lowercased().hasPrefix("https://") {
            wsBase = "wss://" + baseURL.dropFirst("https://".count)
        } else if baseURL.lowercased().hasPrefix("http://") {
            wsBase = "ws://" + baseURL.dropFirst("http://".count)
        } else {
            return nil
        }
        guard let components = URLComponents(string: "\(wsBase)/ws/sessions/\(sessionID)") else {
            return nil
        }
        return components.url
    }

    // MARK: - Core Transport with Verified Routes & Safe-Method-Only Failover

    private func orderedRoutes() -> [(ActiveRoute, String)] {
        let lan = config.normalizedLANURL
        let ts = config.normalizedTailscaleURL ?? ""
        var list: [(ActiveRoute, String)] = []
        switch config.activeRoute {
        case .lan:
            if !lan.isEmpty { list.append((.lan, lan)) }
            if !ts.isEmpty { list.append((.tailscale, ts)) }
        case .tailscale:
            if !ts.isEmpty { list.append((.tailscale, ts)) }
            if !lan.isEmpty { list.append((.lan, lan)) }
        }
        return list
    }

    private func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        timeout: TimeInterval = 30
    ) async throws -> Response {
        try await sendRaw(method: method, path: path, queryItems: queryItems, bodyData: nil, timeout: timeout)
    }

    private func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        body: Body,
        timeout: TimeInterval = 30
    ) async throws -> Response {
        let bodyData = try encoder.encode(body)
        return try await sendRaw(method: method, path: path, queryItems: queryItems, bodyData: bodyData, timeout: timeout)
    }

    private func sendRaw<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        timeout: TimeInterval
    ) async throws -> Response {
        let routes = orderedRoutes()
        guard !routes.isEmpty, !config.token.isEmpty else {
            throw APIError.notConfigured
        }

        let isSafeRead = (method.uppercased() == "GET" || method.uppercased() == "HEAD")

        if !isSafeRead {
            // Mutations (POST/PATCH/DELETE): verify a single route before sending,
            // and NEVER retry the mutation across routes after transmission (M03).
            let targetRoute: (ActiveRoute, String)
            if let first = routes.first, verifiedBaseURLs.contains(first.1) {
                targetRoute = first
            } else {
                let (verifiedRoute, _) = try await probeFastestRoute(timeout: min(timeout, 3.5))
                guard let resolved = orderedRoutes().first(where: { $0.0 == verifiedRoute }) else {
                    throw APIError.notConfigured
                }
                targetRoute = resolved
            }

            return try await executeSingle(
                baseURL: targetRoute.1,
                method: method,
                path: path,
                queryItems: queryItems,
                bodyData: bodyData,
                timeout: timeout
            )
        }

        // Safe reads (GET/HEAD): verify each candidate route before sending credentials,
        // and allow failover to the alternate route on transport or untrusted-host errors.
        var lastError: Error = APIError.networkError("No reachable route.")

        for (index, (route, baseURL)) in routes.enumerated() {
            do {
                if !verifiedBaseURLs.contains(baseURL) {
                    _ = try await verifyRoute(baseURL: baseURL, timeout: min(timeout, 3.5))
                }
                let result: Response = try await executeSingle(
                    baseURL: baseURL,
                    method: method,
                    path: path,
                    queryItems: queryItems,
                    bodyData: bodyData,
                    timeout: timeout
                )
                if config.activeRoute != route {
                    config.activeRoute = route
                }
                return result
            } catch let error as APIError {
                lastError = error
                switch error {
                case .networkError, .untrustedServer:
                    if index < routes.count - 1 {
                        verifiedBaseURLs.remove(baseURL)
                        continue
                    }
                    throw error
                default:
                    throw error
                }
            } catch {
                lastError = error
                if index < routes.count - 1 {
                    verifiedBaseURLs.remove(baseURL)
                    continue
                }
                throw APIError.networkError(error.localizedDescription)
            }
        }

        throw lastError
    }

    private func executeSingle<Response: Decodable>(
        baseURL: String,
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        timeout: TimeInterval
    ) async throws -> Response {
        guard var components = URLComponents(string: "\(baseURL)\(path)") else {
            throw APIError.invalidURL("\(baseURL)\(path)")
        }
        if !queryItems.isEmpty {
            components.queryItems = queryItems
            // Foundation leaves literal '+' unencoded in query items, which Starlette decodes as spaces (M09).
            if let encodedQuery = components.percentEncodedQuery {
                components.percentEncodedQuery = encodedQuery.replacingOccurrences(of: "+", with: "%2B")
            }
        }
        guard let url = components.url else {
            throw APIError.invalidURL("\(baseURL)\(path)")
        }

        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = timeout
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let bodyData {
            request.httpBody = bodyData
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let (data, response) = try await performData(request)
        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response from server.")
        }

        if (300...399).contains(http.statusCode) {
            verifiedBaseURLs.remove(baseURL)
            throw APIError.untrustedServer("Server attempted a redirect (\(http.statusCode)), which was blocked.")
        }

        if http.statusCode == 401 {
            throw APIError.unauthorized
        }

        if http.statusCode == 403 {
            throw APIError.forbidden(extractErrorMessage(from: data))
        }

        guard (200...299).contains(http.statusCode) else {
            throw APIError.serverError(
                statusCode: http.statusCode,
                message: extractErrorMessage(from: data)
            )
        }

        do {
            return try decoder.decode(Response.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    private func performData(_ request: URLRequest) async throws -> (Data, URLResponse) {
        do {
            return try await session.data(for: request)
        } catch let urlError as URLError {
            throw APIError.networkError(urlError.localizedDescription)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }
    }

    private func extractErrorMessage(from data: Data) -> String {
        if let parsed = try? decoder.decode(FastAPIErrorBody.self, from: data) {
            if let detail = parsed.detail, !detail.isEmpty { return detail }
            if let error = parsed.error, !error.isEmpty { return error }
            if let message = parsed.message, !message.isEmpty { return message }
        }
        if let raw = String(data: data, encoding: .utf8), !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return String(raw.prefix(240))
        }
        return "Request failed."
    }
}
