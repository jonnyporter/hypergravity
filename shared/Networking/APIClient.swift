import Darwin
import Foundation

struct SessionContext: Decodable, Equatable, Sendable {
    let used, limit: Int
    let estimated, compacted, canCompact, busy: Bool
    let revision: String
    let compactEstimate: Int?

    enum CodingKeys: String, CodingKey {
        case used, limit, estimated, compacted, busy, revision
        case canCompact = "can_compact", compactEstimate = "compact_estimate"
    }

    var fraction: Double { min(1, max(0, Double(used) / Double(max(1, limit)))) }
    var remaining: Int { max(0, limit - used) }
    var percent: String {
        if fraction > 0, fraction < 0.01 { return "<1%" }
        return "\(min(fraction < 1 ? 99 : 100, Int((fraction * 100).rounded())))%"
    }

    enum Action: String { case compact, restore }
}

private struct ContextReply: Decodable {
    let value: SessionContext?

    enum Key: String, CodingKey { case supported }

    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: Key.self)
        value = try data.decode(Bool.self, forKey: .supported) ? SessionContext(from: decoder) : nil
    }
}

protocol BinaryResponse: Decodable {
    init(bytes: Data)
}

enum APIError: LocalizedError, Sendable {
    case notConfigured
    case invalidURL(String)
    case unauthorized
    case forbidden(String)
    case untrustedServer(String)
    case sourceFileMissing(String)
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
        case .sourceFileMissing:
            return 404
        case .refused:
            return 409
        default:
            return nil
        }
    }

    var isTerminalAuthOrNotFound: Bool {
        switch self {
        case .unauthorized, .forbidden, .untrustedServer, .sourceFileMissing:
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
            return Copy.Transport.unpaired
        case let .invalidURL(raw):
            return Copy.Transport.invalidAddress("\(raw)")
        case .unauthorized:
            return Copy.Transport.rejectedKey
        case let .forbidden(message):
            return message.isEmpty ? Copy.Transport.denied : message
        // The words inside some of these are for a developer, not for the screen.
        case .untrustedServer:
            return Copy.Transport.untrustedServer
        case let .serverError(statusCode, message):
            if isMissingRoute || (statusCode == 405 && message == "Method Not Allowed") {
                return Copy.Transport.updateMac
            }
            return message.isEmpty ? Copy.Transport.serverError("\(statusCode)") : message
        case let .sourceFileMissing(message):
            return message
        case let .refused(message, _):
            return message.isEmpty ? Copy.Row.changedMeanwhile : message
        case .networkError:
            return Copy.Transport.notResponding
        case .relay(.macNotThere):
            return Copy.Transport.relayOffline
        case .relay(.tooManyDevices):
            return Copy.Transport.relayFull
        case .relay(.keyRefused):
            return Copy.Transport.relayRejectedKey
        case .relay(.replyTooLarge):
            return Copy.Transport.replyTooLarge
        case .decodingError:
            return Copy.Transport.invalidReply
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
        case let .closed(code, reason) where [4404, 4503, 4507].contains(code):
            return APIError.serverError(statusCode: code - 4000, message: reason)
        case let .relay(problem): return APIError.relay(problem)
        case .tooLarge: return APIError.serverError(statusCode: 413, message: "")
        case let problem?: return APIError.networkError("\(problem)")
        case nil: return error
        }
    }
}

private struct FastAPIErrorBody: Decodable {
    let code: String?
    let detail: String?
    let error: String?
    let message: String?
    /// Where the session stands, when a step was refused.
    let work: Work?

    enum CodingKeys: CodingKey { case code, detail, error, message, work }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        code = try? c.decode(String.self, forKey: .code)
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

