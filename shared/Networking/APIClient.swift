import Foundation

enum APIError: LocalizedError, Sendable {
    case notConfigured
    case invalidURL(String)
    case unauthorized
    case forbidden(String)
    case untrustedServer(String)
    case serverError(statusCode: Int, message: String)
    /// A step the session no longer offers. Where it stands instead comes along.
    case refused(String, Work)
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
        case .refused:
            return 409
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
            return "This device isn’t paired with a Mac yet."
        case let .invalidURL(raw):
            return "This address isn’t valid: \(raw)."
        case .unauthorized:
            return "Your Mac doesn’t accept this key anymore. Scan the code on your Mac to pair again."
        case let .forbidden(message):
            return message.isEmpty ? "Your Mac didn’t allow that." : message
        // The words inside some of these are for a developer, not for the screen.
        case .untrustedServer:
            return "Something else responded instead of your Mac."
        case let .serverError(statusCode, message):
            return message.isEmpty ? "Your Mac couldn’t do that (\(statusCode))." : message
        case let .refused(message, _):
            return message.isEmpty ? Copy.Row.changedMeanwhile : message
        case .networkError:
            return "Your Mac isn’t responding."
        case .decodingError:
            return "Your Mac sent a reply this app doesn’t recognize. Update Hypergravity on both."
        }
    }
}

private struct FastAPIErrorBody: Decodable {
    let detail: String?
    let error: String?
    let message: String?
    /// Where the session stands, when a step was refused.
    let work: Work?

    enum CodingKeys: CodingKey { case detail, error, message, work }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let inner = try? c.nestedContainer(keyedBy: CodingKeys.self, forKey: .detail)
        detail = (try? c.decode(String.self, forKey: .detail)) ?? (try? inner?.decode(String.self, forKey: .message))
        error = try? c.decode(String.self, forKey: .error)
        message = try? c.decode(String.self, forKey: .message)
        work = (try? c.decode(Work.self, forKey: .work)) ?? (try? inner?.decode(Work.self, forKey: .work))
    }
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

enum SessionTransportTarget: Sendable {
    case directWebSocket(URLRequest)
    case wormhole(client: WormholeClient, authHeader: String)
}

