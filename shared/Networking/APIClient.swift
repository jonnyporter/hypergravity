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
    /// The words of `networkError` and `untrustedServer` stay away from the screen, these don't.
    case relay(RelayProblem)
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
        case .relay(.macNotThere):
            return "Your Mac isn’t connected to the relay."
        case .relay(.tooManyDevices):
            return "Too many devices are connected to the relay."
        case .relay(.keyRefused):
            return "The relay rejected this pairing key. Scan the pairing code on your Mac again."
        case .relay(.replyTooLarge):
            return "The reply from your Mac is too large for the relay."
        case .decodingError:
            return "Your Mac sent a reply this app doesn’t recognize. Update Hypergravity on both."
        }
    }
}

extension APIError {
    /// What the end of a channel means for the app. What this app has cancelled itself stays a
    /// cancellation, which must never reach a person or make it try another way.
    static func from(_ error: Error) -> Error {
        switch error as? MacChannelError {
        case .notKnown, .closed(4401, _): return APIError.unauthorized
        case let .closed(4403, reason): return APIError.forbidden(reason)
        case let .closed(4404, reason): return APIError.serverError(statusCode: 404, message: reason)
        case let .relay(problem): return APIError.relay(problem)
        case .tooLarge: return APIError.serverError(statusCode: 413, message: "")
        case let problem?: return APIError.networkError("\(problem)")
        case nil: return error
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
    /// Only in the app on the Mac, to the helper beside it.
    case directWebSocket(URLRequest)
    case channel(MacChannel)
}

actor APIClient {
    private var config: ConnectionConfig
    private let session: URLSession
    private let redirectDelegate: StrictRedirectDelegate
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder
    /// Of a phone, one for each way to the Mac, made when it is needed.
    private var channels: [ActiveRoute: MacChannel] = [:]
    /// The helper beside the app on the Mac has shown that it is the right one.
    private var isVerifiedHere = false
    private var networkEpoch = 0
    /// Cached capability probe for `GET /api/workers` (200 means Step 5 fields and routes exist).
    private var workersSupportCache: (epoch: Int, supported: Bool)?

    init(config: ConnectionConfig, urlSessionConfiguration: URLSessionConfiguration = .default) {
        self.config = config
        self.redirectDelegate = StrictRedirectDelegate()
        let configuration = (urlSessionConfiguration.copy() as? URLSessionConfiguration) ?? .default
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
        let old = config
        config = newConfig
        let isSomebodyElse = old.token != newConfig.token
        if isSomebodyElse || old.serverID != newConfig.serverID || old.normalizedLANURL != newConfig.normalizedLANURL {
            isVerifiedHere = false
        }
        // A way that leads somewhere else now starts anew.
        var moved = Set(isSomebodyElse ? ActiveRoute.allCases : [])
        if old.normalizedLANURL != newConfig.normalizedLANURL { moved.insert(.lan) }
        if old.normalizedTailscaleURL != newConfig.normalizedTailscaleURL { moved.insert(.tailscale) }
        if old.normalizedWormholeURL != newConfig.normalizedWormholeURL || old.wormholeRoomID != newConfig.wormholeRoomID
            || old.wormholeKey != newConfig.wormholeKey { moved.insert(.wormhole) }
        if isSomebodyElse || !moved.isEmpty || old.serverID != newConfig.serverID {
            networkEpoch += 1
            workersSupportCache = nil
        }
        for route in moved { await channels.removeValue(forKey: route)?.disconnect() }
    }

    func setActiveRoute(_ route: ActiveRoute) {
        config.activeRoute = route
    }

    /// Ends every connection of a phone. The next question opens a new one.
    func disconnect() async {
        for channel in channels.values { await channel.disconnect() }
    }

    /// Call this whenever the network may have changed. Connections from before may be dead
    /// without knowing it, and the way that was the best one may not be any more.
    func invalidateVerifiedRoutes() async {
        networkEpoch += 1
        isVerifiedHere = false
        workersSupportCache = nil
        await disconnect()
    }

    func currentConfig() -> ConnectionConfig {
        config
    }

    func activeRoute() -> ActiveRoute {
        config.activeRoute
    }

    // MARK: - Ways to the Mac

    /// Nil in the app on the Mac, which has the helper beside it and needs none.
    private func channel(for route: ActiveRoute) throws -> MacChannel? {
        if let existing = channels[route] { return existing }
        if config.isThisMac { return nil }
        guard let keys = config.keys else { throw APIError.notConfigured }
        // Nobody wants more than this at once over mobile data, and through somebody else's relay.
        let maxReply = route == .wormhole ? 64 * 1024 * 1024 : Int.max
        let made = MacChannel(keys: keys, about: Self.about, maxReply: maxReply) { [config] in config.line(route) }
        channels[route] = made
        return made
    }

    /// What the list of phones on the Mac shows. An app only learns the name a person has given to
    /// their phone with a right that Apple grants to few, so it is "iPhone" or "iPad" here.
    private static let about: [String: String] = {
        var system = utsname()
        uname(&system)
        let machine = withUnsafeBytes(of: &system.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
        let model = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] ?? machine
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        return ["name": String(model.prefix { $0.isLetter }), "model": model, "app": version ?? ""]
    }()

    private func isVerified(_ route: ActiveRoute) async -> Bool {
        if config.isThisMac { return isVerifiedHere }
        return await channels[route]?.isConnected ?? false
    }

    /// Opens the connection of this way, if there is none yet. A channel only opens to the Mac of the
    /// code. The helper beside the app on the Mac is asked who it is before it sees the key.
    private func verify(_ route: ActiveRoute, timeout: TimeInterval) async throws {
        guard let channel = try channel(for: route) else {
            _ = try await health(route, timeout: timeout)
            return
        }
        do {
            try await channel.connect(timeout: route == .wormhole ? max(timeout, 6) : timeout)
        } catch {
            throw APIError.from(error)
        }
    }

    /// Asks who is there, without showing the key.
    func health(_ route: ActiveRoute, timeout: TimeInterval = 3.0) async throws -> HealthResponse {
        let epoch = networkEpoch
        let (status, data) = try await transfer("GET", "/health", withKey: false, on: route, timeout: timeout)
        guard epoch == networkEpoch else {
            // This answer came from the previous network, so it proves nothing about this one.
            throw APIError.networkError("The network changed while connecting.")
        }
        guard (200...299).contains(status) else {
            throw APIError.serverError(statusCode: status, message: extractErrorMessage(from: data))
        }
        guard let health = try? decoder.decode(HealthResponse.self, from: data) else {
            throw APIError.untrustedServer("The other side isn’t running Hypergravity.")
        }
        if let expected = config.serverID, !expected.isEmpty, health.serverID != expected {
            throw APIError.untrustedServer("The other side isn’t your paired Mac.")
        }
        if config.isThisMac { isVerifiedHere = true }
        return health
    }

    /// The first way that works: at home, through Tailscale, through the relay.
    func probeFastestRoute(timeout: TimeInterval = 3.0) async throws -> (ActiveRoute, HealthResponse) {
        let routes = ActiveRoute.allCases.filter(config.isSetUp)
        guard !routes.isEmpty else { throw APIError.notConfigured }

        var failures: [Error] = []
        for route in routes {
            // Nobody waits long for a way when there is another one.
            let patience: TimeInterval = switch route {
            case .wormhole: max(timeout, 6)
            case .lan: route == routes.last ? timeout : min(timeout, 1.8)
            case .tailscale: route == routes.last ? timeout : min(timeout, 2)
            }
            do {
                let health = try await health(route, timeout: patience)
                config.activeRoute = route
                return (route, health)
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                failures.append(error)
            }
        }
        try Task.checkCancellation()
        throw Self.worst(failures)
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

    /// Before this phone gives up its keys: it takes itself off the list on the Mac. There is no answer,
    /// since the connection ends with it. When the Mac cannot be reached, its person can do it there.
    /// A phone that goes on with the same keys, at another address or after the same code again, stays.
    func leave(for next: ConnectionConfig? = nil) async {
        if config.keys != nil, config.token != next?.token {
            let _: Empty? = try? await send(method: "DELETE", path: "/api/devices/me", timeout: 5)
        }
        await disconnect()
    }

    private struct Empty: Decodable {}

    /// The ways a session tries, one after the other. One that is open already comes first, so that a
    /// phone on mobile data does not wait for its home.
    func sessionFailoverRoutes(preferStandardOrder: Bool = false) async -> [ActiveRoute] {
        let standard = ActiveRoute.allCases.filter(config.isSetUp)
        let preferred = config.activeRoute
        guard !preferStandardOrder, standard.contains(preferred), await isVerified(preferred) else { return standard }
        return [preferred] + standard.filter { $0 != preferred }
    }

    /// Opens one way for a socket, or returns nil when it is not set up.
    func prepareTransport(
        for route: ActiveRoute,
        path: String,
        timeout: TimeInterval = 3.5
    ) async throws -> SessionTransportTarget? {
        guard config.isSetUp(route) else { return nil }
        if !(await isVerified(route)) { try await verify(route, timeout: min(timeout, 2.5)) }
        if let channel = try channel(for: route) { return .channel(channel) }

        // "http" becomes "ws", on this same Mac.
        guard let url = URL(string: "ws\(config.normalizedLANURL.dropFirst(4))\(path)") else {
            throw APIError.invalidURL(path)
        }
        var request = URLRequest(url: url)
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        return .directWebSocket(request)
    }

    // MARK: - Core Transport with Verified Routes & Safe-Method-Only Failover

    private func orderedRoutes() -> [ActiveRoute] {
        ([config.activeRoute] + ActiveRoute.allCases.filter { $0 != config.activeRoute }).filter(config.isSetUp)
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
        guard !routes.isEmpty, config.isConfigured else {
            throw APIError.notConfigured
        }

        var route = routes[0]
        if !(await isVerified(route)) { (route, _) = try await probeFastestRoute(timeout: min(timeout, 3.5)) }
        return try await answer(
            method, path, queryItems: queryItems, bodyData: bodyData, on: route, timeout: timeout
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
        guard !routes.isEmpty, config.isConfigured else {
            throw APIError.notConfigured
        }

        let isSafeRead = (method.uppercased() == "GET" || method.uppercased() == "HEAD")

        if !isSafeRead {
            // Mutations (POST/PATCH/DELETE): verify a single route before sending,
            // and NEVER retry the mutation across routes after transmission (M03).
            var route = routes[0]
            if !(await isVerified(route)) { (route, _) = try await probeFastestRoute(timeout: min(timeout, 3.5)) }
            return try await execute(
                method, path, queryItems: queryItems, bodyData: bodyData, on: route, timeout: timeout
            )
        }

        // Safe reads (GET/HEAD) try the next way when one does not work.
        var failures: [Error] = []
        for route in routes {
            if !(await isVerified(route)) {
                do {
                    try await verify(route, timeout: min(timeout, 3.5))
                } catch let error as APIError {
                    failures.append(error)
                    continue
                }
            }
            do {
                let result: Response = try await execute(
                    method, path, queryItems: queryItems, bodyData: bodyData, on: route, timeout: timeout
                )
                if config.activeRoute != route { config.activeRoute = route }
                return result
            } catch let error as APIError {
                switch error {
                case .networkError, .untrustedServer, .relay: failures.append(error)
                // An answer of the Mac itself, such as "not found", is the same on every way.
                default: throw error
                }
            }
        }
        throw Self.worst(failures)
    }

    /// Of several ways that did not work, what a person can do something about comes first: that the
    /// Mac does not know this phone. One way alone could pretend that, so all of them were tried.
    /// Then what the relay knows, then that nobody answered, before that somebody else did, as on
    /// another Wi-Fi.
    static func worst(_ failures: [Error]) -> Error {
        func first(_ isIt: (APIError) -> Bool) -> Error? { failures.first { ($0 as? APIError).map(isIt) ?? false } }
        return first { if case .unauthorized = $0 { true } else { false } }
            ?? first { if case .relay = $0 { true } else { false } }
            ?? first { if case .networkError = $0 { true } else { false } }
            ?? failures.last ?? APIError.notConfigured
    }

    private func execute<Response: Decodable>(
        _ method: String,
        _ path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        on route: ActiveRoute,
        timeout: TimeInterval
    ) async throws -> Response {
        let (status, data) = try await answer(
            method, path, queryItems: queryItems, bodyData: bodyData, on: route, timeout: timeout
        )
        guard (200...299).contains(status) else { throw failure(status, data) }
        do {
            return try decoder.decode(Response.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    /// What the Mac itself answers, also when it refuses. Only what no call can go on with is thrown here.
    private func answer(
        _ method: String,
        _ path: String,
        queryItems: [URLQueryItem],
        bodyData: Data?,
        on route: ActiveRoute,
        timeout: TimeInterval
    ) async throws -> (statusCode: Int, data: Data) {
        let (status, data) = try await transfer(
            method, path, queryItems: queryItems, bodyData: bodyData, on: route,
            timeout: route == .wormhole ? max(timeout, 12) : timeout
        )
        switch status {
        case 300...399:
            isVerifiedHere = false
            throw APIError.untrustedServer("Blocked an unexpected redirect (\(status)).")
        case 401: throw APIError.unauthorized
        case 403: throw APIError.forbidden(extractErrorMessage(from: data))
        default: return (status, data)
        }
    }

    /// One request on one way: through the channel of a phone, or in plain HTTP on this same Mac.
    private func transfer(
        _ method: String,
        _ path: String,
        queryItems: [URLQueryItem] = [],
        bodyData: Data? = nil,
        withKey: Bool = true,
        on route: ActiveRoute,
        timeout: TimeInterval
    ) async throws -> (status: Int, data: Data) {
        var parts = URLComponents()
        parts.path = path
        if !queryItems.isEmpty {
            parts.queryItems = queryItems
            // Foundation leaves literal '+' unencoded in query items, which Starlette decodes as spaces (M09).
            parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        guard let target = parts.string, target.hasPrefix("/") else { throw APIError.invalidURL(path) }
        var headers = ["Accept": "application/json"]
        if bodyData != nil { headers["Content-Type"] = "application/json" }

        if let channel = try channel(for: route) {
            do {
                let answer = try await channel.request(method, target, headers: headers, body: bodyData, timeout: timeout)
                return (answer.status, answer.body)
            } catch {
                throw APIError.from(error)
            }
        }

        guard let url = URL(string: config.normalizedLANURL + target) else { throw APIError.invalidURL(target) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        request.httpBody = bodyData
        request.allHTTPHeaderFields = headers
        if withKey { request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization") }
        let (data, response) = try await performData(request)
        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response from server.")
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

    // MARK: - Limits, hand-over, races, and split plans

    static func safePathSegment(_ raw: String, under prefix: String) throws -> String {
        guard !raw.isEmpty, raw != ".", raw != "..", !raw.contains("/"), !raw.contains("\\") else {
            throw APIError.invalidURL("\(prefix)/\(raw)")
        }
        return "\(prefix)/\(raw)"
    }

    enum WorkersSupport: Sendable {
        case supported
        case unsupported
        case unavailable
    }

    /// Checks whether `GET /api/workers` returns HTTP 200. Caches only definitive 200/404/405
    /// answers per network epoch so transient failures are retried instead of locking features off.
    func probeWorkers() async -> WorkersSupport {
        let epoch = networkEpoch
        if let cached = workersSupportCache, cached.epoch == epoch {
            return cached.supported ? .supported : .unsupported
        }
        let routes = orderedRoutes()
        guard !routes.isEmpty, config.isConfigured else { return .unavailable }
        for route in routes {
            guard epoch == networkEpoch else { return .unavailable }
            if !(await isVerified(route)) {
                do {
                    try await verify(route, timeout: 3.5)
                } catch {
                    if error.isCancellation { return .unavailable }
                    continue
                }
            }
            guard epoch == networkEpoch else { return .unavailable }
            do {
                let (status, _) = try await answer(
                    "GET", "/api/workers", queryItems: [], bodyData: nil, on: route, timeout: 10
                )
                guard epoch == networkEpoch else { return .unavailable }
                if status == 200 {
                    if config.activeRoute != route { config.activeRoute = route }
                    workersSupportCache = (epoch, true)
                    return .supported
                }
                if status == 404 || status == 405 {
                    workersSupportCache = (epoch, false)
                    return .unsupported
                }
                return .unavailable
            } catch {
                if error.isCancellation { return .unavailable }
                if case APIError.unauthorized = error { return .unavailable }
                if case APIError.forbidden = error { return .unavailable }
                continue
            }
        }
        return .unavailable
    }

    func probeWorkersSupport() async -> Bool {
        await probeWorkers() == .supported
    }

    /// Sends a step to `/api/sessions/{id}/do`, probing `GET /api/workers` before including
    /// `agent` or `clean`. Refuses clean hand-over unless Step 5 support is confirmed with 200,
    /// and omits `agent` on non-clean switches only after a definitive 404/405.
    func carryOutStep(
        _ step: Work.Action,
        sessionID: String,
        shown work: Work?,
        message: String? = nil,
        alsoAsks: [String] = [],
        agent: String? = nil,
        clean: Bool = false
    ) async throws -> Work? {
        struct Body: Encodable {
            let `do`: String
            let why: String?
            let asks: String?
            let message: String?
            let alsoAsks: [String]?
            let agent: String?
            let clean: Bool?

            enum CodingKeys: String, CodingKey {
                case `do`, why, asks, message, agent, clean
                case alsoAsks = "also_asks"
            }
        }

        let isClean = clean || step == .cleanSwitch
        let support: WorkersSupport = (agent != nil || isClean) ? await probeWorkers() : .supported
        if isClean && support != .supported {
            switch support {
            case .unsupported:
                throw APIError.serverError(
                    statusCode: 501,
                    message: "Update Hypergravity on your Mac to start a clean hand-over. Files are unchanged."
                )
            case .unavailable:
                throw APIError.serverError(
                    statusCode: 503,
                    message: agent.map(Copy.Workers.handOverFailed) ?? "Your Mac isn’t responding. Files are unchanged."
                )
            case .supported:
                break
            }
        }
        if !isClean && agent != nil && support == .unavailable {
            throw APIError.serverError(
                statusCode: 503,
                message: agent.map(Copy.Workers.handOverFailed) ?? "Your Mac isn’t responding. Files are unchanged."
            )
        }
        let actionName = step == .cleanSwitch ? Work.Action.switch.rawValue : step.rawValue
        let body = Body(
            do: actionName,
            why: work?.why,
            asks: work?.asks?.id,
            message: message,
            alsoAsks: alsoAsks.isEmpty ? nil : alsoAsks,
            agent: support == .supported ? agent : nil,
            clean: isClean ? true : nil
        )
        let path = try Self.safePathSegment(sessionID, under: "/api/sessions") + "/do"
        let reply: WorkAnswer = try await send(method: "POST", path: path, body: body, timeout: 900)
        return reply.work
    }

    func fetchWorkers(path: String? = nil, days: Int = 7) async throws -> WorkersResponse {
        let epoch = networkEpoch
        var query = [URLQueryItem(name: "days", value: String(days))]
        if let path, !path.isEmpty {
            query.append(URLQueryItem(name: "path", value: path))
        }
        do {
            let response: WorkersResponse = try await send(method: "GET", path: "/api/workers", queryItems: query, timeout: 20)
            if epoch == networkEpoch { workersSupportCache = (epoch, true) }
            return response
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            if epoch == networkEpoch { workersSupportCache = (epoch, false) }
            throw error
        }
    }

    func fetchWorkerRuns(
        agent: String? = nil,
        path: String? = nil,
        limit: Int = 50,
        offset: Int = 0
    ) async throws -> WorkerRunsResponse {
        var query = [
            URLQueryItem(name: "limit", value: String(limit)),
            URLQueryItem(name: "offset", value: String(offset)),
        ]
        if let agent, !agent.isEmpty { query.append(URLQueryItem(name: "agent", value: agent)) }
        if let path, !path.isEmpty { query.append(URLQueryItem(name: "path", value: path)) }
        return try await send(method: "GET", path: "/api/workers/runs", queryItems: query, timeout: 20)
    }

    func updateWorkerSettings(_ update: WorkerSettingsUpdate) async throws -> WorkerSettings {
        try await send(method: "PATCH", path: "/api/workers/settings", body: update, timeout: 20)
    }

    func createRace(_ request: CreateRaceRequest) async throws -> RaceComparison {
        try await send(method: "POST", path: "/api/races", body: request, timeout: 60)
    }

    func fetchRace(id: String) async throws -> RaceComparison {
        let path = try Self.safePathSegment(id, under: "/api/races")
        return try await send(method: "GET", path: path, timeout: 20)
    }

    func keepRace(id: String, sessionID: String) async throws -> RaceComparison {
        struct Body: Encodable {
            let sessionID: String
            enum CodingKeys: String, CodingKey { case sessionID = "session_id" }
        }
        let path = try Self.safePathSegment(id, under: "/api/races") + "/keep"
        return try await send(method: "POST", path: path, body: Body(sessionID: sessionID), timeout: 30)
    }

    func removeRaceLoser(id: String, confirm: Bool) async throws -> RaceComparison {
        struct Body: Encodable { let confirm: Bool }
        let path = try Self.safePathSegment(id, under: "/api/races") + "/remove-loser"
        return try await send(method: "POST", path: path, body: Body(confirm: confirm), timeout: 60)
    }

    func proposeGroup(_ request: GroupProposeRequest) async throws -> GroupSummary {
        try await send(method: "POST", path: "/api/groups/propose", body: request, timeout: 60)
    }

    func createGroup(_ group: GroupSummary) async throws -> GroupSummary {
        try await send(method: "POST", path: "/api/groups", body: group, timeout: 30)
    }

    func fetchGroups() async throws -> [GroupSummary] {
        let response: GroupsResponse = try await send(method: "GET", path: "/api/groups", timeout: 20)
        return response.groups
    }

    func fetchGroup(id: String) async throws -> GroupSummary {
        let path = try Self.safePathSegment(id, under: "/api/groups")
        return try await send(method: "GET", path: path, timeout: 20)
    }

    func updateGroup(id: String, _ patch: GroupPatchRequest) async throws -> GroupSummary {
        let path = try Self.safePathSegment(id, under: "/api/groups")
        return try await send(method: "PATCH", path: path, body: patch, timeout: 20)
    }

    func startGroup(id: String) async throws -> GroupSummary {
        let path = try Self.safePathSegment(id, under: "/api/groups") + "/start"
        return try await send(method: "POST", path: path, timeout: 60)
    }

    func landGroup(id: String) async throws -> GroupSummary {
        let path = try Self.safePathSegment(id, under: "/api/groups") + "/land"
        return try await send(method: "POST", path: path, timeout: 900)
    }
}

extension APIClient: EventsHelper {}