    static func isSameOrigin(_ lhs: URL, _ rhs: URL) -> Bool {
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
    private(set) var diskLine: String?
    private var diskListeners: [UUID: AsyncStream<String?>.Continuation] = [:]

    func diskNotices() -> AsyncStream<String?> {
        let id = UUID()
        let (stream, listener) = AsyncStream<String?>.makeStream(bufferingPolicy: .bufferingNewest(1))
        diskListeners[id] = listener
        listener.yield(diskLine)
        listener.onTermination = { [weak self] _ in
            Task { await self?.removeDiskListener(id) }
        }
        return stream
    }

    private func removeDiskListener(_ id: UUID) {
        diskListeners[id] = nil
    }

    func showDiskNotice(_ line: String?) {
        guard line != diskLine else { return }
        diskLine = line
        for listener in diskListeners.values { listener.yield(line) }
    }

    private let presenter: SurePrompt.Present?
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

    init(config: ConnectionConfig, urlSessionConfiguration: URLSessionConfiguration = .default,
         decoder: JSONDecoder = JSONDecoder(), presenter: SurePrompt.Present? = nil) {
        self.presenter = presenter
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
        self.decoder = decoder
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
            throw APIError.untrustedServer("The other side isn’t your paired computer.")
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
            case .lan: route == routes.last ? timeout : min(timeout, 2.5)
            case .tailscale: route == routes.last ? timeout : min(timeout, 2.5)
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

    func prepareBypass(_ request: CreateSessionRequest, on serverID: String) async throws -> Sure.Decision {
        let epoch = networkEpoch
        guard request.agentMode == .bypass, config.serverID == serverID, !serverID.isEmpty,
              let decision = try await prepare(path: "/api/sessions", body: request),
              decision.facts.code != nil, epoch == networkEpoch else { throw APIError.notConfigured }
        return decision
    }

    func createSession(_ requestBody: CreateSessionRequest, bypassDefault: String? = nil) async throws -> SessionSummary {
        // A device default covers only new sessions on the same Mac. Bind each write to its own preview.
        if requestBody.agentMode == .bypass, let bypassDefault {
            let decision = try await prepareBypass(requestBody, on: bypassDefault)
            return try await Sure.$approval.withValue(decision) {
                try await send(method: "POST", path: "/api/sessions", body: requestBody, timeout: 300)
            }
        }
        // The project may prepare several worktrees before the first message.
        return try await send(method: "POST", path: "/api/sessions", body: requestBody, timeout: 300)
    }

    func sessionContext(id: String) async throws -> SessionContext? {
        let reply: ContextReply = try await send(method: "GET", path: "/api/sessions/\(id)/context", timeout: 12)
        return reply.value
    }

    func changeContext(id: String, action: SessionContext.Action, revision: String) async throws -> SessionContext {
        try await send(method: "POST", path: "/api/sessions/\(id)/context",
                       body: ["action": action.rawValue, "revision": revision], timeout: 15)
    }

    func fetchSessionDetail(id: String) async throws -> SessionDetail {
        try await send(method: "GET", path: "/api/sessions/\(id)", timeout: 15)
    }

    func deliver(sessionID: String, request: WaitingMessage.Request) async throws -> WaitingMessage.Reply {
        guard request.serverID == config.serverID else { throw CancellationError() }
        return try await send(method: "POST", path: "/api/sessions/\(sessionID)/outbox", body: request, timeout: 60)
    }

    func branch(sessionID: String, request: BranchRequest) async throws -> BranchRequest.Result {
        if request.lastID == nil {
            return try await send(method: "POST", path: "/api/sessions/\(sessionID)/fork", body: request, timeout: 30)
        }
        return try await send(method: "POST", path: "/api/sessions/\(sessionID)/rewind", body: request, timeout: 120)
    }

    func updateSession(id: String, request: UpdateSessionRequest) async throws -> SessionSummary {
        try await send(method: "PATCH", path: "/api/sessions/\(id)", body: request, timeout: 15)
    }

    /// The folder of work without a project becomes one, where it is.
    func makeProject(of id: String) async throws -> SessionSummary {
        try await send(method: "POST", path: "/api/sessions/\(id)/project", timeout: 15)
    }

    func moveSteer(sessionID: String, id: String, group: String, order: [String], target: String) async throws {
        struct Move: Encodable {
            let group: String
            let order: [String]
            let target: String
        }
        let _: [String: Bool] = try await send(
            method: "PATCH", path: "/api/sessions/\(sessionID)/steers/\(id)",
            body: Move(group: group, order: order, target: target), timeout: 15
        )
    }

    func changeSteer(sessionID: String, id: String, original: String, content: String?) async throws {
        struct Change: Encodable {
            let original: String
            let content: String?
            let interrupt: Bool
        }
        let body = Change(original: original, content: content, interrupt: content == nil)
        let _: [String: Bool] = try await send(
            method: "PATCH", path: "/api/sessions/\(sessionID)/steers/\(id)", body: body, timeout: 15
        )
    }

    /// Gives a file that a step emptied its text from before.
    func putBack(sessionID: String, callID: String) async throws {
        let _: [String: Bool] = try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/steps/\(callID)/put-back", timeout: 30
        )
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

    /// A replacement pairing reviews both ends before either set of keys is lost.
    func reviewDeparture(_ question: Sure) async throws -> Sure.Decision {
        let method = "DELETE"
        let target = "/api/devices/me"
        var route = config.activeRoute
        if !(await isVerified(route)) { (route, _) = try await probeFastestRoute(timeout: 3.5) }
        let epoch = networkEpoch
        guard let reviewed = try await preview(question, method: method, target: target, bodyData: nil,
                                               on: route, epoch: epoch) else { throw CancellationError() }
        var combined = question
        combined.facts.append(contentsOf: reviewed.facts)
        combined.warning = reviewed.warning ?? question.warning
        combined.code = reviewed.code
        return Sure.Decision(client: ObjectIdentifier(self), epoch: epoch, method: method, target: target,
                             body: nil, facts: combined)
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
        request.setValue(AppLanguage.current, forHTTPHeaderField: "Accept-Language")
        request.setValue("1", forHTTPHeaderField: "X-Hypergravity-Sure")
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
        try await send(method: method, path: path, queryItems: queryItems, bytes: nil, timeout: timeout)
    }

    /// `bytes` go as they are, such as a part of a document.
    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem] = [],
        bytes: Data?,
        timeout: TimeInterval
    ) async throws -> Response {
        try await sendRaw(method: method, path: path, queryItems: queryItems, bodyData: bytes, timeout: timeout)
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
            let epoch = networkEpoch
            var route = routes[0]
            if !(await isVerified(route)) { (route, _) = try await probeFastestRoute(timeout: min(timeout, 3.5)) }
            guard networkEpoch == epoch else { throw APIError.notConfigured }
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
        if let binary = Response.self as? any BinaryResponse.Type,
           let result = binary.init(bytes: data) as? Response { return result }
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
        let (status, data) = try await reviewed(
            method, path, queryItems: queryItems, bodyData: bodyData, on: route,
            timeout: route == .wormhole ? max(timeout, 12) : timeout
        )
        if status == 507 {
            showDiskNotice(extractErrorMessage(from: data))
        } else if diskLine != nil, method == "GET", path == "/api/sessions", status == 200 {
            showDiskNotice(nil)
        }
        switch status {
        case 300...399:
            isVerifiedHere = false
            throw APIError.untrustedServer("Blocked an unexpected redirect (\(status)).")
        case 401: throw APIError.unauthorized
        case 403: throw APIError.forbidden(extractErrorMessage(from: data))
        default: return (status, data)
        }
    }

    /// Keep the decision on the connection that showed the facts.
    private func reviewed(
        _ method: String, _ path: String, queryItems: [URLQueryItem], bodyData: Data?,
        on route: ActiveRoute, timeout: TimeInterval
    ) async throws -> (status: Int, data: Data) {
        guard ["PUT", "POST", "DELETE", "PATCH"].contains(method) else {
            return try await transfer(method, path, queryItems: queryItems, bodyData: bodyData, on: route, timeout: timeout)
        }
        let epoch = networkEpoch
        let application = await SurePrompt.presenter
        let present = presenter ?? application
        var code: String?
        if let draft = Sure.draft(method: method, path: path, body: bodyData) {
            if let choice = Sure.approval {
                guard choice.client == ObjectIdentifier(self), choice.epoch == epoch,
                      choice.method == method, choice.target == (try Self.buildTarget(path: path, queryItems: queryItems)),
                      choice.body == (try Sure.normalized(bodyData)) else { throw CancellationError() }
                code = choice.facts.code
            } else if let present {
                let target = try Self.buildTarget(path: path, queryItems: queryItems)
                let question = await SurePrompt(draft, client: self) {
                    try await self.preview(draft, method: method, target: target, bodyData: bodyData, on: route, epoch: epoch)
                }
                code = try await present(question)?.code
            }
        }
        while true {
            try Task.checkCancellation()
            guard networkEpoch == epoch else { throw APIError.notConfigured }
            let reply = try await transfer(method, path, queryItems: queryItems, bodyData: bodyData,
                                           confirmation: code, on: route, timeout: timeout)
            guard reply.status == 409, let fresh = try Sure.replacement(reply.data) else { return reply }
            if let update = Sure.update {
                await update.receive(fresh)
                throw CancellationError()
            }
            guard Sure.approval == nil, let present else { return reply }
            guard let confirmed = try await present(SurePrompt(fresh, client: self)) else { throw CancellationError() }
            code = confirmed.code
        }
    }