actor APIClient {
    private enum RouteCandidate {
        case http(ActiveRoute, String)
        case wormhole

        var route: ActiveRoute {
            switch self {
            case let .http(route, _): return route
            case .wormhole: return .wormhole
            }
        }
    }

    private var config: ConnectionConfig
    private let session: URLSession
    private let redirectDelegate: StrictRedirectDelegate
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder
    private var verifiedBaseURLs: Set<String> = []
    private var wormholeClient: WormholeClient?
    private var networkEpoch = 0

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

    deinit {
        session.invalidateAndCancel()
    }

    func updateConfig(_ newConfig: ConnectionConfig) async {
        let identityChanged =
            config.serverID != newConfig.serverID ||
            config.normalizedLANURL != newConfig.normalizedLANURL ||
            config.normalizedTailscaleURL != newConfig.normalizedTailscaleURL ||
            config.token != newConfig.token
        let wormholeChanged =
            config.normalizedWormholeURL != newConfig.normalizedWormholeURL ||
            config.wormholeRoomID != newConfig.wormholeRoomID ||
            config.wormholeKey != newConfig.wormholeKey

        self.config = newConfig
        if identityChanged {
            verifiedBaseURLs.removeAll()
        }
        if wormholeChanged {
            if let existing = wormholeClient {
                wormholeClient = nil
                await existing.disconnect()
            }
        } else if let existing = wormholeClient {
            await existing.setExpectedServerID(newConfig.serverID)
        }
    }

    func setActiveRoute(_ route: ActiveRoute) {
        config.activeRoute = route
    }

    func disconnectWormhole() async {
        if let existing = wormholeClient {
            wormholeClient = nil
            await existing.disconnect()
        }
    }

    /// Forgets which hosts passed identity verification. Private addresses are reused from one
    /// network to the next, so a host verified at home may be a stranger's device elsewhere.
    /// Call this whenever the network may have changed, so that `/health` is checked again
    /// before the bearer token is sent.
    func invalidateVerifiedRoutes() async {
        networkEpoch += 1
        verifiedBaseURLs.removeAll()
        if let existing = wormholeClient {
            await existing.invalidateVerification()
            await existing.resetConnection()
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

    private func getOrCreateWormholeClient() throws -> WormholeClient {
        if let existing = wormholeClient {
            return existing
        }
        guard let url = config.normalizedWormholeURL,
              let roomID = config.wormholeRoomID,
              let key = config.wormholeKey else {
            throw APIError.notConfigured
        }
        let client = try WormholeClient(
            relayBaseURL: url,
            roomID: roomID,
            masterKeyB64: key,
            expectedServerID: config.serverID
        )
        wormholeClient = client
        return client
    }

    /// Route probe order: Direct LAN -> Tailscale -> Wormhole E2EE.
    /// Every route verifies `/health` (`app == "Hypergravity"` + `serverID` match) before sending Bearer credentials.
    func probeFastestRoute(timeout: TimeInterval = 3.0) async throws -> (ActiveRoute, HealthResponse) {
        let lan = config.normalizedLANURL
        let ts = config.normalizedTailscaleURL ?? ""
        let hasWormhole = config.hasValidWormhole

        guard !lan.isEmpty || !ts.isEmpty || hasWormhole else {
            throw APIError.notConfigured
        }

        var failures: [Error] = []

        // 1. Direct LAN
        if !lan.isEmpty {
            let lanTimeout = (!ts.isEmpty || hasWormhole) ? min(timeout, 1.8) : timeout
            do {
                let health = try await verifyRoute(baseURL: lan, timeout: lanTimeout)
                config.activeRoute = .lan
                return (.lan, health)
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                failures.append(error)
            }
        }

        // 2. Tailscale
        if !ts.isEmpty {
            let tsTimeout = hasWormhole ? min(timeout, 2.0) : timeout
            do {
                let health = try await verifyRoute(baseURL: ts, timeout: tsTimeout)
                config.activeRoute = .tailscale
                return (.tailscale, health)
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                failures.append(error)
            }
        }

        // 3. Wormhole E2EE
        if hasWormhole {
            let whTimeout = max(timeout, 6.0)
            do {
                let health = try await verifyWormholeRoute(timeout: whTimeout)
                config.activeRoute = .wormhole
                return (.wormhole, health)
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                failures.append(error)
            }
        }

        try Task.checkCancellation()
        // Prefer a transport failure over a LAN identity mismatch (e.g., on someone else's Wi-Fi).
        let transportFailure = failures.first { error in
            if case .networkError? = error as? APIError { return true }
            return false
        }
        throw transportFailure
            ?? failures.last
            ?? APIError.networkError("Your Mac isn’t responding.")
    }

    /// Probes `/health` over the E2EE Wormhole tunnel without sending Bearer credentials
    /// and validates that the remote host is a Hypergravity server matching `serverID`.
    func verifyWormholeRoute(timeout: TimeInterval = 6.0) async throws -> HealthResponse {
        let client = try getOrCreateWormholeClient()
        let epoch = networkEpoch

        let health = try await client.verifyHealth(
            expectedServerID: config.serverID,
            timeout: timeout
        )
        guard epoch == networkEpoch else {
            await client.invalidateVerification()
            throw APIError.networkError("The network changed while connecting.")
        }
        return health
    }

    /// Probes `/health` without sending credentials and validates that the host is
    /// a Hypergravity server matching the paired `serverID` (when known).
    func verifyRoute(baseURL: String, timeout: TimeInterval = 3.0) async throws -> HealthResponse {
        guard let normalized = ConnectionConfig.validatedBaseURL(baseURL) else {
            throw APIError.invalidURL(baseURL)
        }
        let epoch = networkEpoch
        let health = try await healthCheck(baseURL: normalized, timeout: timeout)
        guard epoch == networkEpoch else {
            // This answer came from the previous network, so it proves nothing about this one.
            throw APIError.networkError("The network changed while connecting.")
        }

        if let expectedID = config.serverID, !expectedID.isEmpty {
            guard let actualID = health.serverID, actualID == expectedID else {
                verifiedBaseURLs.remove(normalized)
                throw APIError.untrustedServer(
                    "The device at \(normalized) isn’t your paired Mac."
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
            throw APIError.networkError("Received an invalid response.")
        }
        if (300...399).contains(http.statusCode) {
            throw APIError.untrustedServer("The device at \(normalized) tried to redirect the connection.")
        }
        guard (200...299).contains(http.statusCode) else {
            throw APIError.serverError(statusCode: http.statusCode, message: extractErrorMessage(from: data))
        }
        do {
            return try decoder.decode(HealthResponse.self, from: data)
        } catch {
            throw APIError.untrustedServer("The device at \(normalized) isn’t running Hypergravity.")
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
        try await send(method: "DELETE", path: "/api/sessions/\(id)", timeout: 40)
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

    /// Returns configured session routes in failover order: LAN -> Tailscale -> Wormhole
    /// (putting an already-verified active route first on initial connect so LTE/Tailscale sessions
    /// connect immediately without waiting on LAN timeout, while still trying every route once on failover).
    func sessionFailoverRoutes(preferStandardOrder: Bool = false) async -> [ActiveRoute] {
        let lan = config.normalizedLANURL
        let ts = config.normalizedTailscaleURL ?? ""
        let hasWH = config.hasValidWormhole

        var standard: [ActiveRoute] = []
        if !lan.isEmpty { standard.append(.lan) }
        if !ts.isEmpty { standard.append(.tailscale) }
        if hasWH { standard.append(.wormhole) }

        if preferStandardOrder {
            return standard
        }

        let preferred = config.activeRoute
        let preferredVerified: Bool
        switch preferred {
        case .lan:
            preferredVerified = !lan.isEmpty && verifiedBaseURLs.contains(lan)
        case .tailscale:
            preferredVerified = !ts.isEmpty && verifiedBaseURLs.contains(ts)
        case .wormhole:
            if hasWH, let client = wormholeClient {
                preferredVerified = await client.isVerifiedForCurrentGeneration(expectedServerID: config.serverID)
            } else {
                preferredVerified = false
            }
        }

        if preferredVerified, standard.contains(preferred) {
            return [preferred] + standard.filter { $0 != preferred }
        }
        return standard
    }

    /// Verifies and prepares a single session transport route (LAN, Tailscale, or Wormhole).
    func prepareSessionTransport(
        for route: ActiveRoute,
        sessionID: String,
        timeout: TimeInterval = 3.5
    ) async throws -> SessionTransportTarget? {
        try await prepareTransport(for: route, path: "/ws/sessions/\(sessionID)", timeout: timeout)
    }

    /// The same for any socket of the helper.
    func prepareTransport(for route: ActiveRoute, path: String, timeout: TimeInterval = 3.5) async throws -> SessionTransportTarget? {
        guard !config.token.isEmpty else {
            throw APIError.notConfigured
        }

        switch route {
        case .lan:
            let baseURL = config.normalizedLANURL
            guard !baseURL.isEmpty else { return nil }
            if !verifiedBaseURLs.contains(baseURL) {
                _ = try await verifyRoute(baseURL: baseURL, timeout: min(timeout, 2.2))
            }
            guard let url = buildWebSocketURL(baseURL: baseURL, path: path) else {
                throw APIError.invalidURL(baseURL + path)
            }
            var request = URLRequest(url: url)
            request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
            return .directWebSocket(request)

        case .tailscale:
            guard let baseURL = config.normalizedTailscaleURL, !baseURL.isEmpty else { return nil }
            if !verifiedBaseURLs.contains(baseURL) {
                _ = try await verifyRoute(baseURL: baseURL, timeout: min(timeout, 2.5))
            }
            guard let url = buildWebSocketURL(baseURL: baseURL, path: path) else {
                throw APIError.invalidURL(baseURL + path)
            }
            var request = URLRequest(url: url)
            request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
            return .directWebSocket(request)

        case .wormhole:
            guard config.hasValidWormhole else { return nil }
            let client = try getOrCreateWormholeClient()
            if !(await client.isVerifiedForCurrentGeneration(expectedServerID: config.serverID)) {
                _ = try await verifyWormholeRoute(timeout: max(timeout, 6.0))
            }
            return .wormhole(client: client, authHeader: "Bearer \(config.token)")
        }
    }

    /// Ensures the active route passes Hypergravity identity verification before
    /// constructing an authenticated session transport (direct WebSocket or Wormhole E2EE channel).
    func preparedSessionTransport(
        sessionID: String,
        timeout: TimeInterval = 3.5
    ) async throws -> SessionTransportTarget {
        guard !config.token.isEmpty else {
            throw APIError.notConfigured
        }

        // Fast path if active route is already verified on its current generation
        switch config.activeRoute {
        case .wormhole:
            if config.hasValidWormhole,
               let client = try? getOrCreateWormholeClient(),
               await client.isVerifiedForCurrentGeneration(expectedServerID: config.serverID) {
                return .wormhole(client: client, authHeader: "Bearer \(config.token)")
            }
        case .lan, .tailscale:
            if let preferred = config.preferredBaseURL, verifiedBaseURLs.contains(preferred) {
                guard let url = buildWebSocketURL(baseURL: preferred, sessionID: sessionID) else {
                    throw APIError.invalidURL("\(preferred)/ws/sessions/\(sessionID)")
                }
                var request = URLRequest(url: url)
                request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
                return .directWebSocket(request)
            }
        }

        let (route, _) = try await probeFastestRoute(timeout: timeout)
        if route == .wormhole {
            let client = try getOrCreateWormholeClient()
            return .wormhole(client: client, authHeader: "Bearer \(config.token)")
        }

        guard let baseURL = config.preferredBaseURL else {
            throw APIError.notConfigured
        }
        guard let url = buildWebSocketURL(baseURL: baseURL, sessionID: sessionID) else {
            throw APIError.invalidURL("\(baseURL)/ws/sessions/\(sessionID)")
        }
        var request = URLRequest(url: url)
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        return .directWebSocket(request)
    }

    /// Attempts verified failover to Wormhole E2EE when a direct LAN/Tailscale WebSocket fails.
    func wormholeFallbackTransport(timeout: TimeInterval = 6.0) async throws -> (WormholeClient, String)? {
        guard !config.token.isEmpty, config.hasValidWormhole else {
            return nil
        }
        let client = try getOrCreateWormholeClient()
        if !(await client.isVerifiedForCurrentGeneration(expectedServerID: config.serverID)) {
            _ = try await verifyWormholeRoute(timeout: timeout)
        }
        config.activeRoute = .wormhole
        return (client, "Bearer \(config.token)")
    }

    /// Ensures the active route passes Hypergravity identity verification before
    /// constructing an authenticated WebSocket URLRequest (C02 + H01).
    func verifiedWebSocketRequest(sessionID: String, timeout: TimeInterval = 3.5) async throws -> URLRequest {
        let target = try await preparedSessionTransport(sessionID: sessionID, timeout: timeout)
        switch target {
        case let .directWebSocket(request):
            return request
        case .wormhole:
            throw APIError.networkError("Active route uses the relay.")
        }
    }

    func bearerToken() -> String {
        config.token
    }

    private func buildWebSocketURL(baseURL: String, sessionID: String) -> URL? {
        buildWebSocketURL(baseURL: baseURL, path: "/ws/sessions/\(sessionID)")
    }

    private func buildWebSocketURL(baseURL: String, path: String) -> URL? {
        let wsBase: String
        if baseURL.lowercased().hasPrefix("https://") {
            wsBase = "wss://" + baseURL.dropFirst("https://".count)
        } else if baseURL.lowercased().hasPrefix("http://") {
            wsBase = "ws://" + baseURL.dropFirst("http://".count)
        } else {
            return nil
        }
        guard let components = URLComponents(string: wsBase + path) else {
            return nil
        }
        return components.url
    }

    // MARK: - Core Transport with Verified Routes & Safe-Method-Only Failover

    private func orderedRoutes() -> [RouteCandidate] {
        let lan = config.normalizedLANURL
        let ts = config.normalizedTailscaleURL ?? ""
        let hasWH = config.hasValidWormhole

        var list: [RouteCandidate] = []
        switch config.activeRoute {
        case .lan:
            if !lan.isEmpty { list.append(.http(.lan, lan)) }
            if !ts.isEmpty { list.append(.http(.tailscale, ts)) }
            if hasWH { list.append(.wormhole) }
        case .tailscale:
            if !ts.isEmpty { list.append(.http(.tailscale, ts)) }
            if !lan.isEmpty { list.append(.http(.lan, lan)) }
            if hasWH { list.append(.wormhole) }
        case .wormhole:
            if hasWH { list.append(.wormhole) }
            if !lan.isEmpty { list.append(.http(.lan, lan)) }
            if !ts.isEmpty { list.append(.http(.tailscale, ts)) }
        }
        return list
    }

    private func isCandidateVerified(_ candidate: RouteCandidate) async -> Bool {
        switch candidate {
        case let .http(_, baseURL):
            return verifiedBaseURLs.contains(baseURL)
        case .wormhole:
            guard let client = wormholeClient else { return false }
            return await client.isVerifiedForCurrentGeneration(expectedServerID: config.serverID)
        }
    }

    private func invalidateCandidate(_ candidate: RouteCandidate) async {
        switch candidate {
        case let .http(_, baseURL):
            verifiedBaseURLs.remove(baseURL)
        case .wormhole:
            await wormholeClient?.invalidateVerification()
        }
    }

    private func verifyCandidate(_ candidate: RouteCandidate, timeout: TimeInterval) async throws {
        switch candidate {
        case let .http(_, baseURL):
            _ = try await verifyRoute(baseURL: baseURL, timeout: timeout)
        case .wormhole:
            _ = try await verifyWormholeRoute(timeout: max(timeout, 6.0))
        }
    }

    // Open to extensions: the Mac app has a few calls of its own.
    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        timeout: TimeInterval = 30
    ) async throws -> Response {
        try await sendRaw(method: method, path: path, queryItems: queryItems, bodyData: nil, timeout: timeout)
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        body: Body,
        timeout: TimeInterval = 30
    ) async throws -> Response {
        let bodyData = try encoder.encode(body)
        return try await sendRaw(method: method, path: path, queryItems: queryItems, bodyData: bodyData, timeout: timeout)
    }

    /// Sends a mutation and returns the HTTP status with its raw body so callers can read
    /// non-2xx answers that carry structured questions, such as Trash confirmation.
    func sendStatus<Body: Encodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        body: Body,
        timeout: TimeInterval = 30
    ) async throws -> (statusCode: Int, data: Data) {
        let bodyData = try encoder.encode(body)
        let routes = orderedRoutes()
        guard !routes.isEmpty, !config.token.isEmpty else {
            throw APIError.notConfigured
        }

        let targetCandidate: RouteCandidate
        if let first = routes.first, await isCandidateVerified(first) {
            targetCandidate = first
        } else {
            let (verifiedRoute, _) = try await probeFastestRoute(timeout: min(timeout, 3.5))
            guard let resolved = orderedRoutes().first(where: { $0.route == verifiedRoute }) else {
                throw APIError.notConfigured
            }
            targetCandidate = resolved
        }

        return try await executeCandidateRaw(
            targetCandidate,
            method: method,
            path: path,
            queryItems: queryItems,
            bodyData: bodyData,
            timeout: timeout
        )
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
            let targetCandidate: RouteCandidate
            if let first = routes.first, await isCandidateVerified(first) {
                targetCandidate = first
            } else {
                let (verifiedRoute, _) = try await probeFastestRoute(timeout: min(timeout, 3.5))
                guard let resolved = orderedRoutes().first(where: { $0.route == verifiedRoute }) else {
                    throw APIError.notConfigured
                }
                targetCandidate = resolved
            }

            return try await executeCandidate(
                targetCandidate,
                method: method,
                path: path,
                queryItems: queryItems,
                bodyData: bodyData,
                timeout: timeout
            )
        }

        // Safe reads (GET/HEAD): separate unauthenticated /health probe errors from
        // verified application endpoint errors so a 404 on a stranger's LAN IP never halts failover.
        var lastError: Error = APIError.networkError("No reachable route.")

        for (index, candidate) in routes.enumerated() {
            if !(await isCandidateVerified(candidate)) {
                do {
                    try await verifyCandidate(candidate, timeout: min(timeout, 3.5))
                } catch is CancellationError {
                    throw CancellationError()
                } catch {
                    lastError = error
                    await invalidateCandidate(candidate)
                    if index < routes.count - 1 {
                        continue
                    }
                    throw (error as? APIError) ?? APIError.networkError(error.localizedDescription)
                }
            }

            do {
                let result: Response = try await executeCandidate(
                    candidate,
                    method: method,
                    path: path,
                    queryItems: queryItems,
                    bodyData: bodyData,
                    timeout: timeout
                )
                if config.activeRoute != candidate.route {
                    config.activeRoute = candidate.route
                }
                return result
            } catch is CancellationError {
                throw CancellationError()
            } catch let error as APIError {
                lastError = error
                switch error {
                case .networkError, .untrustedServer:
                    if index < routes.count - 1 {
                        await invalidateCandidate(candidate)
                        continue
                    }
                    throw error
                default:
                    // Terminal errors from the verified application endpoint (401/403/404/etc.)
                    throw error
                }
            } catch {
                lastError = error
                if index < routes.count - 1 {
                    await invalidateCandidate(candidate)
                    continue
                }
                throw APIError.networkError(error.localizedDescription)
            }
        }

        throw lastError
    }

    private func executeCandidate<Response: Decodable>(
        _ candidate: RouteCandidate,
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        timeout: TimeInterval
    ) async throws -> Response {
        let (statusCode, data) = try await executeCandidateRaw(
            candidate,
            method: method,
            path: path,
            queryItems: queryItems,
            bodyData: bodyData,
            timeout: timeout
        )
        guard (200...299).contains(statusCode) else {
            throw failure(statusCode, data)
        }
        do {
            return try decoder.decode(Response.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    private func executeCandidateRaw(
        _ candidate: RouteCandidate,
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        timeout: TimeInterval
    ) async throws -> (statusCode: Int, data: Data) {
        switch candidate {
        case let .http(_, baseURL):
            return try await executeSingleRaw(
                baseURL: baseURL,
                method: method,
                path: path,
                queryItems: queryItems,
                bodyData: bodyData,
                timeout: timeout
            )
        case .wormhole:
            return try await executeSingleViaWormholeRaw(
                method: method,
                path: path,
                queryItems: queryItems,
                bodyData: bodyData,
                timeout: timeout
            )
        }
    }

    private func executeSingleViaWormholeRaw(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        timeout: TimeInterval
    ) async throws -> (statusCode: Int, data: Data) {
        let client = try getOrCreateWormholeClient()

        var components = URLComponents()
        components.path = path
        if !queryItems.isEmpty {
            components.queryItems = queryItems
            if let encodedQuery = components.percentEncodedQuery {
                components.percentEncodedQuery = encodedQuery.replacingOccurrences(of: "+", with: "%2B")
            }
        }
        guard let relativePath = components.string, relativePath.hasPrefix("/") else {
            throw APIError.invalidURL(path)
        }

        var headers: [String: String] = [
            "Authorization": "Bearer \(config.token)",
            "Accept": "application/json"
        ]
        if bodyData != nil {
            headers["Content-Type"] = "application/json"
        }

        let result = try await client.performHTTP(
            method: method,
            path: relativePath,
            headers: headers,
            body: bodyData,
            timeout: max(timeout, 12.0)
        )

        if (300...399).contains(result.statusCode) {
            await client.invalidateVerification()
            throw APIError.untrustedServer("Blocked an unexpected redirect (\(result.statusCode)).")
        }

        if result.statusCode == 401 {
            throw APIError.unauthorized
        }

        if result.statusCode == 403 {
            throw APIError.forbidden(extractErrorMessage(from: result.body))
        }

        return (result.statusCode, result.body)
    }

    private func executeSingleRaw(
        baseURL: String,
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        timeout: TimeInterval
    ) async throws -> (statusCode: Int, data: Data) {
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
            throw APIError.networkError("Received an invalid response from your Mac.")
        }

        if (300...399).contains(http.statusCode) {
            verifiedBaseURLs.remove(baseURL)
            throw APIError.untrustedServer("Blocked an unexpected redirect (\(http.statusCode)).")
        }

        if http.statusCode == 401 {
            throw APIError.unauthorized
        }

        if http.statusCode == 403 {
            throw APIError.forbidden(extractErrorMessage(from: data))
        }

        return (http.statusCode, data)
    }

    /// Cancellation stays a `CancellationError`. It is something this app did, not a connection
    /// failure, so it must never reach the user or trigger failover.
    private func performData(_ request: URLRequest) async throws -> (Data, URLResponse) {
        do {
            return try await session.data(for: request)
        } catch is CancellationError {
            throw CancellationError()
        } catch let urlError as URLError {
            if urlError.code == .cancelled || Task.isCancelled {
                throw CancellationError()
            }
            throw APIError.networkError(urlError.localizedDescription)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }
    }

    func failure(_ statusCode: Int, _ data: Data) -> APIError {
        let message = extractErrorMessage(from: data)
        if statusCode == 409, let work = (try? decoder.decode(FastAPIErrorBody.self, from: data))?.work {
            return .refused(message, work)
        }
        return .serverError(statusCode: statusCode, message: message)
    }

    private func extractErrorMessage(from data: Data) -> String {
        if let parsed = try? decoder.decode(FastAPIErrorBody.self, from: data) {
            if let detail = parsed.detail, !detail.isEmpty { return detail }
            if let error = parsed.error, !error.isEmpty { return error }
            if let message = parsed.message, !message.isEmpty { return message }
        }
        // Anything else is a page or a trace, which says nothing to the person reading it.
        return ""
    }
}