    private func preview(
        _ draft: Sure, method: String, target: String, bodyData: Data?, on route: ActiveRoute, epoch: Int
    ) async throws -> Sure? {
        guard epoch == networkEpoch else { throw APIError.notConfigured }
        let body = try Sure.proposal(method: method, target: target, body: bodyData)
        let (status, data) = try await transfer("POST", "/api/sure", bodyData: body, on: route, timeout: 45)
        guard epoch == networkEpoch else { throw APIError.notConfigured }
        if status == 404 || status == 405 {
            var legacy = draft
            legacy.warning = Copy.Sure.old
            return legacy
        }
        guard status == 200 else { throw failure(status, data) }
        return try Sure.decode(data)
    }

    func prepare<Body: Encodable & Sendable>(
        method: String = "POST", path: String, body proposed: Body
    ) async throws -> Sure.Decision? {
        let body = try encoder.encode(proposed)
        guard let draft = Sure.draft(method: method, path: path, body: body) else { return nil }
        var route = config.activeRoute
        if !(await isVerified(route)) { (route, _) = try await probeFastestRoute(timeout: 3.5) }
        let epoch = networkEpoch
        let target = try Self.buildTarget(path: path, queryItems: [])
        guard let facts = try await preview(draft, method: method, target: target, bodyData: body, on: route, epoch: epoch)
        else { return nil }
        return Sure.Decision(client: ObjectIdentifier(self), epoch: epoch, method: method, target: target,
                           body: try Sure.normalized(body), facts: facts)
    }

    /// One request on one way: through the channel of a phone, or in plain HTTP on this same Mac.
    private func transfer(
        _ method: String,
        _ path: String,
        queryItems: [URLQueryItem] = [],
        bodyData: Data? = nil,
        withKey: Bool = true,
        confirmation: String? = nil,
        on route: ActiveRoute,
        timeout: TimeInterval
    ) async throws -> (status: Int, data: Data) {
        let target = try Self.buildTarget(path: path, queryItems: queryItems)
        var headers = ["Accept": "application/json", "Accept-Language": AppLanguage.current]
        if bodyData != nil { headers["Content-Type"] = "application/json" }
        if method != "GET" && method != "HEAD" {
            headers["X-Hypergravity-Sure"] = "1"
            headers["X-Hypergravity-Test-Diff"] = "1"
            headers["X-Hypergravity-Code"] = confirmation
        }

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

    /// What the preview proxy of the helper answers, untouched: status, headers and bytes. `target` is
    /// a path under `/api/sessions/{id}/preview/proxy/` with its query, already percent encoded. Only a
    /// read is tried another way when one way fails.
    func previewExchange(
        method: String,
        target: String,
        headers: [String: String],
        body: Data?,
        timeout: TimeInterval = 30
    ) async throws -> (status: Int, headers: [String: String], body: Data) {
        guard PreviewAddress.isProxyTarget(target), config.isConfigured else { throw APIError.notConfigured }
        var headers = headers
        headers["X-Hypergravity-Sure"] = "1"
        let routes = orderedRoutes()
        let isRead = ["GET", "HEAD", "OPTIONS"].contains(method)
        var failures: [Error] = []
        for route in isRead ? routes : Array(routes.prefix(1)) {
            do {
                if !(await isVerified(route)) { try await verify(route, timeout: min(timeout, 3.5)) }
                if let channel = try channel(for: route) {
                    do {
                        return try await channel.request(method, target, headers: headers, body: body, timeout: timeout)
                    } catch {
                        throw APIError.from(error)
                    }
                }
                guard let url = URL(string: config.normalizedLANURL + target) else { throw APIError.invalidURL(target) }
                var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: timeout)
                request.httpMethod = method
                request.httpBody = body
                request.allHTTPHeaderFields = headers
                request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
                let (data, response) = try await performData(request)
                guard let http = response as? HTTPURLResponse else { throw APIError.networkError("Invalid response from server.") }
                var answered: [String: String] = [:]
                for (name, value) in http.allHeaderFields {
                    if let name = name as? String, let value = value as? String { answered[name.lowercased()] = value }
                }
                return (http.statusCode, answered, data)
            } catch let error as APIError {
                switch error {
                case .networkError, .untrustedServer, .relay: failures.append(error)
                default: throw error
                }
            }
        }
        throw Self.worst(failures)
    }

    static func buildTarget(path: String, queryItems: [URLQueryItem]) throws -> String {
        var parts = URLComponents()
        parts.path = path
        if !queryItems.isEmpty {
            parts.queryItems = queryItems
            // Foundation leaves literal '+' unencoded in query items, which Starlette decodes as spaces (M09).
            parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        guard let target = parts.string, target.hasPrefix("/") else { throw APIError.invalidURL(path) }
        return target
    }

    // MARK: - Streaming raw downloads and byte ranges

    /// Reads one bounded byte range without buffering more than `downloadChunkBytes` in RAM.
    func fetchByteRange(
        path: String,
        queryItems: [URLQueryItem] = [],
        start: Int64,
        length: Int,
        timeout: TimeInterval = 30
    ) async throws -> RawByteRange {
        guard start >= 0, length > 0 else {
            throw APIError.serverError(statusCode: 416, message: Copy.Docs.couldNotOpenFile)
        }
        let routes = orderedRoutes()
        guard !routes.isEmpty, config.isConfigured else { throw APIError.notConfigured }
        let target = try Self.buildTarget(path: path, queryItems: queryItems)
        let clampedLength = min(length, RawDownloadPolicy.downloadChunkBytes)
        let end = start + Int64(clampedLength) - 1
        let rangeHeader = "bytes=\(start)-\(end)"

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
                let result = try await fetchByteRangeOnce(
                    target: target,
                    rangeHeader: rangeHeader,
                    start: start,
                    length: clampedLength,
                    on: route,
                    timeout: route == .wormhole ? max(timeout, 12) : timeout
                )
                if config.activeRoute != route { config.activeRoute = route }
                return result
            } catch is CancellationError {
                throw CancellationError()
            } catch let error as APIError {
                switch error {
                case .networkError, .untrustedServer, .relay: failures.append(error)
                default: throw error
                }
            }
        }
        throw Self.worst(failures)
    }

    private func fetchByteRangeOnce(
        target: String,
        rangeHeader: String,
        start: Int64,
        length: Int,
        on route: ActiveRoute,
        timeout: TimeInterval
    ) async throws -> RawByteRange {
        var headers = ["Accept": "*/*", "Range": rangeHeader, "Accept-Language": AppLanguage.current]
        if let channel = try channel(for: route) {
            do {
                let answer = try await channel.start("GET", target, headers: headers, body: nil, timeout: timeout)
                let head = RawStreamHead(status: answer.status, headers: answer.headers)
                if checkStreamStatus(head) != nil {
                    let body = try await readErrorPrefix(from: answer)
                    let err = Self.statusError(head.status, body)
                    if case .untrustedServer = err { isVerifiedHere = false }
                    throw err
                }
                if head.status == 416 {
                    let parsed = ContentRange.parse(head.headers["content-range"])
                    if let total = parsed?.total, start >= total {
                        return RawByteRange(data: Data(), start: start, totalSize: total, contentType: head.headers["content-type"])
                    }
                    throw APIError.serverError(statusCode: 416, message: Copy.Docs.couldNotOpenFile)
                }
                let range = ContentRange.parse(head.headers["content-range"])
                let contentType = head.headers["content-type"]
                if head.status == 206 {
                    guard let range, range.start == start else {
                        throw APIError.serverError(statusCode: 502, message: Copy.Docs.couldNotOpenFile)
                    }
                    var buffer = Data()
                    buffer.reserveCapacity(min(length, 64 * 1024))
                    for try await chunk in answer {
                        try Task.checkCancellation()
                        let room = length - buffer.count
                        guard room > 0 else { break }
                        buffer.append(chunk.prefix(room))
                    }
                    return RawByteRange(data: buffer, start: start, totalSize: range.total, contentType: contentType)
                }
                guard head.status == 200 else {
                    let body = try await readErrorPrefix(from: answer)
                    throw failure(head.status, body)
                }
                // Server ignored Range. Only slice if skipping stays within one chunk cap.
                let skipLimit = Int64(RawDownloadPolicy.downloadChunkBytes)
                guard start <= skipLimit else {
                    throw APIError.serverError(statusCode: 501, message: Copy.Docs.updateMacForPreviews)
                }
                var skipped: Int64 = 0
                var buffer = Data()
                for try await chunk in answer {
                    try Task.checkCancellation()
                    var slice = chunk[...]
                    if skipped < start {
                        let drop = min(Int64(slice.count), start - skipped)
                        slice = slice.dropFirst(Int(drop))
                        skipped += drop
                    }
                    if !slice.isEmpty {
                        let room = length - buffer.count
                        buffer.append(slice.prefix(room))
                        if buffer.count >= length { break }
                    }
                }
                let declaredTotal = head.headers["content-length"].flatMap(Int64.init)
                return RawByteRange(data: buffer, start: start, totalSize: declaredTotal, contentType: contentType)
            } catch {
                throw APIError.from(error)
            }
        }

        guard let url = URL(string: config.normalizedLANURL + target) else { throw APIError.invalidURL(target) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: timeout)
        request.httpMethod = "GET"
        headers["Authorization"] = "Bearer \(config.token)"
        request.allHTTPHeaderFields = headers
        return try await BoundedRangeLoader.load(
            session: session,
            request: request,
            start: start,
            length: length,
            errorFactory: { status, data in Self.statusError(status, data) }
        )
    }

    /// Downloads a raw file directly to a protected temp file, bypassing `MacChannel.maxReply`
    /// (64 MB on `.wormhole`) via `MacChannel.start` and 4 MB chunked `Range` requests.
    func downloadFile(
        path: String,
        queryItems: [URLQueryItem] = [],
        fileExtension: String? = nil,
        expectedSize: Int64? = nil,
        maxBytes: Int64 = RawDownloadPolicy.hardCapBytes,
        onProgress: (@Sendable (Int64, Int64?) -> Void)? = nil,
        timeout: TimeInterval = 60
    ) async throws -> URL {
        let cap = min(max(0, maxBytes), RawDownloadPolicy.hardCapBytes)
        if let expectedSize, expectedSize > cap {
            throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
        }
        let routes = orderedRoutes()
        guard !routes.isEmpty, config.isConfigured else { throw APIError.notConfigured }
        let target = try Self.buildTarget(path: path, queryItems: queryItems)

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
                let url = try await downloadFileOnce(
                    target: target,
                    fileExtension: fileExtension,
                    maxBytes: cap,
                    onProgress: onProgress,
                    on: route,
                    timeout: route == .wormhole ? max(timeout, 30) : timeout
                )
                if config.activeRoute != route { config.activeRoute = route }
                return url
            } catch is CancellationError {
                throw CancellationError()
            } catch let error as APIError {
                switch error {
                case .networkError, .untrustedServer, .relay: failures.append(error)
                default: throw error
                }
            }
        }
        throw Self.worst(failures)
    }

    private func downloadFileOnce(
        target: String,
        fileExtension: String?,
        maxBytes: Int64,
        onProgress: (@Sendable (Int64, Int64?) -> Void)?,
        on route: ActiveRoute,
        timeout: TimeInterval
    ) async throws -> URL {
        if let channel = try channel(for: route) {
            return try await RawStreamDownloader.download(
                fileExtension: fileExtension,
                chunkSize: RawDownloadPolicy.downloadChunkBytes,
                maxBytes: maxBytes,
                onProgress: onProgress,
                errorFactory: { status, data in Self.statusError(status, data) }
            ) { rangeHeader, onHead, onChunk in
                var headers = ["Accept": "*/*", "Accept-Language": AppLanguage.current]
                if let rangeHeader { headers["Range"] = rangeHeader }
                do {
                    let answer = try await channel.start("GET", target, headers: headers, body: nil, timeout: timeout)
                    let head = RawStreamHead(status: answer.status, headers: answer.headers)
                    try onHead(head)
                    for try await chunk in answer {
                        try Task.checkCancellation()
                        try onChunk(chunk)
                    }
                    return head
                } catch {
                    throw APIError.from(error)
                }
            }
        }

        guard let url = URL(string: config.normalizedLANURL + target) else { throw APIError.invalidURL(target) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: timeout)
        request.httpMethod = "GET"
        request.setValue("*/*", forHTTPHeaderField: "Accept")
        request.setValue(AppLanguage.current, forHTTPHeaderField: "Accept-Language")
        request.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")

        let delegate = FileDownloadDelegate(maxBytes: maxBytes, onProgress: onProgress)
        let downloaded: URL
        let response: URLResponse
        do {
            (downloaded, response) = try await session.download(for: request, delegate: delegate)
        } catch is CancellationError {
            throw CancellationError()
        } catch let urlError as URLError {
            if delegate.didExceedLimit {
                throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
            }
            if delegate.didBlockRedirect {
                isVerifiedHere = false
                throw APIError.untrustedServer("Blocked an unexpected redirect.")
            }
            if urlError.code == .cancelled || Task.isCancelled {
                throw CancellationError()
            }
            throw APIError.networkError(urlError.localizedDescription)
        } catch {
            throw APIError.networkError(error.localizedDescription)
        }
        defer { PreviewTempFile.remove(downloaded) }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response from server.")
        }
        guard (200...299).contains(http.statusCode) else {
            let body = Self.readPrefix(from: downloaded, maxBytes: 64 * 1024)
            throw errorForStatus(http.statusCode, data: body)
        }
        let contentLength = http.value(forHTTPHeaderField: "Content-Length").flatMap(Int64.init)
        if let contentLength, contentLength > maxBytes {
            throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
        }
        let actualSize = (try? FileManager.default.attributesOfItem(atPath: downloaded.path)[.size] as? NSNumber)?.int64Value ?? 0
        if actualSize > maxBytes {
            throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
        }
        return try PreviewTempFile.persistDownloaded(downloaded, fileExtension: fileExtension, maxBytes: maxBytes)
    }

    private func checkStreamStatus(_ head: RawStreamHead) -> Int? {
        switch head.status {
        case 200...299, 416: return nil
        default: return head.status
        }
    }

    private func errorForStatus(_ status: Int, data: Data) -> APIError {
        let error = Self.statusError(status, data)
        if case .untrustedServer = error { isVerifiedHere = false }
        return error
    }

    nonisolated static func statusError(_ status: Int, _ data: Data) -> APIError {
        let decoder = JSONDecoder()
        let parsed = try? decoder.decode(FastAPIErrorBody.self, from: data)
        let message: String
        if let detail = parsed?.detail, !detail.isEmpty {
            message = detail
        } else if let error = parsed?.error, !error.isEmpty {
            message = error
        } else if let msg = parsed?.message, !msg.isEmpty {
            message = msg
        } else {
            message = ""
        }
        switch status {
        case 300...399:
            return .untrustedServer("Blocked an unexpected redirect (\(status)).")
        case 401:
            return .unauthorized
        case 403:
            return .forbidden(message)
        case 404 where parsed?.code == "source_file_missing":
            return .sourceFileMissing(message)
        case 409:
            if let work = parsed?.work { return .refused(message, work) }
            return .serverError(statusCode: status, message: message)
        default:
            return .serverError(statusCode: status, message: message)
        }
    }

    private func readErrorPrefix(from answer: MacChannel.Answer, maxBytes: Int = 64 * 1024) async throws -> Data {
        var collected = Data()
        for try await chunk in answer {
            try Task.checkCancellation()
            let room = maxBytes - collected.count
            guard room > 0 else { break }
            collected.append(chunk.prefix(room))
        }
        return collected
    }

    private static func readPrefix(from url: URL, maxBytes: Int) -> Data {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return Data() }
        defer { try? handle.close() }
        return (try? handle.read(upToCount: maxBytes)) ?? Data()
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
        if statusCode == 404 { return Self.statusError(statusCode, data) }
        let body = try? decoder.decode(FastAPIErrorBody.self, from: data)
        let message = errorMessage(body)
        if statusCode == 409, let work = body?.work {
            return .refused(message, work)
        }
        return .serverError(statusCode: statusCode, message: message)
    }

    private func extractErrorMessage(from data: Data) -> String {
        errorMessage(try? decoder.decode(FastAPIErrorBody.self, from: data))
    }

    private func errorMessage(_ body: FastAPIErrorBody?) -> String {
        if let parsed = body {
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
        model: String? = nil,
        clean: Bool = false
    ) async throws -> Work? {
        struct Body: Encodable {
            let `do`: String
            let why: String?
            let asks: String?
            let message: String?
            let alsoAsks: [String]?
            let agent: String?
            let model: String?
            let clean: Bool?

            enum CodingKeys: String, CodingKey {
                case `do`, why, asks, message, agent, model, clean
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
                    message: Copy.Socket.updateHypergravityOnYourMacTo
                )
            case .unavailable:
                throw APIError.serverError(
                    statusCode: 503,
                    message: agent.map(Copy.Workers.handOverFailed) ?? Copy.Socket.yourMacIsntRespondingFilesAre
                )
            case .supported:
                break
            }
        }
        if !isClean && agent != nil && support == .unavailable {
            throw APIError.serverError(
                statusCode: 503,
                message: agent.map(Copy.Workers.handOverFailed) ?? Copy.Socket.yourMacIsntRespondingFilesAre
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
            model: support == .supported ? model : nil,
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
        try await send(method: "POST", path: "/api/groups", body: GroupDraft(group: group), timeout: 30)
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

// MARK: - Preview Download Policy, Range Parsing, and Streaming

enum RawDownloadPolicy {
    static let autoDownloadLimitBytes: Int64 = 50 * 1024 * 1024
    static let hardCapBytes: Int64 = 250 * 1024 * 1024
    static let downloadChunkBytes = 4 * 1024 * 1024
    static let mediaRangeChunkBytes = 2 * 1024 * 1024
}

struct ContentRange: Equatable, Sendable {
    let start: Int64?
    let end: Int64?
    let total: Int64?

    static func parse(_ raw: String?) -> ContentRange? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.lowercased().hasPrefix("bytes ") else { return nil }
        let rest = trimmed.dropFirst(6).trimmingCharacters(in: .whitespaces)
        let parts = rest.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 2 else { return nil }
        let totalPart = parts[1].trimmingCharacters(in: .whitespaces)
        let total: Int64?
        if totalPart == "*" {
            total = nil
        } else if let parsed = Int64(totalPart), parsed >= 0 {
            total = parsed
        } else {
            return nil
        }
        let rangePart = parts[0].trimmingCharacters(in: .whitespaces)
        if rangePart == "*" {
            return ContentRange(start: nil, end: nil, total: total)
        }
        let bounds = rangePart.split(separator: "-", omittingEmptySubsequences: false)
        guard bounds.count == 2,
              let start = Int64(bounds[0].trimmingCharacters(in: .whitespaces)),
              let end = Int64(bounds[1].trimmingCharacters(in: .whitespaces)),
              start >= 0, end >= start else {
            return nil
        }
        if let total, end >= total { return nil }
        return ContentRange(start: start, end: end, total: total)
    }
}

enum PreviewError {
    static func isRouteMissing(_ error: Error) -> Bool {
        (error as? APIError)?.isOlderHelperRoute == true
    }

    static func message(for error: Error, fallback: String = Copy.Docs.couldNotOpenFile) -> String {
        if isRouteMissing(error) { return Copy.Docs.updateMacForPreviews }
        guard let apiError = error as? APIError else { return fallback }
        switch apiError {
        case .relay(.replyTooLarge):
            return Copy.Docs.previewTooLarge
        case .networkError, .relay:
            return Copy.Docs.lostConnection
        case let .forbidden(message), let .serverError(_, message):
            return message.isEmpty ? fallback : message
        case .unauthorized:
            return apiError.localizedDescription
        default:
            return fallback
        }
    }
}

enum PreviewTempFile {
    static func sanitizedExtension(_ ext: String?) -> String {
        guard let ext else { return "" }
        let cleaned = ext.trimmingCharacters(in: CharacterSet(charactersIn: ". \t\r\n")).lowercased()
        let ascii = cleaned.filter { ($0 >= "a" && $0 <= "z") || ($0 >= "0" && $0 <= "9") }
        guard !ascii.isEmpty, ascii.count <= 12 else { return "" }
        return ".\(ascii)"
    }

    static func create(fileExtension: String? = nil) throws -> (url: URL, handle: FileHandle) {
        let dir = FileManager.default.temporaryDirectory
        let suffix = sanitizedExtension(fileExtension)
        for _ in 0..<8 {
            let url = dir.appendingPathComponent("hg-preview-\(UUID().uuidString)\(suffix)")
            let fd = open(url.path, O_CREAT | O_EXCL | O_RDWR | O_NOFOLLOW, 0o600)
            if fd >= 0 {
                #if os(iOS)
                try? FileManager.default.setAttributes(
                    [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                    ofItemAtPath: url.path
                )
                #endif
                return (url, FileHandle(fileDescriptor: fd, closeOnDealloc: true))
            }
            if errno != EEXIST {
                throw CocoaError(.fileWriteUnknown)
            }
        }
        throw CocoaError(.fileWriteFileExists)
    }

    /// Moves a freshly downloaded temp file onto a unique `0o600` path, falling back to a bounded
    /// chunked copy across volumes so files never exceed `maxBytes`.
    static func persistDownloaded(_ source: URL, fileExtension: String?, maxBytes: Int64) throws -> URL {
        let (destination, handle) = try create(fileExtension: fileExtension)
        var keep = false
        defer {
            try? handle.close()
            if !keep { remove(destination) }
        }
        let replaced = rename(source.path, destination.path)
        if replaced == 0 {
            _ = chmod(destination.path, 0o600)
            #if os(iOS)
            try? FileManager.default.setAttributes(
                [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                ofItemAtPath: destination.path
            )
            #endif
            keep = true
            return destination
        }
        let reader = try FileHandle(forReadingFrom: source)
        defer { try? reader.close() }
        var written: Int64 = 0
        while let piece = try reader.read(upToCount: 256 * 1024), !piece.isEmpty {
            try Task.checkCancellation()
            written += Int64(piece.count)
            guard written <= maxBytes else {
                throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
            }
            try handle.write(contentsOf: piece)
        }
        keep = true
        return destination
    }

    static func remove(_ url: URL?) {
        guard let url else { return }
        try? FileManager.default.removeItem(at: url)
    }
}

final class OwnedTempFile: Sendable {
    let url: URL

    init(url: URL) { self.url = url }
    deinit { PreviewTempFile.remove(url) }
}

struct RawStreamHead: Sendable {
    let status: Int
    /// Header keys are lowercased.
    let headers: [String: String]
}

typealias RawStreamFetcher = @Sendable (
    _ rangeHeader: String?,
    _ onHead: @Sendable (RawStreamHead) throws -> Void,
    _ onChunk: @Sendable (Data) throws -> Void
) async throws -> RawStreamHead

/// Writes a remote file straight to a protected temp file using 4 MB `Range` chunks when
/// supported, or a single pull-based stream when the helper returns `200 OK`.
enum RawStreamDownloader {
    private struct StopErrorBody: Error {}

    private final class ChunkState: @unchecked Sendable {
        private let lock = NSLock()
        var status = 0
        var headers: [String: String] = [:]
        var isError = false
        var errorBody = Data()
        var chunkWritten: Int64 = 0
        var totalWritten: Int64 = 0
        var expectedTotal: Int64?

        func setHead(_ head: RawStreamHead) {
            lock.lock()
            status = head.status
            headers = head.headers
            isError = !(200...299).contains(head.status) && head.status != 416
            lock.unlock()
        }

        func appendError(_ data: Data, maxBytes: Int = 64 * 1024) -> Bool {
            lock.lock()
            defer { lock.unlock() }
            let room = maxBytes - errorBody.count
            guard room > 0 else { return false }
            errorBody.append(data.prefix(room))
            return true
        }

        func recordWrite(_ count: Int64) {
            lock.lock()
            chunkWritten += count
            totalWritten += count
            lock.unlock()
        }

        func snapshot() -> (status: Int, headers: [String: String], isError: Bool, errorBody: Data, chunkWritten: Int64, totalWritten: Int64, expectedTotal: Int64?) {
            lock.lock()
            defer { lock.unlock() }
            return (status, headers, isError, errorBody, chunkWritten, totalWritten, expectedTotal)
        }
    }

    static func download(
        fileExtension: String? = nil,
        chunkSize: Int = RawDownloadPolicy.downloadChunkBytes,
        maxBytes: Int64 = RawDownloadPolicy.hardCapBytes,
        onProgress: (@Sendable (Int64, Int64?) -> Void)? = nil,
        errorFactory: @Sendable (Int, Data) -> APIError = { status, _ in APIError.serverError(statusCode: status, message: "") },
        fetch: RawStreamFetcher
    ) async throws -> URL {
        let safeChunkSize = max(1, min(chunkSize, RawDownloadPolicy.downloadChunkBytes))
        let cap = max(0, maxBytes)
        let (tempURL, handle) = try PreviewTempFile.create(fileExtension: fileExtension)
        var keepFile = false
        defer {
            try? handle.close()
            if !keepFile { PreviewTempFile.remove(tempURL) }
        }

        var offset: Int64 = 0
        var knownTotal: Int64?
        var knownETag: String?
        var knownLastModified: String?

        while true {
            try Task.checkCancellation()
            let requestEnd = knownTotal.map { min(offset + Int64(safeChunkSize) - 1, $0 - 1) } ?? (offset + Int64(safeChunkSize) - 1)
            let rangeHeader = "bytes=\(offset)-\(requestEnd)"
            let state = ChunkState()
            state.totalWritten = offset
            state.expectedTotal = knownTotal

            let currentOffset = offset
            let currentTotal = knownTotal
            let currentETag = knownETag
            let currentLastModified = knownLastModified
            do {
                _ = try await fetch(rangeHeader, { head in
                    state.setHead(head)
                    if !(200...299).contains(head.status), head.status != 416 {
                        return
                    }
                    if head.status == 416 {
                        return
                    }
                    if head.status == 200 {
                        guard currentOffset == 0 else {
                            throw APIError.serverError(statusCode: 502, message: Copy.Docs.previewChanged)
                        }
                        if let contentLength = head.headers["content-length"].flatMap(Int64.init) {
                            if contentLength > cap {
                                throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
                            }
                            state.expectedTotal = contentLength
                        }
                        return
                    }
                    guard head.status == 206 else {
                        throw APIError.serverError(statusCode: head.status, message: Copy.Docs.couldNotOpenFile)
                    }
                    guard let range = ContentRange.parse(head.headers["content-range"]),
                          let start = range.start,
                          let end = range.end,
                          start == currentOffset,
                          end >= start else {
                        throw APIError.serverError(statusCode: 502, message: Copy.Docs.couldNotOpenFile)
                    }
                    if let total = range.total {
                        if total > cap {
                            throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
                        }
                        if let currentTotal, currentTotal != total {
                            throw APIError.serverError(statusCode: 409, message: Copy.Docs.previewChanged)
                        }
                        state.expectedTotal = total
                    }
                    if end >= cap {
                        throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
                    }
                    if let currentETag, head.headers["etag"] != currentETag {
                        throw APIError.serverError(statusCode: 409, message: Copy.Docs.previewChanged)
                    }
                    if currentETag == nil, let currentLastModified, head.headers["last-modified"] != currentLastModified {
                        throw APIError.serverError(statusCode: 409, message: Copy.Docs.previewChanged)
                    }
                }, { chunk in
                    try Task.checkCancellation()
                    let snap = state.snapshot()
                    if snap.isError {
                        if !state.appendError(chunk) { throw StopErrorBody() }
                        return
                    }
                    if snap.status == 416 { return }
                    let nextTotal = snap.totalWritten + Int64(chunk.count)
                    guard nextTotal <= cap else {
                        throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
                    }
                    if !chunk.isEmpty {
                        try handle.write(contentsOf: chunk)
                        state.recordWrite(Int64(chunk.count))
                        onProgress?(nextTotal, snap.expectedTotal)
                    }
                })
            } catch is StopErrorBody {
                // Error prefix buffer reached its cap; status error is thrown below.
            }

            let snap = state.snapshot()
            if snap.isError {
                throw errorFactory(snap.status, snap.errorBody)
            }
            if snap.status == 416 {
                let parsed = ContentRange.parse(snap.headers["content-range"])
                if offset == 0, parsed?.total == 0 {
                    keepFile = true
                    return tempURL
                }
                if offset > 0, knownTotal == nil {
                    if parsed?.total == nil || parsed?.total == offset {
                        keepFile = true
                        return tempURL
                    }
                    throw APIError.serverError(statusCode: 409, message: Copy.Docs.previewChanged)
                }
                throw APIError.serverError(statusCode: 416, message: Copy.Docs.couldNotOpenFile)
            }
            if snap.status == 200 {
                if let expected = snap.expectedTotal, snap.chunkWritten != expected {
                    throw APIError.networkError("Download ended before all bytes arrived.")
                }
                keepFile = true
                return tempURL
            }
            guard let range = ContentRange.parse(snap.headers["content-range"]),
                  let start = range.start,
                  let end = range.end else {
                throw APIError.serverError(statusCode: 502, message: Copy.Docs.couldNotOpenFile)
            }
            guard end < cap else {
                throw APIError.serverError(statusCode: 413, message: Copy.Docs.previewTooLarge)
            }
            let promised = end - start + 1
            guard snap.chunkWritten == promised else {
                throw APIError.networkError("Download ended before all bytes arrived.")
            }
            if knownTotal == nil { knownTotal = range.total }
            if knownETag == nil { knownETag = snap.headers["etag"] }
            if knownLastModified == nil { knownLastModified = snap.headers["last-modified"] }
            offset += snap.chunkWritten

            if let knownTotal, offset >= knownTotal {
                keepFile = true
                return tempURL
            }
            if knownTotal == nil && snap.chunkWritten < Int64(safeChunkSize) {
                keepFile = true
                return tempURL
            }
            guard snap.chunkWritten > 0 else {
                throw APIError.networkError("Download stalled.")
            }
        }
    }
}

private final class FileDownloadDelegate: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    private let maxBytes: Int64
    private let onProgress: (@Sendable (Int64, Int64?) -> Void)?
    private let lock = NSLock()
    private var exceededLimit = false
    private var blockedRedirect = false

    var didExceedLimit: Bool { lock.lock(); defer { lock.unlock() }; return exceededLimit }
    var didBlockRedirect: Bool { lock.lock(); defer { lock.unlock() }; return blockedRedirect }

    init(maxBytes: Int64, onProgress: (@Sendable (Int64, Int64?) -> Void)?) {
        self.maxBytes = maxBytes
        self.onProgress = onProgress
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        guard let originalURL = task.originalRequest?.url,
              let targetURL = request.url,
              StrictRedirectDelegate.isSameOrigin(originalURL, targetURL) else {
            lock.lock()
            blockedRedirect = true
            lock.unlock()
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }

    func urlSession(
        _ session: URLSession,
        downloadTask: URLSessionDownloadTask,
        didWriteData bytesWritten: Int64,
        totalBytesWritten: Int64,
        totalBytesExpectedToWrite: Int64
    ) {
        let status = (downloadTask.response as? HTTPURLResponse)?.statusCode
        if let status, !(200...299).contains(status) { return }
        if totalBytesExpectedToWrite > maxBytes || totalBytesWritten > maxBytes {
            lock.lock()
            exceededLimit = true
            lock.unlock()
            downloadTask.cancel()
            return
        }
        onProgress?(totalBytesWritten, totalBytesExpectedToWrite > 0 ? totalBytesExpectedToWrite : nil)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {}
}

/// Fetches a single byte range over `URLSession` without buffering past `length` even when the
/// server ignores `Range` and sends a larger `200 OK` body.
private final class BoundedRangeLoader: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let start: Int64
    private let length: Int
    private let errorFactory: @Sendable (Int, Data) -> APIError
    private let lock = NSLock()
    private var continuation: CheckedContinuation<RawByteRange, Error>?
    private var task: URLSessionDataTask?
    private var isCancelled = false
    private var status = 0
    private var headers: [String: String] = [:]
    private var buffer = Data()
    private var skipped: Int64 = 0
    private var abortedEarly = false
    private var earlyResult: Result<RawByteRange, Error>?

    private init(start: Int64, length: Int, errorFactory: @escaping @Sendable (Int, Data) -> APIError) {
        self.start = start
        self.length = length
        self.errorFactory = errorFactory
    }

    static func load(
        session: URLSession,
        request: URLRequest,
        start: Int64,
        length: Int,
        errorFactory: @escaping @Sendable (Int, Data) -> APIError
    ) async throws -> RawByteRange {
        let loader = BoundedRangeLoader(start: start, length: length, errorFactory: errorFactory)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                loader.begin(session: session, request: request, continuation: continuation)
            }
        } onCancel: {
            loader.cancel()
        }
    }

    private func begin(session: URLSession, request: URLRequest, continuation: CheckedContinuation<RawByteRange, Error>) {
        lock.lock()
        if isCancelled {
            lock.unlock()
            continuation.resume(throwing: CancellationError())
            return
        }
        self.continuation = continuation
        let task = session.dataTask(with: request)
        task.delegate = self
        self.task = task
        lock.unlock()
        task.resume()
    }

    private func cancel() {
        lock.lock()
        isCancelled = true
        let current = task
        let pending = current == nil ? continuation : nil
        if current == nil { continuation = nil }
        lock.unlock()
        if let current {
            current.cancel()
        } else {
            pending?.resume(throwing: CancellationError())
        }
    }

    private func finish(_ result: Result<RawByteRange, Error>) {
        lock.lock()
        let cont = continuation
        continuation = nil
        task = nil
        lock.unlock()
        cont?.resume(with: result)
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        guard let originalURL = task.originalRequest?.url,
              let targetURL = request.url,
              StrictRedirectDelegate.isSameOrigin(originalURL, targetURL) else {
            lock.lock()
            abortedEarly = true
            earlyResult = .failure(APIError.untrustedServer("Blocked an unexpected redirect."))
            lock.unlock()
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }

    func urlSession(
        _ session: URLSession,
        dataTask: URLSessionDataTask,
        didReceive response: URLResponse,
        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void
    ) {
        guard let http = response as? HTTPURLResponse else {
            lock.lock()
            abortedEarly = true
            earlyResult = .failure(APIError.networkError("Invalid response from server."))
            lock.unlock()
            completionHandler(.cancel)
            return
        }
        var lower: [String: String] = [:]
        for (k, v) in http.allHeaderFields {
            lower[String(describing: k).lowercased()] = String(describing: v)
        }
        lock.lock()
        status = http.statusCode
        headers = lower
        if http.statusCode == 416 {
            let parsed = ContentRange.parse(lower["content-range"])
            abortedEarly = true
            if let total = parsed?.total, start >= total {
                earlyResult = .success(RawByteRange(data: Data(), start: start, totalSize: total, contentType: lower["content-type"]))
            } else {
                earlyResult = .failure(APIError.serverError(statusCode: 416, message: Copy.Docs.couldNotOpenFile))
            }
            lock.unlock()
            completionHandler(.cancel)
            return
        }
        if http.statusCode == 206 {
            let parsed = ContentRange.parse(lower["content-range"])
            guard let parsed, parsed.start == start else {
                abortedEarly = true
                earlyResult = .failure(APIError.serverError(statusCode: 502, message: Copy.Docs.couldNotOpenFile))
                lock.unlock()
                completionHandler(.cancel)
                return
            }
        } else if http.statusCode == 200, start > Int64(RawDownloadPolicy.downloadChunkBytes) {
            abortedEarly = true
            earlyResult = .failure(APIError.serverError(statusCode: 501, message: Copy.Docs.updateMacForPreviews))
            lock.unlock()
            completionHandler(.cancel)
            return
        }
        lock.unlock()
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock()
        if !(200...299).contains(status) {
            let room = 64 * 1024 - buffer.count
            if room > 0 { buffer.append(data.prefix(room)) }
            let full = buffer.count >= 64 * 1024
            if full {
                abortedEarly = true
                earlyResult = .failure(errorFactory(status, buffer))
            }
            lock.unlock()
            if full { dataTask.cancel() }
            return
        }
        var slice = data[...]
        if status == 200, skipped < start {
            let drop = min(Int64(slice.count), start - skipped)
            slice = slice.dropFirst(Int(drop))
            skipped += drop
        }
        if !slice.isEmpty {
            let room = length - buffer.count
            if room > 0 { buffer.append(slice.prefix(room)) }
        }
        let done = buffer.count >= length
        if done {
            abortedEarly = true
            let total = status == 206
                ? ContentRange.parse(headers["content-range"])?.total
                : headers["content-length"].flatMap(Int64.init)
            earlyResult = .success(RawByteRange(data: buffer, start: start, totalSize: total, contentType: headers["content-type"]))
        }
        lock.unlock()
        if done { dataTask.cancel() }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let early = abortedEarly ? earlyResult : nil
        let finalStatus = status
        let finalHeaders = headers
        let finalData = buffer
        lock.unlock()
        if let early {
            finish(early)
            return
        }
        if let error {
            if (error as? URLError)?.code == .cancelled || Task.isCancelled {
                finish(.failure(CancellationError()))
            } else {
                finish(.failure(APIError.networkError(error.localizedDescription)))
            }
            return
        }
        guard (200...299).contains(finalStatus) else {
            finish(.failure(errorFactory(finalStatus, finalData)))
            return
        }
        let total = finalStatus == 206
            ? ContentRange.parse(finalHeaders["content-range"])?.total
            : finalHeaders["content-length"].flatMap(Int64.init)
        finish(.success(RawByteRange(data: finalData, start: start, totalSize: total, contentType: finalHeaders["content-type"])))
    }
}
